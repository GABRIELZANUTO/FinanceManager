"""Daily billing jobs (there is no cron on Discloud; the web process also runs this once a day).

    python manage.py cobranca_tarefas

Expires trials and subscriptions that ended, warns 7, 3 and 1 day before the deletion, deletes the
data of accounts past their 30 days, and measures each account's use of the server."""
from django.core.management.base import BaseCommand

from app.billing import services


class Command(BaseCommand):
    help = "Expira planos vencidos, avisa, apaga dados após 30 dias e mede o consumo."

    def handle(self, *args, **options):
        counts = services.run_daily()
        self.stdout.write("Expirados: %(expired)d, avisos: %(warned)d, apagados: %(purged)d, medidos: %(measured)d" % counts)
