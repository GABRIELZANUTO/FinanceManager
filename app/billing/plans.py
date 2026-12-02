"""The plan table. Prices are NOT here: they are set in the Play Console and the app shows what
the Play reports. Limits and product codes are. ``modules`` is for the future (which parts of the
program a plan unlocks); nothing reads it yet."""
from dataclasses import dataclass

MB = 1024 * 1024
GB = 1024 * MB

# Plans a person can buy, then the two that carry no charge.
TRIAL = "teste"
COURTESY = "cortesia"


@dataclass(frozen=True)
class Plan:
    code: str
    name: str
    devices: object          # int, or None for no limit
    bytes: object            # int, or None for no limit
    product: str = ""        # subscription product in the Play ("" when it is not sold)
    modules: tuple = ()

    @property
    def paid(self):
        return bool(self.product)


PLANS = {
    "basico": Plan("basico", "Básico", 1, 50 * MB, "sync_basico"),
    "medio": Plan("medio", "Médio", 3, 200 * MB, "sync_medio"),
    "avancado": Plan("avancado", "Avançado", 5, 1 * GB, "sync_avancado"),
    TRIAL: Plan(TRIAL, "Teste grátis", 3, 200 * MB),
    COURTESY: Plan(COURTESY, "Cortesia", None, None),
}

PLAN_CHOICES = tuple((p.code, p.name) for p in PLANS.values())
BY_PRODUCT = {p.product: p for p in PLANS.values() if p.product}
TRIAL_DAYS = 10
PURGE_DAYS = 30
ON_HOLD_DAYS = 30


def get(code):
    return PLANS.get(code)


def for_product(product_id):
    return BY_PRODUCT.get(product_id)
