"""Accounts that exist when billing arrives (the owner and the testers) keep full access as
"cortesia". Profile.plan stays as an echo of the subscription ("sync" when it can sync)."""
from django.conf import settings
from django.db import migrations
from django.utils import timezone


def courtesy(apps, schema_editor):
    User = apps.get_model(settings.AUTH_USER_MODEL)
    Subscription = apps.get_model("app", "Subscription")
    Profile = apps.get_model("app", "Profile")
    SubscriptionEvent = apps.get_model("app", "SubscriptionEvent")
    now = timezone.now()
    for user in User.objects.all():
        sub, created = Subscription.objects.get_or_create(user=user)
        if created or sub.status == "none":
            sub.status, sub.plan = "courtesy", "cortesia"
            sub.save()
            SubscriptionEvent.objects.create(user=user, kind="plan_changed", detail="Cortesia", created_at=now)
    Profile.objects.filter(user__subscription__status="courtesy").update(plan="sync")


class Migration(migrations.Migration):
    dependencies = [("app", "0020_billing_tables")]

    operations = [migrations.RunPython(courtesy, migrations.RunPython.noop)]
