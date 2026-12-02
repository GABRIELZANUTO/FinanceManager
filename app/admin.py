from django.contrib import admin

from . import models as m


@admin.register(m.Category)
class CategoryAdmin(admin.ModelAdmin):
    list_display = ("name", "user", "kind", "color", "parent")
    list_filter = ("kind",)
    search_fields = ("name", "user__username")


@admin.register(m.Transaction)
class TransactionAdmin(admin.ModelAdmin):
    list_display = ("name", "amount", "kind", "date", "category", "user", "deleted_at")
    list_filter = ("kind", "date")
    search_fields = ("name", "payee", "user__username")
    raw_id_fields = ("user", "category", "recurring", "account")

    def get_queryset(self, request):
        return m.Transaction.all_objects.all()


for model, columns in (
    (m.Account, ("name", "type", "opening_balance", "user", "archived")),
    (m.Tag, ("name", "user")),
    (m.Budget, ("category", "month", "amount", "user")),
    (m.CategoryRule, ("pattern", "category", "priority", "active", "user")),
    (m.Transfer, ("from_account", "to_account", "amount", "date", "user")),
    (m.Goal, ("name", "target_amount", "target_date", "user")),
    (m.Contribution, ("goal", "amount", "date")),
    (m.RecurringTransaction, ("name", "amount", "kind", "frequency", "next_due", "active", "user")),
    (m.Profile, ("user", "currency_code", "number_format")),
    (m.SavedView, ("name", "user")),
):
    admin.site.register(model, type(f"{model.__name__}Admin", (admin.ModelAdmin,), {"list_display": columns}))

@admin.register(m.Subscription)
class SubscriptionAdmin(admin.ModelAdmin):
    list_display = ("user", "status", "plan", "current_period_end", "trial_ends_at", "purge_after")
    list_filter = ("status", "plan")
    search_fields = ("user__username",)
    raw_id_fields = ("user",)
    actions = ("grant_courtesy",)

    @admin.action(description="Dar cortesia (sem limite)")
    def grant_courtesy(self, request, queryset):
        from .billing import services
        for sub in queryset:
            services.grant_courtesy(sub.user)


@admin.register(m.SubscriptionEvent)
class SubscriptionEventAdmin(admin.ModelAdmin):
    list_display = ("user", "kind", "detail", "created_at")
    list_filter = ("kind",)
    raw_id_fields = ("user",)


@admin.register(m.StorageUsage)
class StorageUsageAdmin(admin.ModelAdmin):
    list_display = ("user", "bytes", "devices", "measured_at")
    raw_id_fields = ("user",)


admin.site.site_header = "Administração do Finanças Pessoais"
admin.site.site_title = "Admin do Finanças Pessoais"
admin.site.index_title = "Administração"
