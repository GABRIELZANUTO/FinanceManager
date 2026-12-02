"""Run the billing jobs once a day inside the web process (same style as app/drive_backup.py): a
thread, with a lock file so only one gunicorn worker does it. Only on the server (not APP_MODE) and
only with SYNC_REQUIRE_PLAN on. ``manage.py cobranca_tarefas`` does the same by hand."""
import json
import logging
import os
import threading
import time
from pathlib import Path

from django.conf import settings
from django.utils import timezone

from . import services

log = logging.getLogger(__name__)


def _state_path():
    return Path(str(settings.DATABASES["default"]["NAME"])).parent / "cobranca_tarefas.json"


def _load_state():
    try:
        return json.loads(_state_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _save_state(data):
    _state_path().write_text(json.dumps({**_load_state(), **data}, ensure_ascii=False), encoding="utf-8")


def due(now=None):
    now = now or timezone.localtime()
    hour = int(os.environ.get("BILLING_TASKS_HOUR") or 4)
    return now.hour >= hour and _load_state().get("last_ok") != now.date().isoformat()


def _lock():
    """One process at a time: a lock file, stale after 2 hours."""
    path = _state_path().with_suffix(".lock")
    try:
        if path.exists() and time.time() - path.stat().st_mtime > 7200:
            path.unlink()
        fd = os.open(str(path), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        os.close(fd)
        return path
    except OSError:
        return None


def run_once():
    """Run the jobs if they are due and nobody else is running them. True if they ran."""
    from django.db import close_old_connections
    if not due():
        return False
    lock = _lock()
    if lock is None:
        return False
    try:
        close_old_connections()
        counts = services.run_daily()
        _save_state({"last_ok": timezone.localdate().isoformat(), "last_counts": counts, "last_error": ""})
        log.info("cobrança: %s", counts)
        return True
    finally:
        lock.unlink()
        close_old_connections()


def _loop():
    failures = 0
    while True:
        try:
            run_once()
            failures = 0
        except Exception as exc:
            failures += 1
            log.error("tarefas de cobrança falharam: %s", exc)
            try:
                _save_state({"last_error": str(exc)[:300]})
            except OSError:
                pass
        time.sleep(3600 if failures else 1800)


_started = {"thread": None}


def start_daily():
    """Called by the WSGI entry point (the server only)."""
    if _started["thread"] is not None or settings.APP_MODE or not services.billing_on():
        return
    thread = threading.Thread(target=_loop, name="cobranca-tarefas", daemon=True)
    _started["thread"] = thread
    thread.start()
