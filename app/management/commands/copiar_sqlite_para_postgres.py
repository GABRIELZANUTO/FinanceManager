"""Copy the old SQLite database of the site into Postgres, once.

Runs by itself from start.sh and is safe to run many times: it does nothing when there is no old
SQLite file (the "legado" alias, see settings.py), when Postgres already has users, or when the
marker file postgres_copiado.txt exists next to the SQLite file. The SQLite file is never deleted
or changed in place: a copy is kept as <arquivo>.antes-postgres before anything else.
"""
import json
import os
import shutil
import tempfile
from datetime import datetime
from pathlib import Path

from django.apps import apps
from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.core.management.base import BaseCommand, CommandError
from django.core.management.color import no_style
from django.db import DatabaseError, connections, models, transaction

from app.sync.capture import remote_writes

EXCLUDE = ["sessions", "contenttypes", "auth.permission", "admin.logentry"]
MARKER_NAME = "postgres_copiado.txt"
LEGACY = "legado"


class Command(BaseCommand):
    help = "Copia o banco SQLite antigo do site para o Postgres (uma vez, e confere as contagens)."

    def handle(self, *args, **options):
        if LEGACY not in connections.databases:
            self.stdout.write("Sem banco SQLite antigo para copiar. Nada a fazer.")
            return
        sqlite_path = Path(str(connections.databases[LEGACY]["NAME"]))
        marker = sqlite_path.parent / MARKER_NAME
        if marker.exists():
            self.stdout.write("A cópia para o Postgres já foi feita antes. Nada a fazer.")
            return
        user_model = get_user_model()
        try:
            has_users = user_model.objects.using("default").exists()
        except DatabaseError:
            has_users = False   # the Postgres tables do not exist yet
        if has_users:
            self.stdout.write("O Postgres já tem usuários. Nada a fazer.")
            return

        # The original is kept untouched. If an earlier try failed, the first copy stays (the
        # migrate below changes the SQLite file itself).
        backup = sqlite_path.with_name(sqlite_path.name + ".antes-postgres")
        if not backup.exists():
            shutil.copy2(sqlite_path, backup)
            wal = sqlite_path.with_name(sqlite_path.name + "-wal")
            if wal.exists():
                shutil.copy2(wal, backup.with_name(backup.name + "-wal"))
            self.stdout.write(f"Cópia de segurança do SQLite: {backup}")

        # The SQLite file may still be on an old migration; the dump uses the current models.
        call_command("migrate", database=LEGACY, interactive=False, verbosity=0)
        call_command("migrate", database="default", interactive=False, verbosity=0)

        tracked = [user_model] + list(apps.get_app_config("app").get_models(include_auto_created=True))

        fd, dump_path = tempfile.mkstemp(suffix=".json", prefix="copia-sqlite-")
        os.close(fd)
        try:
            self.dump(dump_path)
            with transaction.atomic(using="default"):
                # remote_writes: loading is not a user edit (no new versions, no sync log rows).
                with remote_writes():
                    try:
                        call_command("loaddata", dump_path, database="default", verbosity=0)
                    except Exception as exc:
                        raise CommandError(f"Falha ao carregar os dados no Postgres: {exc}") from exc
                self.reset_sequences(tracked)
                counts = self.compare(tracked)
        finally:
            try:
                os.remove(dump_path)
            except OSError:
                pass

        stamp = datetime.now().strftime("%d/%m/%Y %H:%M:%S")
        lines = [f"Copiado do SQLite para o Postgres em {stamp}.", ""]
        lines += [f"{name}: {total}" for name, total in counts]
        marker.write_text("\n".join(lines) + "\n", encoding="utf-8")
        self.stdout.write(self.style.SUCCESS("Cópia concluída e conferida. Linhas por tabela:"))
        for name, total in counts:
            if total:
                self.stdout.write(f"  {name}: {total}")

    def dump(self, path):
        """Dump the old database to a pure ASCII JSON file, after checking the text lengths."""
        import io

        out = io.StringIO()
        # use_base_manager: Transaction.objects hides the trash; the copy must take every row.
        call_command("dumpdata", database=LEGACY, exclude=EXCLUDE, natural_foreign=True, indent=None,
                     use_base_manager=True, stdout=out)
        data = json.loads(out.getvalue())
        too_long = self.find_too_long(data)
        if too_long:
            raise CommandError(
                "O Postgres recusa textos maiores que o limite do campo (o SQLite aceitava). "
                "Encurte estes valores no site antigo e rode de novo:\n" + "\n".join(too_long[:20])
                + (f"\n... e mais {len(too_long) - 20}." if len(too_long) > 20 else ""))
        with open(path, "w", encoding="utf-8") as handle:
            json.dump(data, handle, ensure_ascii=True)

    @staticmethod
    def find_too_long(data):
        found = []
        fields_cache = {}
        for entry in data:
            label = entry.get("model")
            if label not in fields_cache:
                try:
                    model = apps.get_model(label)
                except LookupError:
                    fields_cache[label] = {}
                else:
                    fields_cache[label] = {f.name: f.max_length for f in model._meta.concrete_fields
                                           if isinstance(f, models.CharField) and f.max_length}
            for name, value in (entry.get("fields") or {}).items():
                limit = fields_cache[label].get(name)
                if limit and isinstance(value, str) and len(value) > limit:
                    found.append(f"{label}.{name} (id {entry.get('pk')}): {len(value)} caracteres, limite {limit}")
        return found

    @staticmethod
    def reset_sequences(tracked):
        connection = connections["default"]
        if connection.vendor != "postgresql":
            return
        with connection.cursor() as cursor:
            for sql in connection.ops.sequence_reset_sql(no_style(), tracked):
                cursor.execute(sql)

    @staticmethod
    def compare(tracked):
        counts, different = [], []
        for model in tracked:
            old = model._base_manager.using(LEGACY).count()
            new = model._base_manager.using("default").count()
            counts.append((model._meta.label, new))
            if old != new:
                different.append(f"{model._meta.label}: SQLite {old}, Postgres {new}")
        if different:
            raise CommandError("As contagens não batem, nada foi gravado no Postgres:\n" + "\n".join(different))
        return counts
