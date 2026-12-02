"""Plans, subscription, limits and the daily jobs (app/billing/)."""
import datetime
import json
import os
import uuid
from unittest import mock

from django.core.cache import cache
from django.test import Client, override_settings
from django.utils import timezone

from app import drive_backup, tokens
from app.billing import plans, services
from app.billing.models import StorageUsage, Subscription, SubscriptionEvent
from app.models import ApiToken, CardInvoice, MonthLock, Profile, Transaction

from .base import PASSWORD, AppTestCase, today

DAY = datetime.timedelta(days=1)


def at(days=0):
    return timezone.now() + days * DAY


@override_settings(SYNC_REQUIRE_PLAN=True)
class BillingBase(AppTestCase):
    def setUp(self):
        super().setUp()
        cache.clear()
        self.api = Client()

    def sub(self, user=None, **fields):
        sub = services.get_subscription(user or self.user)
        for key, value in fields.items():
            setattr(sub, key, value)
        sub.save()
        return sub

    def key(self, scopes=("read", "write", "sync"), user=None):
        return tokens.create(user or self.user, "Celular", scopes)[1]

    def call(self, method, path, data=None, key=None):
        headers = {"HTTP_AUTHORIZATION": f"Bearer {key}"} if key else {}
        if method == "get":
            return self.api.get(path, data or {}, secure=True, **headers)
        return self.api.post(path, json.dumps(data or {}), content_type="application/json", secure=True, **headers)

    def tx_op(self, **overrides):
        data = {"name": "Do celular", "amount": "15.00", "date": today().isoformat(), "kind": "expense",
                "category": str(self.cat().uid), "account": str(self.account().uid), "note": "", "payee": "", "tags": []}
        data.update(overrides)
        return {"op_id": str(uuid.uuid4()), "model": "transaction", "uid": str(uuid.uuid4()), "action": "upsert",
                "base_version": None, "base": None, "data": data}

    def login_phone(self, user=None, username="alice"):
        response = self.api.post("/api/v1/auth/token/", json.dumps({"username": username, "password": PASSWORD,
                                 "scopes": ["sync"], "device_name": "Celular"}),
                                 content_type="application/json", secure=True)
        return response


class EntitlementTests(BillingBase):
    def test_a_new_account_has_no_plan(self):
        ent = services.entitlement(self.user)
        self.assertEqual((ent["status"], ent["can_sync"], ent["can_push"], ent["read_only"]), ("none", False, False, True))

    def test_trial_has_the_limits_of_the_medium_plan(self):
        self.assertTrue(services.start_trial(self.user, at()))
        ent = services.entitlement(self.user)
        self.assertEqual((ent["status"], ent["plan"], ent["devices_limit"], ent["bytes_limit"]), ("trial", "teste", 3, 200 * plans.MB))
        self.assertTrue(ent["can_push"])
        self.assertFalse(ent["read_only"])

    def test_trial_ends_after_ten_days_and_only_downloads(self):
        start = at()
        services.start_trial(self.user, start)
        ent = services.entitlement(self.user, start + 11 * DAY)
        self.assertEqual((ent["status"], ent["can_sync"], ent["can_push"], ent["read_only"]), ("expired", True, False, True))
        self.assertEqual(ent["purge_after"], start + 10 * DAY + 30 * DAY)

    def test_trial_only_once_per_account(self):
        self.assertTrue(services.start_trial(self.user))
        self.sub(status="none")
        self.assertFalse(services.start_trial(self.user))

    def test_active_canceled_and_grace_work_until_the_period_ends(self):
        for status in ("active", "grace", "canceled"):
            self.sub(status=status, plan="basico", current_period_end=at(5))
            self.assertTrue(services.entitlement(self.user)["can_push"], status)
            self.assertEqual(services.entitlement(self.user, at(6))["status"], "expired", status)

    def test_plan_limits(self):
        for code, devices, size in (("basico", 1, 50 * plans.MB), ("medio", 3, 200 * plans.MB), ("avancado", 5, plans.GB)):
            self.sub(status="active", plan=code, current_period_end=at(30))
            ent = services.entitlement(self.user)
            self.assertEqual((ent["devices_limit"], ent["bytes_limit"]), (devices, size), code)

    def test_courtesy_has_no_limit(self):
        services.grant_courtesy(self.user)
        ent = services.entitlement(self.user, at(5000))
        self.assertEqual((ent["status"], ent["devices_limit"], ent["bytes_limit"], ent["can_push"]), ("courtesy", None, None, True))

    def test_on_hold_downloads_and_after_30_days_expires(self):
        end = at(-10)
        self.sub(status="on_hold", plan="medio", current_period_end=end)
        ent = services.entitlement(self.user)
        self.assertEqual((ent["status"], ent["can_sync"], ent["can_push"]), ("on_hold", True, False))
        self.assertEqual(services.entitlement(self.user, end + 31 * DAY)["status"], "expired")

    def test_with_billing_off_everything_is_open(self):
        with override_settings(SYNC_REQUIRE_PLAN=False):
            ent = services.entitlement(self.user)
            self.assertEqual((ent["can_push"], ent["devices_limit"], ent["bytes_limit"]), (True, None, None))

    def test_profile_plan_echoes_the_subscription(self):
        self.sub(status="active", plan="basico", current_period_end=at(5))
        self.assertEqual(Profile.objects.get(user=self.user).plan, "sync")
        self.sub(status="purged")
        self.assertEqual(Profile.objects.get(user=self.user).plan, "free")


class TrialAndDevicesTests(BillingBase):
    def test_first_phone_starts_the_trial_once(self):
        self.assertEqual(self.login_phone().status_code, 201)
        sub = Subscription.objects.get(user=self.user)
        self.assertEqual((sub.status, sub.trial_used), ("trial", True))
        self.assertAlmostEqual((sub.trial_ends_at - sub.trial_started_at).days, 10, delta=0)
        self.assertEqual(SubscriptionEvent.objects.filter(user=self.user, kind="trial_started").count(), 1)
        self.login_phone()
        self.assertEqual(SubscriptionEvent.objects.filter(user=self.user, kind="trial_started").count(), 1)

    def test_a_key_without_sync_does_not_start_the_trial(self):
        self.api.post("/api/v1/auth/token/", json.dumps({"username": "alice", "password": PASSWORD, "scopes": ["read"]}),
                      content_type="application/json", secure=True)
        self.assertEqual(services.entitlement(self.user)["status"], "none")

    def test_register_with_sync_starts_the_trial(self):
        response = self.api.post("/api/v1/auth/register/", json.dumps({
            "username": "novo", "password": "correct-Horse-battery-42", "email": "novo@example.com", "full_name": "Novo",
            "scopes": ["sync"]}), content_type="application/json", secure=True)
        self.assertEqual(response.status_code, 201, response.content)
        self.assertEqual(Subscription.objects.get(user__username="novo").status, "trial")

    def test_device_limit(self):
        self.sub(status="active", plan="basico", current_period_end=at(30))
        self.assertEqual(self.login_phone().status_code, 201)
        response = self.login_phone()
        self.assertEqual((response.status_code, response.json()["code"]), (402, "device_limit"))
        self.assertIn("Seu plano permite 1 aparelho.", response.json()["message"])
        # A key that is not for sync does not count, and revoking one frees a place.
        self.assertEqual(self.api.post("/api/v1/auth/token/", json.dumps({"username": "alice", "password": PASSWORD}),
                                       content_type="application/json", secure=True).status_code, 201)
        ApiToken.objects.filter(user=self.user, scopes__contains="sync").update(revoked_at=timezone.now())
        self.assertEqual(self.login_phone().status_code, 201)

    def test_trial_allows_three_devices(self):
        for _ in range(3):
            self.assertEqual(self.login_phone().status_code, 201)
        self.assertEqual(self.login_phone().json()["code"], "device_limit")


class SyncRulesTests(BillingBase):
    def test_no_plan_cannot_sync(self):
        response = self.call("get", "/api/v1/sync/pull/", key=self.key())
        self.assertEqual((response.status_code, response.json()["code"]), (402, "plan_required"))

    def test_expired_downloads_but_does_not_push(self):
        key = self.key()
        self.sub(status="expired", plan="medio", expired_at=at(-2), purge_after=at(28))
        for path in ("/api/v1/sync/pull/", "/api/v1/sync/snapshot/"):
            self.assertEqual(self.call("get", path, key=key).status_code, 200, path)
        response = self.call("post", "/api/v1/sync/push/", {"ops": []}, key=key)
        self.assertEqual((response.status_code, response.json()["code"]), (402, "plan_expired"))
        self.assertIn("Seus dados ficam aqui até", response.json()["message"])

    def test_a_trial_that_ended_moves_to_expired_when_used(self):
        key = self.key()
        self.sub(status="trial", plan="teste", trial_used=True, trial_started_at=at(-11), trial_ends_at=at(-1))
        self.assertEqual(self.call("post", "/api/v1/sync/push/", {"ops": []}, key=key).json()["code"], "plan_expired")
        sub = Subscription.objects.get(user=self.user)
        self.assertEqual(sub.status, "expired")
        self.assertIsNotNone(sub.purge_after)

    def test_over_quota_refuses_creations_but_not_edits_or_deletes(self):
        self.sub(status="active", plan="basico", current_period_end=at(30))
        tx = self.tx(name="Antes")
        key = self.key()
        StorageUsage.objects.create(user=self.user, bytes=51 * plans.MB, measured_at=timezone.now())
        from app.sync import spec as specs
        from app.sync.spec import UidMap
        base = specs.serialize(tx, UidMap(self.user))
        creation = self.tx_op()
        edit = {**self.tx_op(**{**base, "name": "Depois"}), "uid": str(tx.uid), "base_version": tx.version, "base": base}
        remove = {"op_id": str(uuid.uuid4()), "model": "transaction", "uid": str(self.tx(name="Apagar").uid),
                  "action": "delete", "base_version": Transaction.objects.get(name="Apagar").version}
        results = self.call("post", "/api/v1/sync/push/", {"ops": [creation, edit, remove]}, key=key).json()["results"]
        self.assertEqual((results[0]["status"], results[0]["code"]), ("rejected", "quota_exceeded"))
        self.assertEqual(results[1]["status"], "applied", results[1])
        self.assertEqual(results[2]["status"], "applied", results[2])
        self.assertFalse(Transaction.objects.filter(name="Do celular").exists())

    def test_under_quota_creates_and_measures(self):
        self.sub(status="active", plan="basico", current_period_end=at(30))
        results = self.call("post", "/api/v1/sync/push/", {"ops": [self.tx_op()]}, key=self.key()).json()["results"]
        self.assertEqual(results[0]["status"], "applied", results[0])
        usage = StorageUsage.objects.get(user=self.user)
        self.assertGreater(usage.bytes, 0)
        self.assertEqual(usage.devices, 1)


class SiteRulesTests(BillingBase):
    payload = None

    def new_tx(self):
        return {"name": "No site", "amount": "5.00", "kind": "expense", "category": self.cat().pk,
                "account": self.account().pk, "date": today().isoformat()}

    def post_tx(self):
        return self.client.post("/api/transactions/", json.dumps(self.new_tx()), content_type="application/json")

    def test_read_only_site_refuses_writes_with_the_date(self):
        self.sub(status="expired", plan="medio", expired_at=at(-2), purge_after=at(28))
        response = self.post_tx()
        self.assertEqual((response.status_code, response.json()["code"]), (402, "plan_expired"))
        self.assertIn("Seu plano terminou. Seus dados ficam aqui até %s para você baixar no celular."
                      % services._date(at(28)), response.json()["message"])
        self.assertFalse(Transaction.objects.filter(name="No site").exists())
        self.assertEqual(self.client.get("/api/summary/").status_code, 200)
        self.assertEqual(self.client.get("/transactions/").status_code, 200)

    def test_read_only_form_answers_402_with_the_message(self):
        self.sub(status="expired", plan="medio", expired_at=at(-2), purge_after=at(28))
        response = self.client.post("/import/confirm/")
        self.assertEqual(response.status_code, 402)
        self.assertContains(response, "Seu plano terminou", status_code=402)

    def test_read_only_still_lets_the_person_manage_the_account(self):
        self.sub(status="expired", plan="medio", expired_at=at(-2), purge_after=at(28))
        self.assertNotEqual(self.client.post("/settings/erase/", {"password": PASSWORD}).status_code, 402)
        self.assertEqual(self.client.post("/logout/").status_code, 302)

    def test_no_plan_site_is_read_only_and_says_how_to_start(self):
        response = self.post_tx()
        self.assertEqual(response.status_code, 402)
        self.assertIn("teste grátis", response.json()["message"])

    def test_banner_shows_on_pages(self):
        self.sub(status="expired", plan="medio", expired_at=at(-2), purge_after=at(28))
        self.assertContains(self.client.get("/"), "Seu plano terminou")
        self.sub(status="trial", plan="teste", trial_ends_at=at(3) + datetime.timedelta(hours=1))
        self.assertContains(self.client.get("/"), "Teste grátis: faltam 3 dias")

    def test_active_plan_writes_and_measures(self):
        self.sub(status="active", plan="medio", current_period_end=at(30))
        self.assertEqual(self.post_tx().status_code, 201)
        self.assertGreater(StorageUsage.objects.get(user=self.user).bytes, 0)

    def test_over_quota_blocks_new_transactions_but_not_edits_or_deletes(self):
        self.sub(status="active", plan="basico", current_period_end=at(30))
        tx = self.tx(name="Existente")
        StorageUsage.objects.create(user=self.user, bytes=60 * plans.MB, measured_at=timezone.now())
        response = self.post_tx()
        self.assertEqual((response.status_code, response.json()["code"]), (402, "quota_exceeded"))
        self.assertEqual(self.client.post("/import/confirm/").status_code, 402)
        self.assertEqual(self.client.post("/cards/confirm/").status_code, 402)
        edit = self.client.post(f"/api/transactions/{tx.pk}/", json.dumps({**self.new_tx(), "name": "Mudou"}),
                                content_type="application/json")
        self.assertEqual(edit.status_code, 200, edit.content)
        self.assertEqual(self.client.delete(f"/api/transactions/{tx.pk}/").status_code, 200)

    def test_courtesy_is_never_blocked(self):
        services.grant_courtesy(self.user)
        StorageUsage.objects.create(user=self.user, bytes=10 ** 12, measured_at=timezone.now())
        self.assertEqual(self.post_tx().status_code, 201)

    def test_billing_off_never_blocks(self):
        with override_settings(SYNC_REQUIRE_PLAN=False):
            self.assertEqual(self.post_tx().status_code, 201)

    def test_admin_is_not_affected(self):
        self.user.is_staff = self.user.is_superuser = True
        self.user.save()
        self.assertEqual(self.client.get("/admin/app/subscription/").status_code, 200)


class DailyJobTests(BillingBase):
    def expired_user_with_data(self, purge_in):
        self.tx(name="Vai sumir")
        MonthLock.objects.create(user=self.user, month=today().replace(day=1))
        CardInvoice.objects.create(user=self.user, account=self.account(), reference_date=today())
        self.sub(status="expired", plan="medio", expired_at=at(purge_in - 30), purge_after=at(purge_in), trial_used=True)

    def test_expires_trials_and_subscriptions_that_ended(self):
        self.sub(status="trial", plan="teste", trial_used=True, trial_ends_at=at(-1))
        self.sub(self.other, status="active", plan="basico", current_period_end=at(-1))
        counts = services.run_daily()
        self.assertEqual(counts["expired"], 2)
        for user in (self.user, self.other):
            sub = Subscription.objects.get(user=user)
            self.assertEqual(sub.status, "expired")
            self.assertAlmostEqual((sub.purge_after - sub.expired_at).days, 30, delta=0)
            self.assertTrue(SubscriptionEvent.objects.filter(user=user, kind="expired").exists())

    def test_warns_at_7_3_and_1_days_once_each(self):
        self.expired_user_with_data(purge_in=8)
        services.run_daily()
        self.assertFalse(SubscriptionEvent.objects.filter(kind="purge_warning").exists())
        warned = []
        for days, expected in ((6.5, "Faltam 7 dias"), (2.5, "Faltam 3 dias"), (0.5, "Faltam 1 dia")):
            now = at(8 - days)
            services.run_daily(now)
            services.run_daily(now)           # the same day again adds nothing
            warned.append(SubscriptionEvent.objects.filter(kind="purge_warning").count())
            self.assertTrue(SubscriptionEvent.objects.filter(kind="purge_warning", detail__startswith=expected).exists(), expected)
        self.assertEqual(warned, [1, 2, 3])

    def test_purge_deletes_data_revokes_keys_and_keeps_the_login(self):
        self.expired_user_with_data(purge_in=-1)
        mine, other = self.tx(name="Vai sumir"), self.tx(user=self.other, name="De outra pessoa")
        key = self.key()
        old_epoch = Profile.objects.get(user=self.user).sync_epoch
        counts = services.run_daily()
        self.assertEqual(counts["purged"], 1)
        self.assertEqual(Subscription.objects.get(user=self.user).status, "purged")
        self.assertFalse(Transaction.all_objects.filter(user=self.user).exists())
        self.assertFalse(MonthLock.objects.filter(user=self.user).exists())
        self.assertFalse(CardInvoice.objects.filter(user=self.user).exists())
        self.assertTrue(Transaction.objects.filter(pk=other.pk).exists())
        self.assertFalse(ApiToken.objects.filter(user=self.user, revoked_at__isnull=True, scopes__contains="sync").exists())
        self.assertGreater(Profile.objects.get(user=self.user).sync_epoch, old_epoch)
        self.assertTrue(SubscriptionEvent.objects.filter(user=self.user, kind="purged").exists())
        self.assertEqual(self.call("get", "/api/v1/summary/", key=key).status_code, 401)
        self.assertTrue(self.client.login(username="alice", password=PASSWORD))
        self.assertTrue(mine.pk)

    def test_buying_again_in_the_30_days_cancels_the_deletion(self):
        self.expired_user_with_data(purge_in=3)
        services.activate(self.user, "basico", at(30), purchase_token="tok-1")
        sub = Subscription.objects.get(user=self.user)
        self.assertEqual((sub.status, sub.purge_after, sub.expired_at), ("active", None, None))
        self.assertEqual(services.run_daily(at(10))["purged"], 0)
        self.assertTrue(Transaction.objects.filter(user=self.user, name="Vai sumir").exists())

    def test_after_purge_the_account_can_subscribe_again_and_starts_empty(self):
        self.expired_user_with_data(purge_in=-1)
        services.run_daily()
        self.assertFalse(services.start_trial(self.user))            # the trial is once per account
        services.activate(self.user, "medio", at(30))
        self.assertTrue(services.entitlement(self.user)["can_push"])
        self.assertFalse(Transaction.objects.filter(user=self.user).exists())

    def test_measures_use(self):
        self.sub(status="active", plan="basico", current_period_end=at(30))
        self.tx()
        services.run_daily()
        self.assertGreater(StorageUsage.objects.get(user=self.user).bytes, 100)

    def test_measure_is_limited_to_once_in_ten_minutes(self):
        self.sub(status="active", plan="basico", current_period_end=at(30))
        first = services.measure(self.user)
        self.tx(name="x" * 500)
        self.assertEqual(services.measure(self.user).bytes, first.bytes)
        self.assertGreater(services.measure(self.user, force=True).bytes, first.bytes)
        self.assertGreater(services.measure(self.user, at(0) + datetime.timedelta(minutes=11)).bytes, first.bytes)

    def test_command(self):
        from django.core.management import call_command
        from io import StringIO
        out = StringIO()
        call_command("cobranca_tarefas", stdout=out)
        self.assertIn("Expirados: 0", out.getvalue())


class StatusApiTests(BillingBase):
    def test_status_shows_only_my_data(self):
        services.start_trial(self.user)
        services.start_trial(self.other)
        key = self.key(("read", "sync"))
        data = self.call("get", "/api/v1/billing/status/", key=key).json()
        self.assertTrue(data["ok"])
        self.assertEqual(data["entitlement"]["status"], "trial")
        self.assertEqual(data["entitlement"]["devices_limit"], 3)
        self.assertEqual([e["kind"] for e in data["events"]], ["trial_started"])
        self.assertEqual(data["usage"]["devices"], 1)
        self.assertIsNotNone(data["entitlement"]["trial_ends_at"])

    def test_status_needs_a_key_or_session(self):
        self.assertEqual(Client().get("/api/v1/billing/status/", secure=True).status_code, 401)

    def test_status_works_while_expired(self):
        self.sub(status="expired", plan="medio", expired_at=at(-2), purge_after=at(28))
        data = self.call("get", "/api/v1/billing/status/", key=self.key(("read",))).json()
        self.assertEqual((data["entitlement"]["status"], data["entitlement"]["read_only"]), ("expired", True))


class BackupSwitchTests(AppTestCase):
    def test_the_daily_drive_backup_is_off_by_default(self):
        env = {"GDRIVE_CLIENT_ID": "a", "GDRIVE_CLIENT_SECRET": "b", "GDRIVE_REFRESH_TOKEN": "c"}
        with mock.patch.dict(os.environ, {**env, "GDRIVE_BACKUP_ENABLED": ""}), \
                mock.patch.object(drive_backup.threading, "Thread") as thread, \
                mock.patch.dict(drive_backup._started, {"thread": None}):
            drive_backup.start_daily()
            thread.assert_not_called()
        with mock.patch.dict(os.environ, {**env, "GDRIVE_BACKUP_ENABLED": "1"}), \
                mock.patch.object(drive_backup.threading, "Thread") as thread, \
                mock.patch.dict(drive_backup._started, {"thread": None}):
            drive_backup.start_daily()
            thread.assert_called_once()


@override_settings(CLOUD_SYNC=False)
class CloudSyncOffTests(AppTestCase):
    """The published app: phone only."""

    @override_settings(APP_MODE=True)
    def test_the_phone_has_no_sync_screens(self):
        from app.sync import client
        self.assertEqual(self.client.get("/sync/").status_code, 404)
        self.assertEqual(self.client.post("/api/sync/login/", "{}", content_type="application/json").status_code, 404)
        self.assertFalse(client.is_connected())
        self.assertNotContains(self.client.get("/settings/"), "sync-indicator")

    def test_privacy_page_says_nothing_leaves_the_phone(self):
        response = self.client.get("/privacidade/")
        self.assertContains(response, "somente no seu celular")
        self.assertNotContains(response, "conta online")
