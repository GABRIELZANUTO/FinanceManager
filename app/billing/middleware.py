"""The site while the plan does not allow writing.

* No plan, or a plan that ended (the data stays 30 days): every write answers 402 "plan_expired"
  with the date the data is deleted. Reading, downloading, the settings, the password, keys and
  deleting the account or its data keep working.
* Storage over the plan's limit: creating transactions and importing a CSV or an invoice answer
  402 "quota_exceeded". Editing and deleting still work, so space can be freed.

Phones talk to /api/v1/sync/, which applies the same rules itself (app/sync/views.py).
"""
import logging

from django.http import JsonResponse
from django.shortcuts import render

from . import services

log = logging.getLogger(__name__)

SAFE = ("GET", "HEAD", "OPTIONS")
# Writes that stay open when the plan is not active (the person must still be able to leave,
# change the password, manage keys and free space).
OPEN_WHEN_READ_ONLY = {
    "login", "logout", "register", "change_password", "settings", "delete_account", "erase_data",
    "api_tokens", "api_token", "v1_auth_token", "v1_auth_register", "v1_auth_revoke", "v1_auth_tokens",
    "v1_auth_token_detail", "v1_me_wipe", "v1_me_delete", "v1_sync_push",
}
# Creations refused when the storage is full.
OVER_QUOTA_BLOCKED = {
    "api_transactions", "api_transactions_bulk", "api_transaction_split", "api_quick",
    "v1_transactions", "v1_transactions_bulk", "v1_transaction_split", "v1_quick",
    "import_confirm", "card_confirm",
}


def _refuse(request, message, code):
    if request.path.startswith("/api/"):
        return JsonResponse({"ok": False, "message": message, "errors": {}, "code": code}, status=402)
    return render(request, "app/billing_blocked.html", {"message": message, "code": code}, status=402)


class BillingMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        response = self.get_response(request)
        user = getattr(request, "user", None)
        if (request.method not in SAFE and response.status_code < 400 and services.billing_on()
                and user is not None and user.is_authenticated and not request.path.startswith("/admin/")):
            services.after_write(user)
        return response

    def process_view(self, request, view_func, view_args, view_kwargs):
        if request.method in SAFE or not services.billing_on() or request.path.startswith("/admin/"):
            return None
        user = getattr(request, "user", None)
        match = request.resolver_match
        if user is None or not user.is_authenticated or match is None:
            return None
        name = match.url_name or ""
        ent = services.current(user)
        if ent["read_only"] and name not in OPEN_WHEN_READ_ONLY:
            return _refuse(request, services.read_only_message(ent), "plan_expired")
        if name in OVER_QUOTA_BLOCKED and services.over_quota(user, ent):
            return _refuse(request, services.quota_message(ent, services.usage_of(user).bytes), "quota_exceeded")
        return None
