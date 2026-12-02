from django.conf import settings
from django.db.models.signals import post_save
from django.dispatch import receiver

from .models import Profile


@receiver(post_save, sender=settings.AUTH_USER_MODEL)
def ensure_profile(sender, instance, created, raw=False, **kwargs):
    # loaddata (raw=True) brings the Profile from the file; making another one clashes on user_id.
    if created and not raw:
        Profile.objects.get_or_create(
            user=instance,
            defaults={
                "currency_code": settings.DEFAULT_CURRENCY_CODE,
                "currency_symbol": settings.DEFAULT_CURRENCY_SYMBOL,
                "number_format": settings.DEFAULT_NUMBER_FORMAT,
            },
        )



@receiver(post_save, sender="app.Subscription")
def mirror_subscription_plan(sender, instance, raw=False, **kwargs):
    # Profile.plan only echoes the subscription (the old phone app reads it).
    if not raw:
        from .billing import services as billing
        billing.mirror_plan(instance.user, instance)
