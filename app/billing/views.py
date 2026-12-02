"""/api/v1/billing/: what the person's plan allows and how much of it is used."""
from django.http import JsonResponse

from app.api import api

from . import services
from .models import SubscriptionEvent

EVENTS_SHOWN = 30


def _iso(value):
    return value.isoformat() if value else None


def entitlement_json(ent):
    return {**ent, "trial_ends_at": _iso(ent["trial_ends_at"]), "period_end": _iso(ent["period_end"]),
            "purge_after": _iso(ent["purge_after"])}


@api("GET")
def status(request):
    user = request.user
    ent = services.current(user)
    usage = services.usage_of(user)
    events = SubscriptionEvent.objects.filter(user=user)[:EVENTS_SHOWN]
    return JsonResponse({
        "ok": True, "billing_enabled": services.billing_on(), "entitlement": entitlement_json(ent),
        "usage": {"bytes": usage.bytes if usage else 0, "devices": services.sync_devices(user).count(),
                  "measured_at": _iso(usage.measured_at) if usage else None},
        "events": [{"kind": e.kind, "label": e.get_kind_display(), "detail": e.detail, "created_at": _iso(e.created_at)}
                   for e in events],
    })
