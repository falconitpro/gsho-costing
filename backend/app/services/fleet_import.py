"""D-261: загрузка поставленного парка из Excel — шаблон, пробный прогон с отчётом по строкам, затем загрузка исправных строк.

Правила (решение владельца 04.12: пока ручной ввод, импорт предусмотреть):
- клиент ищется по ИНН или точному названию; новых клиентов импорт не заводит — строка с неизвестным клиентом не грузится;
- машина с заводским номером, который уже есть в парке (или повторён в файле), не грузится — дублей не создаём;
- модель из каталога ГШО, если производитель и модель совпали; иначе — «другой производитель» (как в ручной форме);
- гарантия по умолчанию 12 месяцев от поставки, «условия не сверены с договором»; источник данных — «импорт».
"""
from __future__ import annotations

import io
import re
from datetime import date, datetime
from typing import Any, Optional

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

MAX_ROWS = 2000
MAX_BYTES = 5 * 1024 * 1024

# ключ, заголовок шаблона, обязательно, пример
COLUMNS: list[tuple[str, str, bool, Any]] = [
    ("client", "Клиент (ИНН или название)", True, "Пример: тестовый клиент"),
    ("manufacturer", "Производитель", True, "SANY"),
    ("model", "Модель", True, "SY750H"),
    ("machine_type", "Тип машины", False, "Экскаватор"),
    ("serial", "Заводской номер", False, "SY750H-001234"),
    ("year_made", "Год выпуска", False, 2024),
    ("delivered_on", "Дата поставки", False, "15.03.2025"),
    ("commissioned_on", "Дата ввода в эксплуатацию", False, "01.04.2025"),
    ("warranty_basis", "Гарантия от (поставки / ввода)", False, "поставки"),
    ("warranty_months", "Гарантия клиенту, мес.", False, 12),
    ("warranty_hours", "Гарантия клиенту, моточасов", False, 2000),
    ("fw_same", "Гарантия завода такая же (да / нет)", False, "да"),
    ("fw_basis", "Гарантия завода от (поставки / ввода)", False, ""),
    ("fw_months", "Гарантия завода, мес.", False, ""),
    ("fw_hours", "Гарантия завода, моточасов", False, ""),
    ("site", "Площадка", False, "Карьер Северный"),
    ("op_status", "Состояние", False, "в работе"),
    ("responsible", "Ответственный (почта сотрудника)", False, ""),
    ("warranty_doc", "Договор / документ гарантии", False, "Договор № 12-П от 10.01.2025"),
    ("comment", "Комментарий", False, ""),
]
_BY_HEADER = {h.lower(): k for k, h, _, _ in COLUMNS}
_ALIASES = {"клиент": "client", "инн": "client", "заводской №": "serial", "серийный номер": "serial", "vin": "serial",
            "дата отгрузки": "delivered_on", "ввод в эксплуатацию": "commissioned_on", "ответственный": "responsible"}

OP_STATUS = {"в работе": "working", "работает": "working", "простой": "idle", "в простое": "idle", "в ремонте": "repair", "ремонт": "repair",
             "резерв": "reserve", "в резерве": "reserve", "списана": "decommissioned", "выведена": "decommissioned", "списан": "decommissioned",
             "неизвестно": "unknown", "": "unknown"}
YES = {"да", "yes", "1", "true", "+", "такая же"}
NO = {"нет", "no", "0", "false", "-", "отличается"}


def template_bytes() -> bytes:
    from openpyxl import Workbook
    from openpyxl.styles import Font, PatternFill
    wb = Workbook()
    ws = wb.active
    ws.title = "Парк"
    ws.append([h + (" *" if req else "") for _, h, req, _ in COLUMNS])
    ws.append([ex for *_, ex in COLUMNS])
    for i, (_, h, req, _) in enumerate(COLUMNS, 1):
        c = ws.cell(row=1, column=i)
        c.font = Font(bold=True)
        if req:
            c.fill = PatternFill("solid", fgColor="FFF2CC")
        ws.column_dimensions[c.column_letter].width = max(14, min(36, len(h) + 4))
    ws.freeze_panes = "A2"
    info = wb.create_sheet("Как заполнять")
    for line in ("Одна строка — одна машина. Обязательные столбцы отмечены *. Строку-пример можно удалить.",
                 "Клиент — ИНН (10 или 12 цифр) или название точно как в CRM. Новых клиентов загрузка не заводит.",
                 "Заводской номер, который уже есть в парке, не загрузится — дубли не создаются.",
                 "Даты — ДД.ММ.ГГГГ. Гарантия по умолчанию — 12 месяцев от поставки; у завода — такая же.",
                 "Состояние: в работе, простой, в ремонте, резерв, списана.",
                 "Ответственный — рабочая почта сотрудника в CRM.",
                 "Условия гарантии после загрузки помечены «не сверены с договором» — сверьте в карточке машины.",
                 "Сначала нажмите «Проверить» — CRM покажет ошибки по строкам, ничего не записывая."):
        info.append([line])
    info.column_dimensions["A"].width = 110
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def _norm(s: str) -> str:
    s = re.sub(r"[«»\"'“”„]", "", (s or "").lower())
    s = re.sub(r"\b(ооо|оао|зао|пао|ао|ип|llc|ltd)\b", " ", s)
    return re.sub(r"\s+", " ", s).strip()


def _cell(v: Any) -> str:
    if v is None:
        return ""
    if isinstance(v, float) and v.is_integer():
        return str(int(v))
    if isinstance(v, (datetime, date)):
        return v.strftime("%d.%m.%Y")
    return str(v).strip()


def _date(v: Any) -> Optional[date]:
    if v in (None, ""):
        return None
    if isinstance(v, datetime):
        return v.date()
    if isinstance(v, date):
        return v
    s = str(v).strip()
    for fmt in ("%d.%m.%Y", "%d.%m.%y", "%Y-%m-%d", "%d/%m/%Y"):
        try:
            return datetime.strptime(s, fmt).date()
        except ValueError:
            pass
    raise ValueError(f"дата «{s}» — ожидается ДД.ММ.ГГГГ")


def _num(v: Any, what: str, lo: float, hi: float, integer: bool = False):
    if v in (None, ""):
        return None
    try:
        x = float(str(v).replace(",", ".").replace(" ", "").replace(" ", ""))
    except ValueError:
        raise ValueError(f"{what}: «{v}» — не число")
    if not lo <= x <= hi:
        raise ValueError(f"{what}: {x:g} — вне диапазона {lo:g}–{hi:g}")
    return int(x) if integer else x


def _basis(v: Any, what: str) -> str:
    s = _cell(v).lower()
    if not s or s.startswith("постав") or s.startswith("отгруз"):
        return "delivery"
    if s.startswith("ввод") or s.startswith("эксплуат"):
        return "commissioning"
    raise ValueError(f"{what}: «{v}» — укажите «поставки» или «ввода»")


def read_rows(data: bytes) -> list[dict]:
    """Строки файла как {ключ: значение}, с номером строки Excel. Заголовки сопоставляются без учёта регистра и звёздочки."""
    from openpyxl import load_workbook
    if len(data) > MAX_BYTES:
        raise ValueError("Файл больше 5 МБ — разбейте на части")
    try:
        wb = load_workbook(io.BytesIO(data), read_only=True, data_only=True)
    except Exception:
        raise ValueError("Не удалось прочитать файл — нужен Excel (.xlsx) по шаблону")
    ws = wb["Парк"] if "Парк" in wb.sheetnames else wb.worksheets[0]
    rows = ws.iter_rows(values_only=True)
    header = next(rows, None) or ()
    keys = []
    for h in header:
        t = _cell(h).rstrip("*").strip().lower()
        keys.append(_BY_HEADER.get(t) or _ALIASES.get(t))
    missing = [h for k, h, req, _ in COLUMNS if req and k not in keys]
    if missing:
        raise ValueError("В файле нет столбцов: " + ", ".join(missing) + ". Скачайте шаблон.")
    out = []
    for i, r in enumerate(rows, start=2):
        rec = {k: r[j] for j, k in enumerate(keys) if k and j < len(r)}
        if not any(_cell(v) for v in rec.values()):
            continue
        rec["_row"] = i
        out.append(rec)
        if len(out) > MAX_ROWS:
            raise ValueError(f"Больше {MAX_ROWS} строк — разбейте файл на части")
    return out


class _Lookup:
    def __init__(self, db: Session):
        from ..models import Client, ClientMachine, EquipmentModel, Factory, User
        self.db = db
        self.by_inn: dict[str, Any] = {}
        self.by_name: dict[str, list] = {}
        for c in db.scalars(select(Client)).all():
            if c.inn:
                self.by_inn[c.inn.strip()] = c
            for n in {_norm(c.name), _norm(c.full_name or "")} - {""}:
                self.by_name.setdefault(n, []).append(c)
        self.serials = {s.strip().lower() for s in db.scalars(select(ClientMachine.serial).where(ClientMachine.serial != "")).all() if s}
        self.factories = {}
        for f in db.scalars(select(Factory)).all():
            for n in {f.name, f.short_name or "", f.name_zh or ""} - {""}:
                self.factories[n.strip().lower()] = f
        self.models: dict[tuple[str, str], Any] = {}
        for em in db.scalars(select(EquipmentModel)).all():
            self.models.setdefault((em.factory_id, em.model.strip().lower()), em)
        self.users = {u.email.lower(): u for u in db.scalars(select(User).where(User.is_active.is_(True))).all()}

    def client(self, v: Any):
        s = _cell(v)
        digits = re.sub(r"\D", "", s)
        if digits and len(digits) in (10, 12) and digits == s.replace(" ", ""):
            c = self.by_inn.get(digits)
            if not c:
                raise ValueError(f"клиент с ИНН {digits} не найден — заведите его в справочнике клиентов")
            return c
        found = {c.id: c for c in self.by_name.get(_norm(s), [])}
        if not found:
            raise ValueError(f"клиент «{s}» не найден — укажите ИНН или заведите клиента в справочнике")
        if len(found) > 1:
            raise ValueError(f"клиент «{s}» — несколько совпадений, укажите ИНН")
        return next(iter(found.values()))


def _row_body(lk: _Lookup, rec: dict, seen: set[str]) -> tuple[dict, list[str], dict]:
    """Тело для формы машины (MachineIn), предупреждения и сведения для отчёта. Ошибки — ValueError с текстом для человека."""
    errs: list[str] = []
    warns: list[str] = []

    def take(fn, *a):
        try:
            return fn(*a)
        except ValueError as e:
            errs.append(str(e))
            return None

    cl = take(lk.client, rec.get("client"))
    manu, model = _cell(rec.get("manufacturer")), _cell(rec.get("model"))
    if not manu:
        errs.append("не указан производитель")
    if not model:
        errs.append("не указана модель")
    serial = _cell(rec.get("serial"))
    if serial:
        key = serial.lower()
        if key in lk.serials:
            errs.append(f"заводской номер {serial} уже есть в парке")
        elif key in seen:
            errs.append(f"заводской номер {serial} повторяется в файле")
        seen.add(key)
    else:
        warns.append("нет заводского номера — проверить дубли не получится")
    body: dict[str, Any] = {"client_id": cl.id if cl else "", "serial": serial[:128], "machine_type": _cell(rec.get("machine_type"))[:255],
                            "site": _cell(rec.get("site"))[:255], "comment": _cell(rec.get("comment"))[:2000],
                            "warranty_doc": _cell(rec.get("warranty_doc"))[:300], "data_source": "import", "origin": "berghaus"}
    f = lk.factories.get(manu.lower()) if manu else None
    em = lk.models.get((f.id, model.lower())) if f and model else None
    if em:
        body["equipment_model_id"] = em.id
        body["factory_id"] = em.factory_id
    else:
        body["other_manufacturer"], body["other_model"] = manu, model
        if f:
            body["factory_id"] = f.id
    body["year_made"] = take(_num, rec.get("year_made"), "год выпуска", 1950, 2100, True)
    body["delivered_on"] = take(_date, rec.get("delivered_on"))
    body["commissioned_on"] = take(_date, rec.get("commissioned_on"))
    from ..core.clock import today as msk_today
    for k, t in (("delivered_on", "дата поставки"), ("commissioned_on", "дата ввода")):
        if body.get(k) and body[k] > msk_today():
            errs.append(f"{t} в будущем")
    if not body.get("delivered_on"):
        warns.append("нет даты поставки — срок гарантии не посчитается")
    body["warranty_basis"] = take(_basis, rec.get("warranty_basis"), "гарантия от")
    wm = take(_num, rec.get("warranty_months"), "гарантия, мес.", 0, 240, True)
    body["warranty_months"] = 12 if wm is None and _cell(rec.get("warranty_months")) == "" else wm
    body["warranty_hours"] = take(_num, rec.get("warranty_hours"), "гарантия, моточасов", 0, 1_000_000)
    same = _cell(rec.get("fw_same")).lower()
    if same and same not in YES | NO:
        errs.append(f"«гарантия завода такая же»: «{rec.get('fw_same')}» — укажите да или нет")
    body["fw_same"] = same not in NO
    if not body["fw_same"]:
        body["fw_basis"] = take(_basis, rec.get("fw_basis"), "гарантия завода от")
        fm = take(_num, rec.get("fw_months"), "гарантия завода, мес.", 0, 240, True)
        body["fw_months"] = 12 if fm is None and _cell(rec.get("fw_months")) == "" else fm
        body["fw_hours"] = take(_num, rec.get("fw_hours"), "гарантия завода, моточасов", 0, 1_000_000)
    st = _cell(rec.get("op_status")).lower()
    if st not in OP_STATUS:
        errs.append(f"состояние «{rec.get('op_status')}» — в работе, простой, в ремонте, резерв или списана")
    body["op_status"] = OP_STATUS.get(st, "unknown")
    if body["op_status"] == "decommissioned":
        body["active"] = False
    resp = _cell(rec.get("responsible")).lower()
    if resp:
        u = lk.users.get(resp)
        if u is None:
            errs.append(f"ответственный {resp} не найден среди сотрудников")
        else:
            body["responsible_id"] = u.id
    if errs:
        raise ValueError("; ".join(errs))
    info = {"client": cl.name if cl else "", "machine": f"{manu} {model}".strip(), "serial": serial, "catalog": bool(em)}
    return {k: v for k, v in body.items() if v is not None}, warns, info


def run(db: Session, user_id: str, data: bytes, apply: bool) -> dict:
    """Пробный прогон (apply=False) ничего не записывает. Загрузка (apply=True) заводит только исправные строки."""
    from fastapi import HTTPException
    from pydantic import ValidationError

    from ..api.parts_fleet import MachineIn, _apply
    from ..models import ClientMachine, FleetImportReceipt
    import hashlib
    from . import fleet_parties as fp
    from .deal_service import audit
    rows = read_rows(data)
    digest = hashlib.sha256(data).hexdigest()
    if apply:
        # Между двумя импортами не должно быть окна между проверкой и записью.
        db.execute(select(func.pg_advisory_xact_lock(142, 1)))
    prior = {r.row_no: r.machine_id for r in db.scalars(select(FleetImportReceipt).where(
        FleetImportReceipt.file_hash == digest))}
    lk = _Lookup(db)
    seen: set[str] = set()
    report, created = [], []
    for rec in rows:
        item = {"row": rec["_row"], "ok": False, "errors": [], "warnings": []}
        try:
            if rec["_row"] in prior:
                raise ValueError("Строка уже есть в парке (исходный файл ранее загружен)")
            body, warns, info = _row_body(lk, rec, seen)
            item.update(info)
            item["warnings"] = warns
            mi = MachineIn(**body)
            sp = db.begin_nested()
            try:
                m = ClientMachine(created_by=user_id)
                _apply(db, m, mi)
                db.add(m)
                db.flush()
                if apply:
                    fp.ensure_primary(db, m)
                    db.add(FleetImportReceipt(file_hash=digest, row_no=rec["_row"], machine_id=m.id))
                    audit(db, user_id, None, "client_machine", m.id, "create", None, {"client": m.client_id, "serial": m.serial, "source": "import"})
                    sp.commit()
                    created.append(m.id)
                    item["id"] = m.id
                else:
                    sp.rollback()
            except BaseException:
                sp.rollback()
                raise
            item["ok"] = True
        except ValueError as e:
            item["errors"] = [s.strip() for s in str(e).split(";") if s.strip()]
        except ValidationError as e:
            item["errors"] = [f"{'.'.join(str(x) for x in err['loc'])}: {err['msg']}" for err in e.errors()][:5]
        except HTTPException as e:
            item["errors"] = [str(e.detail)]
        report.append(item)
    if apply:
        db.commit()
    else:
        db.rollback()
    ok = sum(1 for x in report if x["ok"])
    return {"apply": apply, "file_hash": digest, "total": len(report), "ok": ok, "errors": len(report) - ok, "created": len(created),
            "with_warnings": sum(1 for x in report if x["ok"] and x["warnings"]), "rows": report}
