"""D-347: статья банковской операции — за что заплатили или от кого получили.

Порядок: указана человеком → статья бюджета (БДР) → конвертация, депозит, свой счёт, компания группы → правило контрагента →
разнесение на обязательство → слова в назначении платежа. Не узнали — «Без статьи»: догадка не выдаётся за факт.
Статьи расходов бюджета общие с БДР: назначение хранится в fin_tx_budget. В БДР попадает только назначенное человеком или
его правилом; распознанное по словам — нет.
"""
from __future__ import annotations

import re
from decimal import Decimal
from typing import Optional

from fastapi import HTTPException
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from ...models import FinanceCategoryRule, FinanceTransaction, FinanceTxCategory, FinBudgetRule, FinTxBudget
from ..counterparty_groups import is_bank
from ..deal_service import audit
from . import counterparties as cps

NONE = "none"
OWN: dict[str, tuple[str, str]] = {   # код: (название, направление: in | out | any)
    "clients": ("Оплата от клиентов", "in"), "interest_in": ("Проценты по депозитам и остаткам", "in"), "loan_in": ("Кредиты и займы полученные", "in"),
    "refund_in": ("Возвраты нам", "in"), "other_in": ("Прочие поступления", "in"),
    "supplier": ("Поставщики и товар", "out"), "logistics": ("Логистика и таможня", "out"), "accountable": ("Подотчётные суммы", "out"),
    "loan_out": ("Возврат и выдача займов и кредитов", "out"), "leasing": ("Лизинг", "out"), "insurance": ("Страхование", "out"),
    "refund_out": ("Возвраты клиентам", "out"),
    "group": ("Компании группы", "any"), "own": ("Между своими счетами", "any"), "deposit": ("Депозиты", "any"), "fx": ("Конвертация валюты", "any"),
    NONE: ("Без статьи", "any"),
}
INTERNAL = ("own", "deposit", "fx")   # деньги остались у компании — не приход и не расход

_R = lambda s: re.compile(s, re.I)   # noqa: E731
_FX = _R(r"конверс|(?:покупк|продаж)\w*\s+(?:иностранн\w*\s+)?валют")
_DEPOSIT = _R(r"(?:размещен|возврат|перечислен|пополнен)\w*\s+(?:\w+\s+){0,3}депозит|депозит\w*\s+(?:размещ|возвра)")
_INTEREST = _R(r"(?:погашен|уплат|оплат|выплат|начислен)\w*\s+(?:\w+\s+)?процент|процент\w*\s+(?:по|за)\b")
_TAXMAN = _R(r"\bИ?ФНС\b|казначейств|\bУФК\b|социальн\w*\s+фонд|\bСФР\b|\bФСС\b|налогов")
_OUT: list[tuple[str, re.Pattern]] = [
    ("interest", _R(r"(?:погашен|уплат|оплат|выплат)\w*\s+(?:\w+\s+)?процент")),
    ("loan_out", _R(r"основн\w*\s+долг|(?:погашен|возврат|предоставлен|выдач|выдан)\w*\s+(?:\w+\s+){0,3}(?:займ|кредит|ссуд)")),
    ("accountable", _R(r"под\s*отч[её]т")),
    ("insurance", _R(r"страхов\w*\s+(?:преми|взнос\w*\s+по\s+(?:договор|полис)|полис)|\bДМС\b|\bОСАГО\b|\bКАСКО\b")),
    ("payroll_tax", _R(r"страхов\w*\s+взнос|\bНДФЛ\b|травматизм")),
    ("payroll", _R(r"заработн|зарплат|\bпреми[яию]\b|отпускн|больничн|при\s+увольнен|алимент|материальн\w*\s+помощ|вознагражд\w*\s+(?:по\s+)?(?:труд|ГПХ|сотрудник)")),
    ("leasing", _R(r"лизинг")),
    ("rent", _R(r"аренд|субаренд")),
    ("travel", _R(r"командиров|авиабилет|ж/?д\s*билет|гостиниц|проживан|корпоративн\w*\s+обслуж")),
    ("logistics", _R(r"перевоз|экспедир|экспедиц|транспортн\w*\s+услуг|доставк|логист|таможен|\bСВХ\b|фрахт|\btransport|freight")),
    ("transport", _R(r"\bГСМ\b|топлив|бензин|дизел\w*\s+топ|нефтепродукт|шиномонтаж|автомойк|парков|каршеринг|такси")),
    ("it", _R(r"услуг\w*\s+связ|интернет|телефон|хостинг|сервер|\b1С\b|программн\w*\s+обеспеч|лицензи\w*\s+(?:ПО|на\s+программ)|домен|электронн\w*\s+подпис|сертификат\w*\s+ключ")),
    ("marketing", _R(r"реклам|выставк|маркетинг|полиграф|сувенир|календар")),
    ("legal", _R(r"юридич|консультац|аудит|нотари|госпошлин|государственн\w*\s+пошлин")),
    ("office", _R(r"канцел|клининг|уборк|питьев|хозяйственн|спецодежд|мебел|коммунальн|электроэнерг")),
    ("supplier", _R(r"запасн\w*\s+част|запчаст|\bЗИП\b|товар|оборудован|постав[кщ]|equipment|\bgoods\b|spare\s+part")),
]
_BANK_FEE = _R(r"комисс|\bком\.|\bком-я|ежемес|вознагражден|пакет\w*\s+услуг|обслуживан|гаранти|\bРКО\b|валютн\w*\s+контрол|вал\.?\s*контрол|эквайр")
_IN: list[tuple[str, re.Pattern]] = [
    ("loan_in", _R(r"\bзайм|кредит|\bссуд|транш")),
    ("refund_in", _R(r"возврат|возмещен|ошибочно")),
    ("clients", _R(r"оплат|аванс|предоплат|за\s+товар|по\s+договор|по\s+сч[её]т|запасн\w*\s+част|payment")),
]


def catalog(db: Session) -> dict[str, dict]:
    """Все статьи: свои и действующие статьи бюджета. budget — статья учитывается в БДР."""
    from .plan_pnl import items
    out = {k: {"code": k, "title": t, "direction": d, "internal": k in INTERNAL, "budget": False} for k, (t, d) in OWN.items() if k != NONE}
    for i in items(db, active_only=False):
        out[i.code] = {"code": i.code, "title": i.title, "direction": "out", "internal": False, "budget": True, "archived": not i.is_active}
    out[NONE] = {"code": NONE, "title": OWN[NONE][0], "direction": "any", "internal": False, "budget": False}
    return out


def cp_key(tx, payee: str = "") -> str:
    """Контрагент для группировки и правил. У {VO…} ИНН принадлежит банку-посреднику, поэтому ключ — получатель из назначения."""
    if cps.is_fx(tx.purpose):
        return ("fx:" + cps.name_key(payee or tx.counterparty_name))[:255]
    inn = (tx.counterparty_inn or "").strip()
    return "inn:" + inn if inn else ("name:" + cps.name_key(tx.counterparty_name))[:255]


def can_remember(tx) -> bool:
    """Через банк идут и зарплата, и комиссии, и кредит — одна статья на все его операции была бы ошибкой."""
    return not is_bank(cps.clean_name(tx.counterparty_name)) or cps.is_fx(tx.purpose)


def guess(tx, match: Optional[dict], allocated_kind: str = "") -> str:
    """Статья по содержанию операции — без назначенных человеком и без своих счетов."""
    p, name = tx.purpose or "", cps.clean_name(tx.counterparty_name)
    kind = (match or {}).get("kind")
    if tx.direction == "in":
        if _INTEREST.search(p):
            return "interest_in"
        if allocated_kind == "client":
            return "clients"
        hit = next((c for c, rx in _IN if rx.search(p)), NONE)
        return "clients" if hit == NONE and kind == "client" else hit
    if allocated_kind:
        return "supplier" if allocated_kind == "factory" else "logistics" if (match or {}).get("group") in ("carrier", "customs") else "supplier"
    if _TAXMAN.search(name):
        return "payroll_tax" if re.search(r"страхов\w*\s+взнос|\bНДФЛ\b|травматизм", p, re.I) else "taxes"
    bank = is_bank(name)
    if cps.is_fx(p) and not (bank and re.search(r"комисс", p, re.I)):
        return "supplier"
    for code, rx in _OUT:
        if code == "leasing" and bank and not re.search(r"договор\w*\s+лизинг", p, re.I):
            continue
        if bank and code in ("logistics", "supplier", "legal", "it", "transport", "office", "travel") and _BANK_FEE.search(p):
            return "bank"
        if rx.search(p):
            return code
    if bank:
        return "bank" if _BANK_FEE.search(p) else NONE
    by_group = {"carrier": "logistics", "customs": "logistics", "insurance": "insurance", "lease": "rent", "telecom_it": "it", "consulting": "legal",
                "marketing": "marketing", "travel": "travel", "office": "office", "utilities": "office", "parts_supplier": "supplier", "certification": "supplier"}
    if kind == "other" and match.get("group") in by_group:
        return by_group[match["group"]]
    return "supplier" if kind == "factory" else NONE


LINK_REQUIRED = {"clients", "supplier", "logistics"}


def needs_work(code: str, how: str, used: Decimal, amount: Decimal) -> bool:
    """Остаток частичного разнесения нельзя скрыть статьёй. Догадка не закрывает очередь."""
    return used < amount and (used > 0 or code in LINK_REQUIRED or code == NONE or how == "auto")


def classify(db, txs):
    """Одинаковые подсказки в выписке, сверке и БДДС. Правила не записываем при чтении."""
    rs = Resolver(db)
    matches = cps.resolve(db, [{"counterparty_inn": t.counterparty_inn, "counterparty_name": t.counterparty_name,
                                "purpose": t.purpose, "direction": t.direction} for t in txs], "counterparty_name")
    return rs, {t.id: rs.of(t, w["match"], w["skip"], cp_key(t, w["payee"])) for t, w in zip(txs, matches)}


class Resolver:
    """Статьи для набора операций: справочники читаются один раз."""

    def __init__(self, db: Session):
        from ...models import FinanceAccount, LegalEntity, LegalProfile
        from .fx import leg_ids
        self.catalog = catalog(db)
        self.manual = {r.transaction_id: r.code for r in db.scalars(select(FinanceTxCategory)).all()}
        self.budget = {r.transaction_id: (r.item_code, r.auto) for r in db.scalars(select(FinTxBudget)).all()}
        self.rules = {(r.cp_key, r.direction): r.code for r in db.scalars(select(FinanceCategoryRule)).all()}
        self.legs = leg_ids(db)
        self.acc_entity = {a.id: a.legal_entity_id for a in db.scalars(select(FinanceAccount)).all()}
        self.ent_inns: dict[str, set[str]] = {}
        for p in db.scalars(select(LegalProfile).where(LegalProfile.owner_kind == "own")).all():
            if (p.tax_number or "").strip():
                self.ent_inns.setdefault(p.owner_id, set()).add(p.tax_number.strip())
        self.ent_name = {e.id: cps.name_key(e.name) for e in db.scalars(select(LegalEntity)).all()}

    def _side(self, tx, match: Optional[dict]) -> str:
        ent = self.acc_entity.get(tx.account_id or "")
        inn = (tx.counterparty_inn or "").strip()
        if not cps.is_fx(tx.purpose) and inn and inn in self.ent_inns.get(ent or "", ()):
            return "own"
        return "own" if ent and self.ent_name.get(ent) and self.ent_name[ent] == cps.name_key((match or {}).get("name") or "") else "group"

    def of(self, tx, match: Optional[dict], skip: str, key: str, allocated_kind: str = "") -> tuple[str, str]:
        """→ (код, откуда: manual | rule | auto)."""
        code, how = self._of(tx, match, skip, key, allocated_kind)
        return (code, how) if code in self.catalog else (NONE, "auto")

    def _of(self, tx, match, skip, key, allocated_kind) -> tuple[str, str]:
        if tx.id in self.manual:
            return self.manual[tx.id], "manual"
        if tx.id in self.budget:
            code, auto = self.budget[tx.id]
            return code, "rule" if auto else "manual"
        p = tx.purpose or ""
        own = (match or {}).get("kind") == "own" or skip == "own"
        if tx.origin_type == "fx" or tx.id in self.legs or _FX.search(p) and (own or is_bank(tx.counterparty_name)) and not _BANK_FEE.search(p):
            return "fx", "auto"
        if _DEPOSIT.search(p) and not _INTEREST.search(p):
            return "deposit", "auto"
        if own:
            return self._side(tx, match), "auto"
        if (key, tx.direction) in self.rules and can_remember(tx):
            return self.rules[(key, tx.direction)], "rule"
        return guess(tx, match, allocated_kind), "auto"


def not_expense(db: Session) -> set[str]:
    """Операции, которым человек указал статью вне бюджета (возврат займа, поставщик): в БДР и очередь «без статьи» не попадают."""
    return set(db.scalars(select(FinanceTxCategory.transaction_id).where(FinanceTxCategory.code != NONE)).all())


def assign(db: Session, user, txs: list[FinanceTransaction], code: str, remember: bool) -> int:
    """Статья операциям; code='' — вернуть автоматическую. Статья бюджета пишется в БДР, прочие — отдельно; хранится одна."""
    from . import plan_pnl as pnl
    cat = catalog(db)
    if code and (code not in cat or code == NONE or cat[code].get("archived")):
        raise HTTPException(422, "Статья не найдена")
    want = cat[code]["direction"] if code else "any"
    if want != "any" and any(t.direction != want for t in txs):
        raise HTTPException(422, f"Статья «{cat[code]['title']}» — только для {'поступлений' if want == 'in' else 'списаний'}: снимите отметку с других операций")
    ids = [t.id for t in txs]
    if not code:
        db.execute(delete(FinTxBudget).where(FinTxBudget.transaction_id.in_(ids)))
        db.execute(delete(FinanceTxCategory).where(FinanceTxCategory.transaction_id.in_(ids)))
    elif cat[code]["budget"]:
        db.execute(delete(FinanceTxCategory).where(FinanceTxCategory.transaction_id.in_(ids)))
        pnl.assign(db, user, ids, code, False)
    else:
        db.execute(delete(FinTxBudget).where(FinTxBudget.transaction_id.in_(ids)))
        for t in txs:
            row = db.get(FinanceTxCategory, t.id)
            if row is None:
                db.add(FinanceTxCategory(transaction_id=t.id, code=code, assigned_by=user.id))
            else:
                row.code, row.assigned_by = code, user.id
                from datetime import datetime, timezone
                row.assigned_at = datetime.now(timezone.utc)
    if remember and code:
        for t in txs:
            if not can_remember(t):
                continue
            key = cp_key(t, cps.fx_payee(t.purpose))
            r = db.get(FinanceCategoryRule, (key, t.direction))
            if r is None:
                db.add(FinanceCategoryRule(cp_key=key, direction=t.direction, code=code, created_by=user.id))
            else:
                r.code, r.created_by = code, user.id
            if t.direction == "out":   # то же правило для БДР: статья бюджета — запомнить, другая — прежнее правило больше не действует
                k = pnl.cp_key(t)
                b = db.get(FinBudgetRule, k)
                if cat[code]["budget"] and not cps.is_fx(t.purpose):
                    if b is None:
                        db.add(FinBudgetRule(cp_key=k, item_code=code, created_by=user.id))
                    else:
                        b.item_code = code
                elif b is not None:
                    db.delete(b)
                auto = [x.id for x in db.scalars(select(FinanceTransaction).where(FinanceTransaction.direction == "out",
                        FinanceTransaction.id.in_(select(FinTxBudget.transaction_id).where(FinTxBudget.auto.is_(True))))).all() if pnl.cp_key(x) == k]
                db.execute(delete(FinTxBudget).where(FinTxBudget.transaction_id.in_(auto)))   # проставленное прежним правилом — по новому
            db.flush()
    db.flush()
    audit(db, user.id, None, "finance_transaction", ids[0] if len(ids) == 1 else "bulk", "category",
          after={"code": code or "auto", "count": len(ids), "remember": bool(remember), **({"ids": ids[:200]} if len(ids) > 1 else {})})
    return len(ids)
