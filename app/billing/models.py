"""Subscription, its history and the measured use of the server. None of these sync with the phone
(they do not inherit SyncModel): the server alone decides who may sync."""
from django.conf import settings
from django.db import models
from django.utils import timezone

from .plans import PLAN_CHOICES

STATUS_CHOICES = (
    ("none", "Sem plano"), ("trial", "Teste grátis"), ("active", "Ativo"), ("grace", "Pagamento em carência"),
    ("on_hold", "Pagamento suspenso"), ("canceled", "Cancelado (vale até o fim do período)"),
    ("expired", "Terminou"), ("purged", "Dados apagados"), ("courtesy", "Cortesia"),
)

EVENT_KINDS = (
    ("trial_started", "Teste grátis começou"), ("purchased", "Assinatura"), ("renewed", "Renovação"),
    ("canceled", "Cancelamento"), ("payment_failed", "Pagamento falhou"), ("recovered", "Pagamento regularizado"),
    ("expired", "Plano terminou"), ("purge_warning", "Aviso de exclusão"), ("purged", "Dados apagados"),
    ("plan_changed", "Plano alterado"),
)


class Subscription(models.Model):
    user = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="subscription")
    plan = models.CharField(max_length=10, choices=PLAN_CHOICES, blank=True, default="")
    status = models.CharField(max_length=10, choices=STATUS_CHOICES, default="none")
    trial_started_at = models.DateTimeField(null=True, blank=True)
    trial_ends_at = models.DateTimeField(null=True, blank=True)
    trial_used = models.BooleanField(default=False)
    current_period_end = models.DateTimeField(null=True, blank=True)
    auto_renew = models.BooleanField(default=False)
    play_product_id = models.CharField(max_length=60, blank=True, default="")
    play_purchase_token = models.CharField(max_length=300, null=True, blank=True, unique=True)
    play_order_id = models.CharField(max_length=60, blank=True, default="")
    expired_at = models.DateTimeField(null=True, blank=True)
    purge_after = models.DateTimeField(null=True, blank=True)
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self):
        return f"{self.user} ({self.status})"


class SubscriptionEvent(models.Model):
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="subscription_events")
    kind = models.CharField(max_length=20, choices=EVENT_KINDS)
    detail = models.CharField(max_length=200, blank=True, default="")
    created_at = models.DateTimeField(default=timezone.now)

    class Meta:
        ordering = ("-created_at", "-id")
        indexes = [models.Index(fields=["user", "-created_at"], name="subevent_user_created")]


class StorageUsage(models.Model):
    user = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="storage_usage")
    bytes = models.BigIntegerField(default=0)
    devices = models.PositiveIntegerField(default=0)
    measured_at = models.DateTimeField(null=True, blank=True)
