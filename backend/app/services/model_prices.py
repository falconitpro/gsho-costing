"""Построчная цена без НДС в валюте КП. Деньги считаем в сотых долях валюты."""
from decimal import Decimal, ROUND_HALF_UP
from typing import Literal
from pydantic import BaseModel, Field
from .kp_people import KpForm


class Reduction(BaseModel):
    kind: Literal["percent", "amount"] = "percent"
    value: Decimal = Field(default=Decimal(0), ge=0, decimal_places=2, max_digits=16)


class UnitPrice(BaseModel):
    unit: Decimal = Field(gt=0, decimal_places=2, max_digits=16)
    discount: Reduction = Field(default_factory=Reduction)
    count: int = Field(default=0, ge=0)


class Schedule(KpForm):
    prices: dict[str, UnitPrice]
    discount: Reduction = Field(default_factory=Reduction)
    reason: str = Field(default="", max_length=500)


def rounded(n):
    return int(Decimal(n).quantize(Decimal(1), rounding=ROUND_HALF_UP))


def calculate(plan: Schedule, quantities: dict[str, int]) -> list[dict]:
    if not quantities or set(plan.prices) != set(quantities) or any(q < 1 for q in quantities.values()):
        raise ValueError("Укажите цену каждой действующей позиции")
    groups = []
    for pid, qty in sorted(quantities.items()):
        row = plan.prices[pid]
        base = int(row.unit * 100)
        cut = rounded(base * row.discount.value / 100) if row.discount.kind == "percent" else int(row.discount.value * 100)
        if row.count > qty or (cut and not row.count) or cut >= base:
            raise ValueError("Проверьте количество и скидку по модели: цена должна быть положительной")
        for n, unit in [(qty - row.count, base), (row.count, base - cut)]:
            if n:
                groups.append((pid, n, unit))
    disc = plan.discount
    each, remainder = divmod(int(disc.value * 100), sum(quantities.values())) if disc.kind == "amount" else (0, 0)
    out = []
    for pid, qty, unit in groups:
        extra = min(remainder, qty)
        remainder -= extra
        after = unit - (rounded(unit * disc.value / 100) if disc.kind == "percent" else each)
        for n, final in [(extra, after - 1), (qty - extra, after)]:
            if not n:
                continue
            if final <= 0:
                raise ValueError("Скидка обнуляет цену машины")
            out.append(dict(position_id=pid, qty=n, unit=final / 100, amount=n * final / 100))
    return out
