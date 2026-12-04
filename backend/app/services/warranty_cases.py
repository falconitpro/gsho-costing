"""D-258: гарантийный случай — маршрут, решения, способы устранения, затраты и плательщик (предложение «Парк техники» v1, раздел 5).

Маршрут (5.2): клиент сообщил → диагностика и доказательства → претензия заводу → рассмотрение заводом → решение → устранение →
результат клиенту → закрыт. Этапы можно пропускать (случай, который BERGHAUS устраняет сам, к заводу не идёт) и возвращать;
каждый переход — запись в ленте машины с автором. Закрыть можно только с итогом и основанием; «не гарантийный» и «отменён» —
тоже закрытие. Решение и способ устранения — по словарю.
"""
from __future__ import annotations

STAGES = [
    ("reported", "Клиент сообщил"), ("diagnostics", "Диагностика"), ("claim", "Претензия заводу"), ("factory", "Рассмотрение заводом"),
    ("decision", "Решение принято"), ("remedy", "Устранение"), ("client", "Результат клиенту"), ("closed", "Закрыт"),
]
STAGE_TITLES = dict(STAGES)
DECISIONS = {"accepted": "Признан гарантийным", "partial": "Частичное покрытие", "rejected": "Отказ завода", "check": "Дополнительная проверка",
             "goodwill": "За счёт BERGHAUS (лояльность)", "not_warranty": "Не гарантийный случай"}
REMEDIES = {"repair": "Ремонт", "replace": "Замена узла", "part": "Поставка запчасти", "visit": "Выезд специалиста", "compensation": "Компенсация", "other": "Другое"}
PAYERS = {"factory": "Завод", "berghaus": "BERGHAUS", "client": "Клиент"}
COST_KINDS = {"parts": "Запчасти", "labor": "Работы", "travel": "Выезд / командировка", "logistics": "Доставка", "other": "Прочее"}
OPEN = [k for k, _ in STAGES if k != "closed"]


def stage_index(stage: str) -> int:
    keys = [k for k, _ in STAGES]
    return keys.index(stage) if stage in keys else 0


def cost_totals(costs: list[dict]) -> dict:
    """Итоги затрат по плательщику и валюте: {"factory": {"RUB": 1200.0}, ...}."""
    out: dict[str, dict[str, float]] = {}
    for c in costs or []:
        p, cur = c.get("payer") or "berghaus", (c.get("currency") or "RUB").upper()
        out.setdefault(p, {})
        out[p][cur] = round(out[p].get(cur, 0.0) + float(c.get("amount") or 0), 2)
    return out
