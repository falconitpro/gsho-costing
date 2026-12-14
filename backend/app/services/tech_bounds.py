"""Безопасная проверка всей области допуска, а не только номинала."""
import re
from decimal import Decimal
from .offers_service import _N, _U, _UNITS, _OP, req_status

PROMPT = re.compile(r"(?:указать|укажите|указать значение|указать параметр|уточнить у завода|предоставить данные|please specify|请填写|请注明)[.:]?", re.I)
BOUND = re.compile(fr"(не менее|не более|минимум|максимум|от|до|>=|<=|≥|≤|>|<|=)?\s*({_N})\s*({_U})?", re.I)
SPAN = re.compile(fr"(?:от\s+)?({_N})\s*(±|\+/-|–|…|до| - )\s*({_N})\s*({_U})?",re.I)


def region(raw, default):
    bound = BOUND.fullmatch(raw)
    span = SPAN.fullmatch(raw)
    if not (bound or span):
        return None
    suffix = (bound[3] if bound else span[4]) or default
    if suffix and suffix not in _UNITS and suffix not in {"%", "°C", "ч", "мин", "шт.", "км/ч", "кН", "°"}:
        return None
    kind, scale = _UNITS.get(suffix, (suffix, Decimal(1)))
    if default in _UNITS and _UNITS[default][0] != kind:
        return None
    def num(x):
        return Decimal(x.replace(" ","").replace(",","."))*scale
    if span:
        lo, hi = num(span[1]), num(span[3])
        if span[2] in ("±","+/-"):
            lo, hi = lo-hi, lo+hi
        return (kind,lo,hi,True,True) if lo <= hi else None
    value = num(bound[2])
    op = (bound[1] or "=").lower()
    op = _OP.get(op,op)
    return (kind, value if op[0]!="<" else Decimal("-Infinity"),
            value if op[0]!=">" else Decimal("Infinity"),op!=">",op!="<")


def compare(value, requirement, unit=""):
    a,b = (" ".join((s or "").split()) for s in (value,requirement))
    if not a or not b or max(len(a),len(b))>512 or max(sum(c.isdigit() for c in s) for s in (a,b))>24:
        return "unknown",""
    unit=(unit or "").strip()
    # Только полные эквиваленты. Не стираем отличия между < и ≤.
    def canonical(s):
        return re.sub(r"^(не ниже|не меньше|не выше|не больше|at least|at most|不小于|不大于|≧|≦|=>|=<)\s*(?=[+\-]?\d)",
                      lambda m: ">=" if m[1].lower() in ("не ниже","не меньше","at least","不小于","≧","=>") else "<=",s,flags=re.I)
    a,b=canonical(a),canonical(b)
    if unit:
        for raw in (a,b):
            form=BOUND.fullmatch(raw) or SPAN.fullmatch(raw)
            suffix=form.groups()[-1] if form else None
            if suffix and _UNITS.get(suffix,(suffix,))[0]!=_UNITS.get(unit,(unit,))[0]:
                return "unknown","Проверьте размерность значения и единицу характеристики."
    if PROMPT.fullmatch(b):
        if PROMPT.fullmatch(a) or a.casefold() in {"-", "—", "уточняется", "по запросу", "н/д", "нет данных", "неизвестно", "tbd", "не указано"}:
            return "unknown","Ответ не содержит конкретных данных"
        return "fact","Запрошено значение без предела. Завод должен подтвердить фактическое исполнение."
    if a.casefold() in {"погрузочно-доставочная машина (пдм)","погрузочно-доставочная машина"} and b.casefold()=="пдм":
        return "match",""
    x,y = region(a,unit), region(b,unit)
    if not x or not y or x[0]!=y[0]:
        return req_status(a,b,unit),""
    _,lo,hi,left,right = x
    _,low,high,inc_l,inc_r = y
    if ((lo>low or lo==low and (inc_l or not left)) and
            (hi<high or hi==high and (inc_r or not right))):
        return "match",""
    if (lo>high or hi<low or lo==high and not (left and inc_r)
            or hi==low and not (right and inc_l)):
        return "mismatch",""
    detail = "Часть допуска выходит за требование. Запросите гарантированный предел."
    if lo.is_finite() and hi.is_finite():
        factor = _UNITS.get(unit,("",Decimal(1)))[1]
        display = unit or ("мм" if x[0]=="длина" else "")
        if display and (not unit or unit in _UNITS or unit==x[0]):
            detail = f"Границы {lo/factor:f}…{hi/factor:f} {display}. "+detail
    return "unknown",detail
