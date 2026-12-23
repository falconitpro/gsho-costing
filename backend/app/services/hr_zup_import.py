"""D-241: загрузка кадровых данных сотрудников из 1С:Зарплата и управление персоналом (ЗУП) — файлом Excel / CSV.

Источник — отчёт ЗУП «Кадровые данные сотрудников» (или «Список сотрудников»), сохранённый как .xlsx (инструкция —
docs/operations/22_Загрузка_кадров_из_1С_ЗУП.md). Колонки находятся по заголовкам; лишние колонки не мешают.

Правила:
- ЗУП — источник кадровых данных; CRM ничего не отправляет обратно в 1С;
- сотрудник ищется по табельному номеру ЗУП (трудовые отношения у этого работодателя, `external_id`), затем по ФИО и дате приёма;
- новый — карточка + приём; подразделения и должности, которых нет, создаются;
- изменилось подразделение / должность / ставка — событие «Перевод» / «Ставка» датой «изменения действуют с»; есть дата увольнения — «Увольнение»;
- личные данные (дата рождения, СНИЛС, ИНН, паспорт, адреса, телефон…) — только при праве «Личные данные: правка», зашифрованно;
  непустые значения из ЗУП заменяют прежние, пустые ничего не стирают; оклад — только при праве «Оплата труда: правка», если изменился;
- проверка без записи (dry-run) возвращает что будет сделано; в ответ и в журнал попадают только названия полей, без значений;
- ИИ не используется: кадровые данные (класс 4) во внешние модели не передаются.
"""
from __future__ import annotations

import csv
import os
import re
from datetime import date, datetime, timezone
from typing import Any, Optional

ALIASES: dict[str, tuple[str, ...]] = {
    "tab_no": ("табельный номер", "таб. номер", "таб номер", "табельный", "таб. №", "таб.№", "таб №", "табельный №"),
    "fio": ("сотрудник", "фио", "физическое лицо", "ф.и.о.", "работник"),
    "last_name": ("фамилия",), "first_name": ("имя",), "middle_name": ("отчество",),
    "org": ("организация",),
    "department": ("подразделение",),
    "position": ("должность", "позиция штатного расписания"),
    "hire_date": ("дата приема", "дата приёма", "принят"),
    "term_date": ("дата увольнения", "уволен"),
    "kind": ("вид занятости",),
    "rate": ("количество ставок", "ставка", "кол-во ставок"),
    "birth_date": ("дата рождения",),
    "birth_place": ("место рождения",),
    "gender": ("пол",),
    "citizenship": ("гражданство", "страна гражданства"),
    "snils": ("снилс", "страховой номер"),
    "inn": ("инн",),
    "passport": ("паспорт", "паспортные данные", "документ, удостоверяющий личность", "удостоверение личности", "документ удостоверяющий личность"),
    "passport_series": ("серия документа", "серия паспорта", "серия"),
    "passport_number": ("номер документа", "номер паспорта"),
    "passport_issue_date": ("дата выдачи",),
    "passport_issued_by": ("кем выдан",),
    "passport_division_code": ("код подразделения",),
    "reg_address": ("адрес по прописке", "адрес регистрации", "адрес места жительства", "адрес по месту жительства"),
    "fact_address": ("фактический адрес", "адрес фактический", "адрес места пребывания", "адрес проживания"),
    "personal_phone": ("телефон", "мобильный телефон", "телефон мобильный", "личный телефон"),
    "personal_email": ("email", "e-mail", "электронная почта", "адрес электронной почты"),
    "salary": ("оклад", "тарифная ставка", "размер оплаты", "оклад (тариф)"),
}
PERSONAL = ("birth_date", "birth_place", "gender", "citizenship", "snils", "inn", "passport_series", "passport_number", "passport_issue_date",
            "passport_issued_by", "passport_division_code", "reg_address", "fact_address", "personal_phone", "personal_email")
LIMITS = {"birth_place": 255, "citizenship": 64, "passport_series": 16, "passport_number": 32, "passport_issued_by": 500,
          "passport_division_code": 16, "snils": 20, "inn": 16, "reg_address": 500, "fact_address": 500, "personal_phone": 32, "personal_email": 255}
COLUMN_TITLES = {"tab_no": "табельный номер", "fio": "ФИО", "last_name": "фамилия", "first_name": "имя", "middle_name": "отчество",
                 "org": "организация", "department": "подразделение", "position": "должность", "hire_date": "дата приёма",
                 "term_date": "дата увольнения", "kind": "вид занятости", "rate": "ставка", "salary": "оклад", "passport": "паспорт"}
FIELD_TITLES = {"birth_date": "дата рождения", "birth_place": "место рождения", "gender": "пол", "citizenship": "гражданство", "snils": "СНИЛС",
                "inn": "ИНН", "passport_series": "серия паспорта", "passport_number": "номер паспорта", "passport_issue_date": "дата выдачи паспорта",
                "passport_issued_by": "кем выдан паспорт", "passport_division_code": "код подразделения", "reg_address": "адрес регистрации",
                "fact_address": "фактический адрес", "personal_phone": "телефон", "personal_email": "почта"}
KINDS = {"основное место работы": "main", "основное": "main", "внутреннее совместительство": "internal_part", "внешнее совместительство": "external_part"}


def _norm(s: Any) -> str:
    return re.sub(r"\s+", " ", str(s or "").replace(" ", " ").replace("ё", "е").replace("Ё", "Е")).strip().lower()


def read_rows(path: str, filename: str) -> list[list[Any]]:
    ext = os.path.splitext(filename or path)[1].lower()
    if ext in (".csv", ".txt"):
        with open(path, "r", encoding="utf-8-sig", errors="replace") as f:
            sample = f.read(4096)
            f.seek(0)
            try:
                dialect = csv.Sniffer().sniff(sample, delimiters=";,\t")
            except csv.Error:
                dialect = csv.excel
                dialect.delimiter = ";"
            return [list(r) for r in csv.reader(f, dialect)]
    if ext == ".xls":
        raise ValueError("Старый формат .xls — в 1С сохраните отчёт как «Лист Excel 2007-… (.xlsx)»")
    from openpyxl import load_workbook
    wb = load_workbook(path, data_only=True, read_only=True)
    ws = wb.worksheets[0]
    return [list(r) for r in ws.iter_rows(values_only=True)]


def find_header(rows: list[list[Any]]) -> tuple[int, dict[str, int]]:
    """Строка заголовков — первая из 30, где есть ФИО (или фамилия) и ещё хотя бы одна известная колонка."""
    for i, r in enumerate(rows[:30]):
        cols: dict[str, int] = {}
        for j, c in enumerate(r):
            h = _norm(c).rstrip(":")
            if not h:
                continue
            for key, names in ALIASES.items():
                if key in cols:
                    continue
                if h in names or any(h.startswith(n) for n in names if len(n) > 5):
                    cols[key] = j
                    break
        if ("fio" in cols or "last_name" in cols) and len(cols) >= 2:
            return i, cols
    raise ValueError("Не найдена строка заголовков: нужна колонка «Сотрудник» (или «ФИО», «Фамилия») и хотя бы одна из «Табельный номер», "
                     "«Подразделение», «Должность», «Дата приема»")


def _date(v: Any) -> Optional[date]:
    if v in (None, ""):
        return None
    if isinstance(v, datetime):
        return v.date()
    if isinstance(v, date):
        return v
    s = str(v).strip()
    for fmt in ("%d.%m.%Y", "%d.%m.%Y %H:%M:%S", "%d.%m.%y", "%Y-%m-%d", "%Y-%m-%d %H:%M:%S"):
        try:
            return datetime.strptime(s, fmt).date()
        except ValueError:
            continue
    raise ValueError(f"дата «{s}» не распознана")


def _num(v: Any) -> Optional[float]:
    if v in (None, ""):
        return None
    if isinstance(v, (int, float)):
        return float(v)
    s = re.sub(r"[^\d,.\-]", "", str(v)).replace(",", ".")
    try:
        return float(s) if s else None
    except ValueError:
        return None


def _passport(s: str) -> dict:
    """«Паспорт гражданина РФ, серия: 45 08, № 123456, выдан: 01.02.2010, ОВД …, код подр.: 770-001» → поля."""
    out: dict = {}
    if not s:
        return out
    m = re.search(r"сери[яи][:\s]*([\d\s]{2,7})", s, re.I)
    if m:
        out["passport_series"] = re.sub(r"\s", "", m.group(1))
    m = re.search(r"(?:№|номер)[:\s]*(\d{5,10})", s, re.I)
    if m:
        out["passport_number"] = m.group(1)
    m = re.search(r"выдан[:\s]*(\d{2}\.\d{2}\.\d{4})", s, re.I)
    if m:
        out["passport_issue_date"] = datetime.strptime(m.group(1), "%d.%m.%Y").date().isoformat()
        rest = s[m.end():].strip(" ,;")
        rest = re.split(r",?\s*код подр", rest, flags=re.I)[0].strip(" ,;")
        if rest:
            out["passport_issued_by"] = rest[:500]
    m = re.search(r"код подр[а-я.]*[:\s]*(\d{3}-?\d{3})", s, re.I)
    if m:
        out["passport_division_code"] = m.group(1)
    return out


def parse(rows: list[list[Any]]) -> tuple[list[dict], list[dict], dict[str, int]]:
    """→ (записи, ошибки строк, колонки). Запись: tab_no, last/first/middle, department, position, hire_date, term_date, kind, rate, salary, personal{}."""
    hi, cols = find_header(rows)
    recs, errs = [], []
    for n, r in enumerate(rows[hi + 1:], start=hi + 2):
        def g(k: str) -> Any:
            j = cols.get(k)
            return r[j] if j is not None and j < len(r) else None
        fio = str(g("fio") or "").strip()
        ln, fn, mn = str(g("last_name") or "").strip(), str(g("first_name") or "").strip(), str(g("middle_name") or "").strip()
        first = _norm(next((c for c in r if c not in (None, "")), ""))
        if first.startswith(("итого", "всего")):
            continue
        if fio and not ln:
            parts = fio.split()
            ln, fn, mn = (parts + ["", "", ""])[0], (parts + ["", ""])[1] if len(parts) > 1 else "", " ".join(parts[2:])
        if not ln:
            if any(c not in (None, "") for c in r):
                low = _norm(" ".join(str(c) for c in r if c not in (None, "")))
                if not low.startswith(("итого", "всего")) and len(low) > 3:
                    errs.append({"row": n, "error": "нет ФИО — строка пропущена"})
            continue
        if not fn:
            errs.append({"row": n, "name": ln, "error": "нет имени — строка пропущена"})
            continue
        try:
            raw_tab = g("tab_no")
            tab_no = "" if raw_tab is None else str(raw_tab).strip()
            if len(tab_no) > 64:
                raise ValueError("табельный номер длиннее 64 символов — строка пропущена")
            rec = {"row": n, "tab_no": tab_no, "last_name": ln, "first_name": fn, "middle_name": mn,
                   "org": str(g("org") or "").strip(), "department": str(g("department") or "").strip(), "position": str(g("position") or "").strip(),
                   "hire_date": _date(g("hire_date")), "term_date": _date(g("term_date")),
                   "kind": KINDS.get(_norm(g("kind")), "main") if g("kind") else "main", "rate": _num(g("rate")), "salary": _num(g("salary"))}
            pers: dict = {}
            for k in PERSONAL:
                v = g(k)
                if v in (None, ""):
                    continue
                if k in ("birth_date", "passport_issue_date"):
                    pers[k] = _date(v).isoformat()
                elif k == "gender":
                    s = _norm(v)
                    pers[k] = "m" if s.startswith("муж") else "f" if s.startswith("жен") else ""
                elif k in ("snils", "inn"):
                    pers[k] = re.sub(r"[^\d\- ]", "", str(v)).strip()
                else:
                    pers[k] = str(v).strip()
            pers.update({k: v for k, v in _passport(str(g("passport") or "")).items() if k not in pers})
            rec["personal"] = {k: (v[:LIMITS[k]] if k in LIMITS else v) for k, v in pers.items() if v not in ("", None)}
        except ValueError as e:
            errs.append({"row": n, "name": f"{ln} {fn}", "error": str(e)})
            continue
        if rec["rate"] is not None and not (0 < rec["rate"] <= 2):
            rec["rate"] = None
        recs.append(rec)
    return recs, errs, cols


# ------------------------------------------------------------------ применение (или проверка без записи)

def apply(db, user_id: Optional[str], employer_id: str, recs: list[dict], on: date, dry: bool,
          can_personal: bool, can_pay: bool) -> dict:
    """Записи → изменения в CRM. dry=True — ничего не пишет (откат делает вызывающий), только итог."""
    import uuid
    from sqlalchemy import func, select
    from ..models import HrDepartment, HrEmployee, HrEmployeeEvent, HrEmployeePersonal, HrEmployment, HrPayRecord, HrPosition
    from . import hr_core as hc
    from . import hr_crypto
    from ..core.clock import today
    from .deal_service import audit

    depts = {_norm(d.name): d for d in db.scalars(select(HrDepartment).where(HrDepartment.employer_id == employer_id))
             if d.valid_to is None or d.valid_to >= on}
    poss = {_norm(p.name): p for p in db.scalars(select(HrPosition).where(HrPosition.employer_id == employer_id))}
    created = {"departments": 0, "positions": 0}

    def dept(name: str, start: date) -> Optional[str]:
        if not name:
            return None
        d = depts.get(_norm(name))
        if d is None:
            d = HrDepartment(employer_id=employer_id, name=name[:255], valid_from=min(start, on))
            db.add(d)
            db.flush()
            depts[_norm(name)] = d
            created["departments"] += 1
            audit(db, user_id, None, "hr_department", d.id, "create", comment="загрузка из 1С ЗУП")
        return d.id

    def pos(name: str) -> Optional[str]:
        if not name:
            return None
        p = poss.get(_norm(name))
        if p is None:
            p = HrPosition(employer_id=employer_id, name=name[:255])
            db.add(p)
            db.flush()
            poss[_norm(name)] = p
            created["positions"] += 1
            audit(db, user_id, None, "hr_position", p.id, "create", comment="загрузка из 1С ЗУП")
        return p.id

    def event(m: HrEmployment, kind: str, eff: date, data: dict) -> None:
        db.add(HrEmployeeEvent(employment_id=m.id, employee_id=m.employee_id, employer_id=m.employer_id, kind=kind, effective_from=eff,
                               data=data, comment="загрузка из 1С ЗУП", recorded_by=user_id))
        db.flush()
        audit(db, user_id, None, "hr_employment", m.id, kind, after={"fields": sorted(k for k in data if k != "reason")}, comment="загрузка из 1С ЗУП")

    out, counts = [], {"create": 0, "update": 0, "none": 0, "error": 0}
    seen_tab: set[str] = set()
    for r in recs:
        name = " ".join(x for x in (r["last_name"], r["first_name"], r["middle_name"]) if x)
        item = {"row": r["row"], "name": name, "tab_no": r["tab_no"], "changes": [], "warnings": []}
        sp = db.begin_nested()   # строка с ошибкой откатывается целиком, остальные — нет
        try:
            if r["tab_no"]:
                if r["tab_no"] in seen_tab:
                    raise ValueError("табельный номер повторяется в файле — строка пропущена")
                seen_tab.add(r["tab_no"])
            m = None
            if r["tab_no"]:
                m = db.scalars(select(HrEmployment).where(HrEmployment.employer_id == employer_id, HrEmployment.external_id == r["tab_no"])
                               .order_by(HrEmployment.start_date.desc())).first()
            if m is None and r["hire_date"]:
                cand = db.scalars(select(HrEmployment).join(HrEmployee, HrEmployee.id == HrEmployment.employee_id).where(
                    HrEmployment.employer_id == employer_id, HrEmployment.start_date == r["hire_date"],
                    func.lower(HrEmployee.last_name) == r["last_name"].lower(), func.lower(HrEmployee.first_name) == r["first_name"].lower())).all()
                m = cand[0] if len(cand) == 1 else None
            start = r["hire_date"] or on
            if m is None:
                if not r["hire_date"]:
                    raise ValueError("нет даты приёма — новый сотрудник не создан")
                e = HrEmployee(personnel_no=hc.next_personnel_no(db), last_name=r["last_name"][:128], first_name=r["first_name"][:128],
                               middle_name=r["middle_name"][:128], created_by=user_id)
                db.add(e)
                db.flush()
                audit(db, user_id, None, "hr_employee", e.id, "create", comment="загрузка из 1С ЗУП")
                if hc.overlaps(db, e.id, employer_id, r["hire_date"], r["kind"]):
                    raise ValueError("пересечение основного места работы")
                m = HrEmployment(employee_id=e.id, employer_id=employer_id, kind=r["kind"], start_date=r["hire_date"], external_id=r["tab_no"][:64])
                db.add(m)
                db.flush()
                data = {k: v for k, v in (("department_id", dept(r["department"], start)), ("position_id", pos(r["position"]))) if v}
                data["staff_slot_id"] = None
                if r["rate"] is not None:
                    data["rate"] = r["rate"]
                event(m, "hire", r["hire_date"], data)
                item["changes"].append("приём")
                if r["term_date"] and r["term_date"] >= r["hire_date"]:
                    event(m, "terminate", r["term_date"], {"reason": "по данным 1С ЗУП"})
                    m.end_date = r["term_date"]
                    item["changes"].append("увольнение")
                action = "create"
            else:
                e = db.get(HrEmployee, m.employee_id)
                action = "update"
                for k in ("last_name", "first_name", "middle_name"):
                    if r[k] and getattr(e, k) != r[k]:
                        setattr(e, k, r[k][:128])
                        item["changes"].append({"last_name": "фамилия", "first_name": "имя", "middle_name": "отчество"}[k])
                if r["tab_no"] and not m.external_id:
                    m.external_id = r["tab_no"][:64]
                    item["changes"].append("табельный номер ЗУП")
                if m.end_date is None:
                    evs = hc.events_of(db, [m.id])[m.id]
                    cur = hc.assignment_on(evs, max(on, m.start_date))
                    eff = max(on, m.start_date)
                    term = r["term_date"] if r["term_date"] and r["term_date"] >= m.start_date else None
                    if term:
                        dead = hc.cancelled_ids(evs)
                        if any(x.id not in dead and x.kind in ("transfer", "rate") and x.effective_from > term for x in evs):
                            raise ValueError("после даты увольнения в CRM есть переводы — отмените их в карточке и загрузите снова")
                    want = {}
                    di, pi = (dept(r["department"], start), pos(r["position"])) if not term or term >= eff else (None, None)
                    if di and cur.get("department_id") != di:
                        want["department_id"] = di
                    if pi and cur.get("position_id") != pi:
                        want["position_id"] = pi
                    if want:
                        want["staff_slot_id"] = None
                        event(m, "transfer", eff, want)
                        item["changes"].append("перевод: " + ", ".join(x for x, k in (("подразделение", "department_id"), ("должность", "position_id")) if k in want))
                    if (not term or term >= eff) and r["rate"] is not None and float(cur.get("rate") if cur.get("rate") is not None else 1) != r["rate"]:
                        event(m, "rate", eff, {"rate": r["rate"]})
                        item["changes"].append("ставка")
                    if term:
                        event(m, "terminate", term, {"reason": "по данным 1С ЗУП"})
                        m.end_date = term
                        if not dry:   # отключение входа — только при настоящей загрузке
                            hc.block_if_gone(db, e, today(), user_id)
                        item["changes"].append("увольнение")
                elif r["term_date"] is None and m.end_date:
                    item["warnings"].append("в CRM уволен, в ЗУП — нет даты увольнения: проверьте вручную (возможно, повторный приём)")
            # личные данные
            if r["personal"]:
                if not can_personal:
                    item["warnings"].append("личные данные пропущены: нет права «Личные данные: правка»")
                else:
                    row = db.get(HrEmployeePersonal, e.id)
                    old = hr_crypto.unseal(row.data_enc, row.kid, f"personal|{e.id}") if row and row.data_enc else {}
                    new = {**old, **r["personal"]}
                    changed = sorted(k for k in r["personal"] if old.get(k) != r["personal"][k])
                    if changed:
                        enc, kid = hr_crypto.seal(new, f"personal|{e.id}")
                        if row is None:
                            row = HrEmployeePersonal(employee_id=e.id)
                            db.add(row)
                        row.data_enc, row.kid, row.updated_by = enc, kid, user_id
                        row.fields = sorted(k for k, v in new.items() if v not in ("", None, []))
                        audit(db, user_id, None, "hr_employee", e.id, "personal_update", after={"fields": changed}, comment="загрузка из 1С ЗУП")
                        item["changes"].append("личные данные: " + ", ".join(FIELD_TITLES.get(k, k) for k in changed))
            # оклад
            if r["salary"] is not None and r["salary"] > 0:
                if not can_pay:
                    item["warnings"].append("оклад пропущен: нет права «Оплата труда: правка»")
                elif m.end_date is None:
                    rows = list(db.scalars(select(HrPayRecord).where(HrPayRecord.employment_id == m.id)))
                    dead = {x.cancels_id for x in rows if x.kind == "cancel"}
                    last = max((x for x in rows if x.kind == "salary" and x.id not in dead), key=lambda x: (x.effective_from, x.recorded_at or datetime.min.replace(tzinfo=timezone.utc)), default=None)
                    amount = hr_crypto.unseal(last.data_enc, last.kid, f"pay|{last.id}").get("amount") if last and last.data_enc else None
                    if amount != r["salary"]:
                        rid = str(uuid.uuid4())
                        data = {"amount": r["salary"], "currency": "RUB", "period": "month"}
                        enc, kid = hr_crypto.seal(data, f"pay|{rid}")
                        db.add(HrPayRecord(id=rid, employment_id=m.id, employee_id=m.employee_id, employer_id=employer_id, kind="salary",
                                           effective_from=max(on, m.start_date), data_enc=enc, kid=kid, comment="загрузка из 1С ЗУП", recorded_by=user_id))
                        db.flush()
                        audit(db, user_id, None, "hr_employment", m.id, "pay_salary", after={"fields": sorted(data)}, comment="загрузка из 1С ЗУП")
                        item["changes"].append("оклад")
            if action == "update" and not item["changes"]:
                action = "none"
            sp.commit()
        except ValueError as ex:
            sp.rollback()
            action = "error"
            item["error"] = str(ex)
            item["changes"] = []
        item["action"] = action
        counts[action] += 1
        out.append(item)
    return {"rows": out, "counts": counts, "created": created, "dry_run": dry}
