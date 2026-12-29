"""Юридический блок: китайские тексты закупочных документов (договор с китайским поставщиком, язык ru-zh).

Китайская колонка договора строится из тех же структурированных данных позиции, что и русская, — повторного ввода нет:
- наименование техники — из каталога модели (names.zh) или классификатора техники (MachineType.name_zh);
- условия оплаты — из графика платежей заводу (событие, доля, смещение, аккредитив);
- срок производства — из срока позиции (значение, единица, точка отсчёта);
- гарантия — из месяцев и моточасов позиции;
- сумма прописью — китайскими финансовыми цифрами (大写).
"""
from __future__ import annotations

from typing import Optional

from sqlalchemy import select
from sqlalchemy.orm import Session

EVENT_ZH = {
    "contract": "合同签订", "client_prepayment": "收到最终用户预付款", "lc_opened": "信用证开立", "factory_contract": "本合同签订",
    "factory_prepayment": "买方支付预付款", "readiness": "收到货物备妥待运通知", "shipment": "货物发运", "border": "货物通过中俄边境（CMR）",
    "declaration": "报关单放行", "delivery": "货物交付至最终用户", "commissioning": "设备调试完成", "runtime": "设备运行",
}
UNIT_ZH = {"calendar_days": "个日历日", "working_days": "个工作日", "weeks": "周", "months": "个月"}
START_ZH = {"factory_contract": "自本合同签订之日起", "factory_prepayment": "自收到预付款之日起"}
CURRENCY_ZH = {"CNY": "人民币", "USD": "美元", "EUR": "欧元", "RUB": "卢布", "KGS": "吉尔吉斯斯坦索姆"}


def _num(v) -> str:
    try:
        f = float(v)
    except (TypeError, ValueError):
        return str(v or "")
    return f"{f:g}"


def pay_text_zh(lines: list[dict] | None) -> str:
    """График платежей заводу по-китайски: «30% — 本合同签订后14个工作日内；70% — 收到货物备妥待运通知后14个工作日内».
    Для события «наработка» — число моточасов; аккредитив — «（信用证）»."""
    out = []
    for l in lines or []:
        ev = str(l.get("event") or "")
        ev = getattr(ev, "value", ev)
        title = EVENT_ZH.get(ev, ev)
        if ev == "runtime" and l.get("runtime_hours"):
            title = f"设备运行{_num(l['runtime_hours'])}工时"
        share = f"{_num(l['share_pct'])}%" if l.get("share_pct") is not None else _num(l.get("amount"))
        off = l.get("offset_days") or 0
        kind = "个工作日" if l.get("offset_kind") == "working" else "日"
        when = f"{title}后{off}{kind}内" if off else (f"{title}后" if ev == "runtime" else f"{title}时")
        out.append(f"{share} — {when}" + ("（信用证）" if l.get("via") == "lc" else ""))
    return "；".join(out)


def production_term_zh(term: dict | None, default_days: int | None) -> str:
    t = term or {}
    if t.get("unit") == "date" and t.get("fixed_date"):
        return f"{t['fixed_date']}前"
    v = t.get("value") or default_days
    if not v:
        return ""
    start = START_ZH.get(t.get("start_event") or "factory_contract", "")
    return f"{start}{_num(v)}{UNIT_ZH.get(t.get('unit') or 'calendar_days', '日')}内"


def warranty_zh(months: Optional[int], hours: Optional[float]) -> str:
    parts = []
    if months:
        parts.append(f"{months}个月")
    if hours:
        parts.append(f"{_num(hours)}工时")
    return "或".join(parts) + ("（以先到者为准）" if len(parts) == 2 else "")


_DIG = "零壹贰叁肆伍陆柒捌玖"
_UNITS = ["", "拾", "佰", "仟"]
_BIG = ["", "万", "亿", "万亿"]


def _four(g: int) -> str:
    s, zero = "", False
    for pos in range(3, -1, -1):
        d = (g // 10 ** pos) % 10
        if d == 0:
            zero = bool(s)
            continue
        if zero:
            s += "零"
        s += _DIG[d] + _UNITS[pos]
        zero = False
    return s


def int_zh(n: int) -> str:
    """Целое число китайскими финансовыми цифрами: 1771224 → 壹佰柒拾柒万壹仟贰佰贰拾肆; 100005 → 壹拾万零伍."""
    if n <= 0:
        return "零"
    groups = []
    while n:
        groups.append(n % 10000)
        n //= 10000
    out, need_zero = "", False
    for i in range(len(groups) - 1, -1, -1):
        g = groups[i]
        if g == 0:
            need_zero = bool(out)
            continue
        if out and (need_zero or g < 1000):
            out += "零"
        out += _four(g) + _BIG[i]
        need_zero = False
    return out


def amount_words_zh(v: float, currency: str) -> str:
    """Сумма прописью китайскими финансовыми цифрами: 1771224.65 CNY → «人民币壹佰柒拾柒万壹仟贰佰贰拾肆元陆角伍分»."""
    cur = CURRENCY_ZH.get((currency or "").upper(), currency or "")
    cents = int(round(float(v or 0) * 100))
    whole, jiao, fen = cents // 100, (cents // 10) % 10, cents % 10
    s = f"{cur}{int_zh(whole)}元" if whole or not cents else cur
    if not jiao and not fen:
        return s + "整"
    if jiao:
        s += _DIG[jiao] + "角"
    elif whole:
        s += "零"
    if fen:
        s += _DIG[fen] + "分"
    return s


def machine_name_zh(db: Session, pos) -> str:
    """Китайское наименование техники позиции — пара к русскому наименованию (pos.machine_type):
    тип позиции из каталога (D-352) → для прежних позиций вид модели или наименование → каталог модели (names.zh)."""
    from ..models import EquipmentModel, MachineType
    m = db.get(EquipmentModel, pos.equipment_model_id) if getattr(pos, "equipment_model_id", None) else None
    tid = getattr(pos, "machine_type_id", None) or (m.machine_type_id if m is not None else None)
    t = db.get(MachineType, tid) if tid else None
    if t is None or not t.name_zh:
        name = (getattr(pos, "machine_type", "") or "").strip()
        if name:
            t = db.scalars(select(MachineType).where(MachineType.name == name)).first() or t
    if t is not None and t.name_zh:
        return t.name_zh
    zh = (m.names or {}).get("zh") if m is not None else None
    if isinstance(zh, dict):
        zh = zh.get("full") or zh.get("short")
    return str(zh or "")
