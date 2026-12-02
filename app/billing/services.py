"""Who may sync, how much, and what happens when a plan ends.

The rules are plain functions with ``now`` injectable. Nothing here talks to the Play: the Play
side (a later phase) only calls ``activate`` and the other state changes below.

States of a subscription (``Subscription.status``) and what each one allows:
  full      trial, active, grace, canceled (until the period ends), courtesy: sync and write
  download  expired, on_hold: pull, snapshot and object only; the site is read only
  none      none, purged: no sync at all; the site is read only
"""
import datetime
import logging

from django.conf import settings
from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from . import plans
from .models import StorageUsage, Subscription, SubscriptionEvent

log = logging.getLogger(__name__)

MEASURE_EVERY = datetime.timedelta(minutes=10)
WARN_DAYS = (7, 3, 1)
FULL, DOWNLOAD, NONE = "full", "download", "none"


class BillingError(Exception):
    """A rule the person ran into; views turn it into a 402 with this code and message."""

    def __init__(self, message, code, status=402):
        super().__init__(message)
        self.message, self.code, self.status = message, code, status


def billing_on():
    """SYNC_REQUIRE_PLAN turns all charging on or off. The phone app never charges: it has no plan."""
    return bool(settings.SYNC_REQUIRE_PLAN) and not settings.APP_MODE


# --- reading the state -----------------------------------------------------------------------------

def get_subscription(user):
    sub, _ = Subscription.objects.get_or_create(user=user)
    return sub


def add_event(user, kind, detail="", now=None):
    return SubscriptionEvent.objects.create(user=user, kind=kind, detail=detail[:200], created_at=now or timezone.now())


def _ended(at, now):
    at = at or now
    return "expired", DOWNLOAD, at, at + datetime.timedelta(days=plans.PURGE_DAYS)


def _resolve(sub, now):
    """(status as of now, mode, expired_at, purge_after), without writing anything."""
    status = sub.status
    if status == "courtesy":
        return status, FULL, None, None
    if status == "trial":
        if sub.trial_ends_at and now < sub.trial_ends_at:
            return status, FULL, None, None
        return _ended(sub.trial_ends_at, now)
    if status in ("active", "grace", "canceled"):
        if sub.current_period_end is None or now < sub.current_period_end:
            return status, FULL, None, None
        return _ended(sub.current_period_end, now)
    if status == "on_hold":
        limit = (sub.current_period_end or now) + datetime.timedelta(days=plans.ON_HOLD_DAYS)
        if now < limit:
            return status, DOWNLOAD, None, None
        return _ended(limit, now)
    if status == "expired":
        return status, DOWNLOAD, sub.expired_at, sub.purge_after
    return status, NONE, None, None          # none, purged


def _plan_of(sub, status):
    if status == "courtesy":
        return plans.get(plans.COURTESY)
    if status == "none" or status == "purged":
        return None
    if sub.plan == plans.TRIAL or (status == "trial"):
        return plans.get(plans.TRIAL)
    return plans.get(sub.plan) or plans.for_product(sub.play_product_id) or plans.get("basico")


def entitlement_of(sub, now=None):
    """The rules applied to one subscription row (no billing switch: see entitlement)."""
    now = now or timezone.now()
    status, mode, expired_at, purge_after = _resolve(sub, now)
    plan = _plan_of(sub, status)
    return {
        "plan": plan.code if plan else "", "plan_name": plan.name if plan else "",
        "status": status,
        "devices_limit": (plan.devices if plan else 0), "bytes_limit": (plan.bytes if plan else 0),
        "can_sync": mode != NONE, "can_push": mode == FULL, "read_only": mode != FULL,
        "trial_ends_at": sub.trial_ends_at if sub.plan == plans.TRIAL else None,
        "period_end": sub.current_period_end, "purge_after": purge_after,
    }


def entitlement(user, now=None):
    """{plan, status, devices_limit, bytes_limit, can_sync, can_push, read_only, trial_ends_at,
    period_end, purge_after}. A limit of None means no limit. With billing off, everything is open."""
    if not billing_on():
        return {"plan": plans.COURTESY, "plan_name": plans.get(plans.COURTESY).name, "status": "courtesy",
                "devices_limit": None, "bytes_limit": None, "can_sync": True, "can_push": True, "read_only": False,
                "trial_ends_at": None, "period_end": None, "purge_after": None}
    return entitlement_of(get_subscription(user), now)


def current(user, now=None):
    """entitlement(), after moving a trial or subscription that ended into "expired" (so the dates
    shown are the stored ones)."""
    if billing_on():
        refresh(user, now)
    return entitlement(user, now)


def mirror_plan(user, sub=None):
    """Profile.plan only echoes the subscription ("sync" or "free"): the old phone app reads it."""
    from app.models import Profile
    sub = sub or get_subscription(user)
    value = "sync" if entitlement_of(sub)["can_sync"] else "free"
    Profile.objects.filter(user=user).exclude(plan=value).update(plan=value)


# --- messages --------------------------------------------------------------------------------------

def _date(value):
    return timezone.localtime(value).strftime("%d/%m/%Y") if value else ""


def read_only_message(ent):
    if ent["status"] in ("expired", "on_hold") and ent.get("purge_after"):
        return ("Seu plano terminou. Seus dados ficam aqui até %s para você baixar no celular."
                % _date(ent["purge_after"]))
    if ent["status"] == "on_hold":
        return "O pagamento da sua assinatura está suspenso. Regularize na Play Store para voltar a alterar seus dados."
    if ent["status"] == "expired":
        return "Seu plano terminou. Seus dados ficam aqui por 30 dias para você baixar no celular."
    return "Seu plano não está ativo. Comece o teste grátis ou assine pelo aplicativo do celular."


def quota_message(ent, used):
    return ("Seu armazenamento no servidor está cheio (%s de %s). Apague algo ou mude de plano."
            % (size_text(used), size_text(ent["bytes_limit"])))


def size_text(value):
    value = value or 0
    if value >= plans.GB:
        return ("%.1f GB" % (value / plans.GB)).replace(".", ",")
    return ("%.1f MB" % (value / plans.MB)).replace(".", ",")


def device_message(limit):
    return ("Seu plano permite %d aparelho%s. Desconecte um em Configurações, Acesso pela API e dispositivos, "
            "ou mude de plano." % (limit, "" if limit == 1 else "s"))


# --- changing the state ----------------------------------------------------------------------------

def start_trial(user, now=None):
    """The 10 day trial, once per account, the first time the account enters a phone. True if started."""
    if not billing_on():
        return False
    now = now or timezone.now()
    with transaction.atomic():
        sub = Subscription.objects.select_for_update().get_or_create(user=user)[0]
        if sub.status != "none" or sub.trial_used:
            return False
        sub.status, sub.plan, sub.trial_used = "trial", plans.TRIAL, True
        sub.trial_started_at = now
        sub.trial_ends_at = now + datetime.timedelta(days=plans.TRIAL_DAYS)
        sub.save()
        add_event(user, "trial_started", "%d dias, até %s" % (plans.TRIAL_DAYS, _date(sub.trial_ends_at)), now)
    return True


def _expire(sub, now, detail):
    sub.status, sub.expired_at = "expired", now
    sub.purge_after = now + datetime.timedelta(days=plans.PURGE_DAYS)
    sub.auto_renew = False
    sub.save()
    add_event(sub.user, "expired", detail, now)


def refresh(user, now=None):
    """Move what ended into "expired" (stamps expired_at and purge_after). True if it changed."""
    now = now or timezone.now()
    sub = get_subscription(user)
    if _resolve(sub, now)[0] != "expired" or sub.status == "expired":
        return False
    detail = {"trial": "O teste grátis acabou", "on_hold": "Pagamento suspenso por mais de 30 dias"}.get(
        sub.status, "A assinatura venceu")
    with transaction.atomic():
        sub = Subscription.objects.select_for_update().get(pk=sub.pk)
        if sub.status == "expired":
            return False
        _expire(sub, now, detail)
    return True


def activate(user, plan_code, period_end, product_id="", purchase_token=None, order_id="", auto_renew=True, now=None):
    """A paid subscription starts or changes (called by the Play side). Buying again during the 30
    days after the end cancels the deletion."""
    now = now or timezone.now()
    plan = plans.get(plan_code)
    if plan is None or not plan.paid:
        raise ValueError("Plano que não é vendido: %r" % (plan_code,))
    with transaction.atomic():
        sub = Subscription.objects.select_for_update().get_or_create(user=user)[0]
        before_status, before_plan = sub.status, sub.plan
        sub.status, sub.plan, sub.current_period_end, sub.auto_renew = "active", plan.code, period_end, auto_renew
        sub.play_product_id, sub.play_order_id = product_id or plan.product, order_id
        if purchase_token:
            sub.play_purchase_token = purchase_token
        sub.expired_at = sub.purge_after = None
        sub.save()
        if before_status in ("active", "grace", "canceled") and before_plan != plan.code:
            old = plans.get(before_plan)
            add_event(user, "plan_changed", "%s para %s" % (old.name if old else before_plan, plan.name), now)
        elif before_status in ("active", "grace", "canceled"):
            add_event(user, "renewed", "Até %s" % _date(period_end), now)
        else:
            add_event(user, "purchased", "Plano %s, até %s" % (plan.name, _date(period_end)), now)
    return sub


def grant_courtesy(user, now=None):
    sub = get_subscription(user)
    sub.status, sub.plan, sub.expired_at, sub.purge_after = "courtesy", plans.COURTESY, None, None
    sub.save()
    add_event(user, "plan_changed", "Cortesia", now)
    return sub


def purge(user, now=None):
    """Delete the account's data after the 30 days (the login stays; it can subscribe again and start
    empty). Phones are told to download everything again (the epoch goes up)."""
    from django.db.models import F

    from app import backup, services
    from app.models import ApiToken, CardInvoice, MonthLock, Profile, SyncChange, SyncReceipt

    now = now or timezone.now()
    with transaction.atomic():
        sub = Subscription.objects.select_for_update().get(user=user)
        with services.locked(user):
            backup.erase(user)
            CardInvoice.objects.filter(user=user).delete()
            MonthLock.objects.filter(user=user).delete()
        SyncChange.objects.filter(user=user).delete()
        SyncReceipt.objects.filter(user=user).delete()
        Profile.objects.filter(user=user).update(sync_epoch=F("sync_epoch") + 1)
        ApiToken.objects.filter(user=user, revoked_at__isnull=True, scopes__contains="sync").update(revoked_at=now)
        sub.status, sub.purge_after, sub.auto_renew = "purged", None, False
        sub.save()
        StorageUsage.objects.update_or_create(user=user, defaults={"bytes": 0, "devices": 0, "measured_at": now})
        add_event(user, "purged", "Os dados do servidor foram apagados", now)


def warn_purge(sub, now):
    """One warning at 7, 3 and 1 day before the deletion (the smallest that applies, once)."""
    if not sub.purge_after:
        return None
    days_left = -(-int((sub.purge_after - now).total_seconds()) // 86400)
    step = min((d for d in WARN_DAYS if days_left <= d), default=None)
    if step is None:
        return None
    since = sub.expired_at or now - datetime.timedelta(days=plans.PURGE_DAYS)
    label = "Faltam %d dia%s para apagar os dados" % (step, "" if step == 1 else "s")
    if SubscriptionEvent.objects.filter(user=sub.user, kind="purge_warning", detail=label, created_at__gte=since).exists():
        return None
    add_event(sub.user, "purge_warning", label, now)
    return step


# --- limits ----------------------------------------------------------------------------------------

def sync_devices(user, now=None):
    now = now or timezone.now()
    from app.models import ApiToken
    return ApiToken.objects.filter(user=user, revoked_at__isnull=True, scopes__contains="sync").filter(
        Q(expires_at__isnull=True) | Q(expires_at__gt=now))


def check_new_device(user, now=None):
    """Raise BillingError(device_limit) if one more "sync" key would pass the plan's limit."""
    ent = current(user, now)
    limit = ent["devices_limit"]
    if limit is None or not ent["can_sync"]:
        return
    if sync_devices(user, now).count() >= limit:
        raise BillingError(device_message(limit), "device_limit")


def measure(user, now=None, force=False):
    """The size of the account's data (its backup, in UTF-8) and its devices, saved in StorageUsage.
    At most every 10 minutes unless forced."""
    from app import backup
    now = now or timezone.now()
    usage, _ = StorageUsage.objects.get_or_create(user=user)
    if not force and usage.measured_at and now - usage.measured_at < MEASURE_EVERY:
        return usage
    usage.bytes = len(backup.dumps(user).encode("utf-8"))
    usage.devices = sync_devices(user, now).count()
    usage.measured_at = now
    usage.save()
    return usage


def usage_of(user):
    return StorageUsage.objects.filter(user=user).first()


def over_quota(user, ent=None):
    if not billing_on():
        return False
    ent = ent or entitlement(user)
    if ent["bytes_limit"] is None:
        return False
    usage = usage_of(user)
    return bool(usage and usage.bytes > ent["bytes_limit"])


def after_write(user):
    """Called after a write that saved something: measures if the last measure is old enough."""
    if not billing_on():
        return
    try:
        measure(user)
    except Exception:          # a failed measure must never break the write that already happened
        log.exception("medição de armazenamento falhou")


# --- the daily job ---------------------------------------------------------------------------------

def run_daily(now=None):
    """Expire what ended, warn and delete after the 30 days, measure use. Returns the counts."""
    now = now or timezone.now()
    counts = {"expired": 0, "warned": 0, "purged": 0, "measured": 0}
    for sub in Subscription.objects.exclude(status__in=("none", "purged")).select_related("user"):
        user = sub.user
        if refresh(user, now):
            counts["expired"] += 1
        sub = Subscription.objects.select_related("user").get(pk=sub.pk)
        if sub.status == "expired" and sub.purge_after:
            if now >= sub.purge_after:
                purge(user, now)
                counts["purged"] += 1
                continue
            if warn_purge(sub, now):
                counts["warned"] += 1
        measure(user, now, force=True)
        counts["measured"] += 1
    return counts
