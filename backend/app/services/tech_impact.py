"""Внутреннее приложение к решению. Не включать в снимки и внешние файлы."""
from decimal import Decimal


def simulate(inp, pid, oid):
    from ..calc.costing import calc_deal
    from .technical_case import check
    trial = inp.model_copy(deep=True)
    position = next((p for p in trial.positions if p.id == pid), None)
    check(position and any(o.id == oid for o in position.local_options), "Опция отсутствует в расчёте", 409)
    position.local_options = [o for o in position.local_options if o.id != oid]
    variants = [v for v in inp.variants if pid in v.position_ids]
    check(variants, "Добавьте позицию в вариант расчёта")
    before, after = calc_deal(trial).variants, calc_deal(inp).variants
    def metrics(v):
        return dict(cost=v.cost_total_rub, margin=v.margin_pct, days=v.delivery_days, profit=v.profit_rub)
    return [dict(name=v.name, before=metrics(before[v.id]["base"]), after=metrics(after[v.id]["base"]))
            for v in variants]


def pricing(pos, approved):
    for o in pos.local_option_rows:
        if o.id not in approved:
            continue
        factor = max(1, pos.qty) if o.per_unit else 1
        qty = (o.qty or 1) * factor
        approved[o.id]["impact"] = dict(
            qty=qty, perUnit=o.per_unit, currency=o.currency or "RUB",
            purchase=str(Decimal(str(o.cost or 0)) * qty),
            install=str(Decimal(str(o.install_cost_rub or 0)) * factor if o.needs_install else 0),
            lead=o.supplier_lead_days or 0, days=o.install_days if o.needs_install else 0,
            installer=("Подрядчик" if o.installer == "contractor" else "Сервис") if o.needs_install else "Без монтажа",
            supplier=o.supplier or "Поставщик не указан",
        )


def consequences(pos, old, inputs):
    result = []
    if pos.qty != old["qty"]:
        result.append(["Количество", old["qty"], pos.qty, "Проверить расчёт и документы"])
    if pos.model != old["model"]:
        result.append(["Модель", old["model"], pos.model, "Проверить профиль и запросить подтверждение"])
    before = {}
    for key, r in old["rows"].items():
        for ref in r.get("legacy") or [key]:
            if ref.startswith("position.") and r.get("requirement"):
                before[ref[9:]] = r
    for item in inputs:
        r = before.pop(item["id"], {})
        was, now = r.get("requirement", ""), item["customer_requirement_ru"]
        if was == now and (not was or item["unit"] == r["unit"]):
            continue
        reason = ("Предложить исключение" if not now else "Дополнительный запрос" if not was
                  else "Повторное согласование" if r.get("critical") else "Заново сравнить с ответом")
        result.append([item["name_ru"], (was+" "+r.get("unit","")).strip() if was else "",
                       (now+" "+item["unit"]).strip() if now else "", reason])
    for r in before.values():
        result.append([r["name"], r["requirement"], "", "Проверить исключение"])
    return result
