"""D-326: загрузка согласованного пакета ЗИП производителя (первый — PAUS для ЕвроХим-ВолгаКалий, прайс 01.07.2021).

Книга выгрузки (подготовлена и согласована заранее): листы «1 Парк», «3 Каталог», «4 Применимость», «5 Цены …».
Заголовки — во 2-й строке, данные — с 3-й, первый столбец (A) пустой.

Правила (решения владельца):
- машины вносятся в парк клиента как сторонняя техника (марка, модель, серийный №); машина с тем же серийным № этой марки
  уже есть — не создаётся, попадает в отчёт;
- деталь ищется по каталожному № (точно или без ведущих нулей); найденная карточка не перезаписывается; несколько кандидатов —
  конфликт, деталь пропускается целиком (архивные не считаются, если действующая одна — D-327); новые карточки — производитель из файла, страна — Германия, источник excel;
  достроенное наименование помечается «нужно подтвердить», исходное наименование завода сохраняется;
- применимость — только строки «подтверждено, по серийному №»: модель другого производителя, серийный № с = по;
  «вероятно по модели» не хранится — подбор показывает такие детали сам (services.applicability.parts_for_machine);
- цены завода — в part_factory_prices (EXW, валюта, цена за N единиц, дата), повторная загрузка ничего не дублирует.
Проверка (dry_run) выполняет всё в транзакции и откатывает её — отчёт точный, в базе ничего не меняется.
"""
from __future__ import annotations

import io
import re
from datetime import date, datetime
from typing import Optional

from openpyxl import load_workbook
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..models import Client, ClientMachine, ClientSite, Part, PartApplicability, PartFactoryPrice

SHEET_FLEET, SHEET_CATALOG, SHEET_APPL = "1 Парк", "3 Каталог", "4 Применимость"
NEEDS_CHECK = "needs_check"
NAME_STATUSES = {"": "", NEEDS_CHECK: "Наименование нужно подтвердить"}
ORIGIN = {"сторонняя техника": "third_party", "берг-хаус": "berghaus", "аренда": "rental"}


class PackageError(ValueError):
    pass


def norm_article(a) -> str:
    """Ключ сравнения номера: без пробелов, точек и дефисов, верхний регистр, без ведущих нулей."""
    s = re.sub(r"[\s.\-/]", "", str(a or "")).upper()
    return s.lstrip("0") or s


def _s(v) -> str:
    if v is None:
        return ""
    if isinstance(v, float) and v.is_integer():
        v = int(v)
    return str(v).strip()


def _rows(ws) -> list[dict]:
    it = ws.iter_rows(min_row=2, values_only=True)
    head = [(_s(h)) for h in next(it)]
    out = []
    for i, r in enumerate(it, start=3):
        d = {h: r[j] for j, h in enumerate(head) if h and j < len(r)}
        if any(_s(v) for v in d.values()):
            d["_row"] = i
            out.append(d)
    return out


def _date(v) -> Optional[date]:
    if isinstance(v, datetime):
        return v.date()
    if isinstance(v, date):
        return v
    s = _s(v)
    for fmt in ("%Y-%m-%d", "%d.%m.%Y"):
        try:
            return datetime.strptime(s, fmt).date()
        except ValueError:
            pass
    return None


def parse(content: bytes) -> dict:
    try:
        wb = load_workbook(io.BytesIO(content), read_only=True, data_only=True)
    except Exception as e:  # noqa: BLE001
        raise PackageError(f"Файл не читается как Excel: {e}") from e
    price_sheet = next((n for n in wb.sheetnames if n.startswith("5 Цены")), None)
    missing = [n for n in (SHEET_FLEET, SHEET_CATALOG, SHEET_APPL) if n not in wb.sheetnames] + ([] if price_sheet else ["5 Цены …"])
    if missing:
        raise PackageError("В книге нет листов: " + ", ".join(missing))
    fleet = [{"client": _s(r.get("Клиент")), "site": _s(r.get("Площадка")), "make": _s(r.get("Марка")), "model": _s(r.get("Модель")),
              "serial": _s(r.get("Серийный №")), "origin": ORIGIN.get(_s(r.get("Происхождение")).lower(), "third_party"),
              "comment": _s(r.get("Комментарий")), "row": r["_row"]} for r in _rows(wb[SHEET_FLEET])]
    catalog = []
    for r in _rows(wb[SHEET_CATALOG]):
        st = _s(r.get("Статус наименования")).lower()
        mult = r.get("Кратность")
        catalog.append({"article": _s(r.get("Каталожный №")), "name": _s(r.get("Наименование")),
                        "name_status": NEEDS_CHECK if "нужно подтвердить" in st else "", "maker": _s(r.get("Производитель")),
                        "unit": _s(r.get("Ед.")) or "шт", "multiple": float(mult) if isinstance(mult, (int, float)) else None,
                        "name_source": _s(r.get("Наименование в файле PAUS")), "row": r["_row"]})
    appl = []
    for r in _rows(wb[SHEET_APPL]):
        st, lvl = _s(r.get("Статус")).lower(), _s(r.get("Уровень")).lower()
        appl.append({"article": _s(r.get("Каталожный №")), "make": _s(r.get("Марка")), "model": _s(r.get("Модель")),
                     "serial": _s(r.get("Серийный № (с = по)") or r.get("Серийный №")),
                     "load": st == "подтверждено" and lvl.startswith("серийн"), "basis": _s(r.get("Основание")), "row": r["_row"]})
    prices = []
    for r in _rows(wb[price_sheet]):
        p = r.get("Цена")
        if not isinstance(p, (int, float)) or p <= 0:
            continue
        per = r.get("Цена за, кол-во") or r.get("Цена за кол-во") or 1
        prices.append({"article": _s(r.get("Каталожный №")), "maker": _s(r.get("Поставщик")), "price": float(p),
                       "currency": _s(r.get("Валюта")) or "EUR", "per_qty": float(per) if isinstance(per, (int, float)) else 1.0,
                       "unit": _s(r.get("Ед.")) or "шт", "terms": _s(r.get("Условия")), "valid_from": _date(r.get("Действует с")),
                       "source": _s(r.get("Источник")), "row": r["_row"]})
    bad = [x["article"] for x in catalog if not re.fullmatch(r"[0-9A-Z]{6}", x["article"])]
    if bad:
        raise PackageError(f"Каталожные номера не из 6 знаков: {', '.join(bad[:10])}")
    return {"fleet": fleet, "catalog": catalog, "applicability": appl, "prices": prices, "price_sheet": price_sheet}


def _client(db: Session, name: str, client_id: Optional[str]) -> Client:
    if client_id:
        c = db.get(Client, client_id)
        if c is None:
            raise PackageError("Клиент не найден")
        return c
    found = db.scalars(select(Client).where(func.lower(Client.name).contains(name.lower()))).all()
    if len(found) != 1:
        raise PackageError(f"Клиент «{name}»: найдено {len(found)} — выберите клиента явно")
    return found[0]


def apply(db: Session, data: dict, user_id: Optional[str], client_id: Optional[str] = None, site_id: Optional[str] = None,
          dry_run: bool = True) -> dict:
    from ..api.parts_fleet import MachineIn, _apply as apply_machine
    from . import fleet_parties as fp

    rep: dict = {"dry_run": dry_run, "machines_created": [], "machines_existing": [], "site": "", "client": "",
                 "parts_created": 0, "parts_matched": 0, "parts_matched_list": [], "parts_conflicts": [], "names_to_confirm": 0,
                 "applicability_created": 0, "applicability_existing": 0, "applicability_not_loaded": 0, "applicability_no_part": 0,
                 "prices_created": 0, "prices_existing": 0, "prices_differ": [], "prices_no_part": 0}
    # --- парк
    clients = {x["client"] for x in data["fleet"]}
    if not client_id and len(clients) > 1:
        raise PackageError("В листе «1 Парк» несколько клиентов — загрузите по одному")
    cl = _client(db, next(iter(clients), ""), client_id)
    rep["client"] = cl.name
    site = None
    if site_id:
        site = db.get(ClientSite, site_id)
        if site is None or site.client_id != cl.id:
            raise PackageError("Площадка не найдена у этого клиента")
    else:
        names = {x["site"] for x in data["fleet"] if x["site"]}
        if names:
            site = db.scalars(select(ClientSite).where(ClientSite.client_id == cl.id, ClientSite.is_active.is_(True),
                                                       func.lower(ClientSite.name) == next(iter(names)).lower())).first()
    rep["site"] = site.name if site else (next((x["site"] for x in data["fleet"] if x["site"]), "") + " (площадки нет в справочнике — записана текстом)")
    for f in data["fleet"]:
        dup = db.scalars(select(ClientMachine).where(func.lower(ClientMachine.manufacturer) == f["make"].lower(),
                                                     ClientMachine.serial == f["serial"])).first()
        if dup:
            rep["machines_existing"].append(f"{f['make']} {f['model']} № {f['serial']}")
            continue
        body = MachineIn(client_id=cl.id, other_manufacturer=f["make"], other_model=f["model"], serial=f["serial"],
                         site=site.name if site else f["site"], origin=f["origin"], data_source="import", comment=f["comment"],
                         warranty_months=None, fw_months=None, **({"site_id": site.id} if site else {}))
        m = ClientMachine(created_by=user_id)
        apply_machine(db, m, body)
        db.add(m)
        db.flush()
        fp.ensure_primary(db, m)
        rep["machines_created"].append(f"{f['make']} {f['model']} № {f['serial']}")
    # --- каталог: все существующие карточки по ключу номера
    index: dict[str, list[str]] = {}
    archived: set[str] = set()
    for pid, art, oem, st in db.execute(select(Part.id, Part.article, Part.oem_number, Part.status)).all():
        if st == "archive":
            archived.add(pid)
        for k in {norm_article(art), norm_article(oem) if oem else None} - {None, ""}:
            index.setdefault(k, []).append(pid)
    by_article: dict[str, str] = {}
    for c in data["catalog"]:
        cand = sorted(set(index.get(norm_article(c["article"]), [])))
        if len(cand) > 1 and len([x for x in cand if x not in archived]) == 1:
            cand = [x for x in cand if x not in archived]        # D-327: архивный дубль не мешает — берётся действующая карточка
        if len(cand) > 1:
            rep["parts_conflicts"].append(c["article"])
            continue
        if cand:
            by_article[c["article"]] = cand[0]
            rep["parts_matched"] += 1
            if len(rep["parts_matched_list"]) < 200:
                rep["parts_matched_list"].append(c["article"])
            continue
        p = Part(article=c["article"], name_ru=c["name"], unit=c["unit"], multiple=c["multiple"], manufacturer=c["maker"] or "PAUS",
                 origin_country="Германия", source="excel", status="active", name_status=c["name_status"], name_source=c["name_source"],
                 created_by=user_id)
        db.add(p)
        db.flush()
        by_article[c["article"]] = p.id
        index.setdefault(norm_article(c["article"]), []).append(p.id)
        rep["parts_created"] += 1
        rep["names_to_confirm"] += c["name_status"] == NEEDS_CHECK
    # --- применимость (только подтверждённая по серийному №)
    pids = set(by_article.values())
    have = set()
    if pids:
        for pid, mk, mdl, sf, st in db.execute(select(PartApplicability.part_id, PartApplicability.other_manufacturer, PartApplicability.other_model,
                                                      PartApplicability.serial_from, PartApplicability.serial_to)
                                               .where(PartApplicability.part_id.in_(pids))).all():
            if sf == st:
                have.add((pid, (mk or "").lower(), (mdl or "").lower(), sf))
    for a in data["applicability"]:
        if not a["load"]:
            rep["applicability_not_loaded"] += 1
            continue
        pid = by_article.get(a["article"])
        if not pid:
            rep["applicability_no_part"] += 1
            continue
        key = (pid, a["make"].lower(), a["model"].lower(), a["serial"])
        if key in have:
            rep["applicability_existing"] += 1
            continue
        db.add(PartApplicability(part_id=pid, other_manufacturer=a["make"], other_model=a["model"], serial_from=a["serial"], serial_to=a["serial"],
                                 status="confirmed", basis_kind="supplier", basis=a["basis"], verified_by=user_id,
                                 verified_at=datetime.now().astimezone()))
        have.add(key)
        rep["applicability_created"] += 1
    # --- цены завода
    existing = {}
    if pids:
        for fp_ in db.scalars(select(PartFactoryPrice).where(PartFactoryPrice.part_id.in_(pids))).all():
            existing[(fp_.part_id, fp_.manufacturer.lower(), fp_.valid_from, fp_.source_ref)] = float(fp_.price)
    for pr in data["prices"]:
        pid = by_article.get(pr["article"])
        if not pid or pr["valid_from"] is None:
            rep["prices_no_part"] += 1
            continue
        ref = pr["source"]
        key = (pid, pr["maker"].lower(), pr["valid_from"], ref)
        cur = existing.get(key)
        if cur is not None:
            rep["prices_existing"] += 1
            if abs(cur - pr["price"]) > 1e-6 and len(rep["prices_differ"]) < 200:
                rep["prices_differ"].append(f"{pr['article']}: в базе {cur}, в файле {pr['price']}")
            continue
        terms = pr["terms"]
        db.add(PartFactoryPrice(part_id=pid, manufacturer=pr["maker"], price=pr["price"], currency=pr["currency"], per_qty=pr["per_qty"],
                                unit=pr["unit"], incoterms="EXW" if "EXW" in terms.upper() or not terms else terms[:8],
                                place="Германия" if "герман" in terms.lower() or not terms else terms[:128],
                                valid_from=pr["valid_from"], source=pr["source"], source_ref=ref, created_by=user_id))
        existing[key] = pr["price"]
        rep["prices_created"] += 1
    db.flush()
    rep["counts"] = {"machines": len(data["fleet"]), "catalog": len(data["catalog"]), "applicability": len(data["applicability"]),
                     "prices": len(data["prices"])}
    return rep
