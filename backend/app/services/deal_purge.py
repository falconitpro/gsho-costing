"""Owner-only removal of a single deal. Never cascade into shared business records."""
import hashlib
import json
import os
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlsplit
from decimal import Decimal
import re
from uuid import uuid4

from fastapi import HTTPException
from sqlalchemy import and_, or_, select, true, text

from ..core.auth import require_step_up
from ..core.roles import Role
from ..core.config import get_settings
from ..models import Base, Deal, DealPurgeFile
from ..models.finance import FinanceObligation
from .deal_service import audit, lock_deal_numbers

OWNED = """
machine_type_requests kp_dispatches deal_participants factory_price_history client_price_history logistics_history
position_images local_options execution_stages factory_offers technical_releases
kp_revisions quote_links offer_prices file_download_requests negotiation_steps
deal_plan_baselines plan_deviation_notes deal_lost_lines legal_remarks client_requests
tasks approvals deal_feed notifications legal_zip_sets legal_packages competitor_offers
attachments deal_versions positions rfq_imports batches variants
""".split()
BLOCK = {
    "contracts": "договоры", "contract_claims": "претензии", "client_machines": "парк",
    "warranty_claims": "гарантия", "work_tasks": "рабочие задачи", "mail_messages": "почта",
    "kp_send_pending": "отправка КП", "finance_recognition_events": "признание доходов или расходов",
    "finance_questions": "вопросы финансам", "plan_fact_entries": "финансовый факт",
    "acceptance_units": "приёмка",
}


def allowed(user):
    owner = os.getenv("DEAL_PURGE_USER_ID", "").strip()
    return bool(owner and user.id == owner and Role.GD in user.roles and user.auth_method in ("password", "oidc"))


FILE_COLUMNS = ("storage_path", "excel_path", "excel_manager_path", "kp_path", "pdf_path", "file_path")


def link_to_deal(value, did):
    if not value:
        return False
    try:
        url = urlsplit(str(value))
        parts = unquote(url.path).split("/")
        return any(a == "deals" and b == did for a, b in zip(parts, parts[1:])) or did in parse_qs(url.query).get("deal_id", [])
    except ValueError:
        return False


def json_reference(value, did, attachment_ids):
    """Detect typed references, not arbitrary numerical values or free text."""
    if isinstance(value, dict):
        for k, v in value.items():
            if k in ("deal_id", "source_deal_id", "selected_deal_id", "parent_deal_id") and v == did:
                return True
            if k == "deal_ids" and isinstance(v, list) and did in v:
                return True
            if k == "attachment_id" and isinstance(v, str) and v in attachment_ids:
                return True
            if k == "attachment_ids" and isinstance(v, list) and any(isinstance(i, str) and i in attachment_ids for i in v):
                return True
            if k in ("url", "link", "source_url", "route") and isinstance(v, str) and link_to_deal(v, did):
                return True
            if json_reference(v, did, attachment_ids):
                return True
    elif isinstance(value, list):
        return any(json_reference(v, did, attachment_ids) for v in value)
    return False


def exact_link_ids(db, table, column, did):
    # SQL prefilter; parse exact path/query to avoid matching similar IDs.
    return [pk for pk, url in db.execute(select(*table.primary_key.columns, column).where(column.contains(did, autoescape=True)))
            if link_to_deal(url, did)]


def root_identity(kind):
    settings = get_settings()
    root = Path(settings.storage_local_root if kind == "local" else settings.quarantine_dir).resolve()
    return hashlib.sha256(f"{kind}:{root}".encode()).hexdigest()


def quarantine_path(key):
    # Only keys emitted by the scanner; never follow links in quarantine.
    if not re.fullmatch(r"[a-f0-9]{32}", key or ""):
        raise ValueError("Не подтверждён ключ карантина")
    settings = get_settings()
    root, storage = Path(settings.quarantine_dir).resolve(), Path(settings.storage_local_root).resolve()
    if root == storage or root.is_relative_to(storage) or storage.is_relative_to(root):
        raise ValueError("Карантин и хранилище должны быть раздельны")
    target = root / key
    if target.is_symlink():
        raise ValueError("Небезопасный путь карантина")
    return target


def shared_file(db, path):
    """Recheck operational references immediately before physical cleanup."""
    for table in Base.metadata.tables.values():
        if table.name in ("deal_purge_files", "audit_log", "security_events", "change_events"):
            continue
        keys = [k for k in FILE_COLUMNS if k in table.c]
        if keys and db.scalar(select(1).select_from(table).where(or_(*(table.c[k] == path for k in keys))).limit(1)):
            return True
    return False


def inspect_deal(db, user, did, confirmation=None):
    if not allowed(user):
        raise HTTPException(403, "Нет персонального разрешения")
    if confirmation:
        require_step_up(user)
        lock_deal_numbers(db)
        # Rare destructive action: fail fast if another writer is active. Many
        # legacy cross-references have no FK, so row locks alone are insufficient.
        if db.get_bind().dialect.name == "postgresql":
            db.execute(text("SET LOCAL lock_timeout = '2s'"))
            indirect = {"deals", "contracts", "office_docs", "signal_log", "assignments", "model_documents", "equipment_executions",
                        "part_applicability", "finance_allocations", "finance_transactions", "finance_balance_snapshots", "integration_log",
                        "fin_plan_explanations", "hr_case_links", "attachment_scans", "deal_purge_files", "kp_dispatch_recipients", "client_request_items",
                        "technical_factory_forms", "technical_pilot", "technical_revisions", "position_tech_params"}
            names = sorted(t.name for t in Base.metadata.tables.values() if t.name in indirect or "deal_id" in t.c or any(k in t.c for k in FILE_COLUMNS)
                           if t.name not in ("audit_log", "security_events", "change_events"))
            quoted = ", ".join(db.get_bind().dialect.identifier_preparer.quote(n) for n in names)
            db.execute(text(f"LOCK TABLE {quoted} IN SHARE ROW EXCLUSIVE MODE"))
    deal = db.scalar(select(Deal).where(Deal.id == did).with_for_update())
    if not deal or deal.deleted_at:
        raise HTTPException(404, "Сделка не найдена")
    tables = Base.metadata.tables
    blockers = []
    counts = {}
    digest = hashlib.sha256()
    queries = []
    files = set()
    quarantine = set()
    impact = {}
    paths_by_table = {}

    def check(label, name, condition):
        if db.scalar(select(1).select_from(tables[name]).where(condition).limit(1)):
            blockers.append(label)

    def include(name, condition):
        table = tables[name]
        rows = db.execute(select(table).where(condition).order_by(*table.primary_key.columns).with_for_update()).mappings().all()
        if rows:
            counts[name] = len(rows)
            paths_by_table[name] = condition
            for row in rows:
                digest.update(json.dumps([name, dict(row)], default=str, sort_keys=True).encode())
                if name == "finance_obligations" and row["is_active"]:
                    k = row["currency"]
                    sums = impact.setdefault(k, {"in": Decimal(0), "out": Decimal(0)})
                    sums[row["direction"]] += row["amount"]
                for key in FILE_COLUMNS:
                    if row.get(key):
                        files.add(row[key])
            queries.append((table, condition))

    if deal.contract_signed_at or deal.factory_contract_signed_at:
        blockers.append("подписанный договор")
    for name, label in BLOCK.items():
        check(label, name, tables[name].c.deal_id == did)
    for name in ("contracts", "office_docs"):
        if any(did in (ids or []) for ids in db.scalars(select(tables[name].c.deal_ids))):
            blockers.append("связанный документ")
    check("дочерние сделки", "deals", Deal.parent_deal_id == did)
    offers = tables["factory_offers"].c
    check("связанный выбор завода", "factory_offers", or_(
        and_(offers.selected_deal_id == did, offers.deal_id != did),
        and_(offers.deal_id == did, offers.selected_deal_id != did)))
    signals = tables["signal_log"]
    signal_keys = exact_link_ids(db, signals, signals.c.url, did)
    signal_cond = or_(signals.c.key == f"deal:{did}", signals.c.key.startswith(f"deal:{did}:", autoescape=True), signals.c.key.in_(signal_keys))
    signal_keys = list(db.scalars(select(signals.c.key).where(signal_cond)))
    asg = tables["assignments"]
    check("поручения", "assignments", or_(asg.c.id.in_(exact_link_ids(db, asg, asg.c.source_url, did)),
          asg.c.source_key.in_(signal_keys), asg.c.source_key == f"deal:{did}", asg.c.source_key.startswith(f"deal:{did}:", autoescape=True)))
    include("signal_log", signal_cond)
    pos = select(tables["positions"].c.id).where(tables["positions"].c.deal_id == did)
    docs = tables["model_documents"].c
    check("документы модели", "model_documents", or_(docs.source_deal_id == did, docs.position_id.in_(pos)))
    check("договор опции", "local_options", and_(tables["local_options"].c.deal_id == did,
                                                tables["local_options"].c.contract_id.is_not(None)))
    ob = FinanceObligation
    versions = tables["deal_versions"].c
    match = or_(ob.deal_id == did, and_(ob.source_type == "calculation",
                ob.source_id.in_(select(versions.id).where(versions.deal_id == did))))
    check("обязательства вне прогноза", "finance_obligations", and_(match, or_(
        ob.source_type != "calculation", ob.nature != "forecast", ob.contract_id.is_not(None),
        ob.deal_id.is_distinct_from(did), ob.legal_due_on.is_not(None))))
    obligations = select(ob.id).where(match)
    for name in ("finance_allocations", "finance_recognition_events"):
        check("финансовые операции", name, tables[name].c.obligation_id.in_(obligations))
    check("чужое финансовое обязательство ссылается на прогноз", "finance_obligations",
          and_(ob.superseded_by_id.in_(obligations), ~match))
    att = tables["attachments"].c
    ids = select(att.id).where(att.deal_id == did)
    for name in ("finance_transactions", "finance_recognition_events", "finance_balance_snapshots"):
        check("финансовый документ ссылается на файл сделки", name, tables[name].c.attachment_id.in_(ids))
    attachment_ids = set(db.scalars(ids))
    # No automatic alteration of mixed or shared JSON records. Explicit links
    # outside the owned graph require resolution in the source module.
    for name, keys in {"integration_log": ("details",), "fin_plan_explanations": ("factors",),
                       "office_docs": ("files", "history"), "mail_messages": ("attachments",),
                       "deal_feed": ("attachment_ids",), "hr_case_links": ()}.items():
        t = tables[name]
        if name == "hr_case_links":
            check("ссылка из кадрового дела", name, t.c.target_id.in_([did, *attachment_ids]))
            continue
        cond = t.c.deal_id.is_distinct_from(did) if "deal_id" in t.c else true()
        for key in keys:
            for value in db.scalars(select(t.c[key]).where(cond)):
                if (name == "deal_feed" and isinstance(value, list) and any(isinstance(v, str) and v in attachment_ids for v in value)) or json_reference(value, did, attachment_ids):
                    blockers.append("общая запись содержит ссылку: " + name)
                    break
    include("finance_obligations", match)
    for child, parent, key in [("kp_dispatch_recipients", "kp_dispatches", "dispatch_id"),
                               ("client_request_items", "client_requests", "request_id")]:
        p = tables[parent].c
        include(child, tables[child].c[key].in_(select(p.id).where(p.deal_id == did)))
    for name in ("technical_factory_forms", "technical_pilot", "technical_revisions", "position_tech_params"):
        include(name, tables[name].c.position_id.in_(pos))
    # Scanner history and quarantine are tied to the exact attachment, upload
    # route or exclusive path. An in-progress scan is never deleted underneath it.
    scan = tables["attachment_scans"]
    folder = deal.storage_folder or ""
    route_ids = exact_link_ids(db, scan, scan.c.route, did)
    path_match = scan.c.storage_path.startswith(folder + "/", autoescape=True) if folder else False
    scan_cond = or_(scan.c.attachment_id.in_(ids), scan.c.id.in_(route_ids), path_match)
    check("сканирование ещё выполняется", "attachment_scans", and_(scan_cond, scan.c.status == "pending"))
    check("скан файла другой сделки", "attachment_scans", and_(scan_cond, scan.c.attachment_id.is_not(None), ~scan.c.attachment_id.in_(ids)))
    for sr in db.execute(select(scan).where(scan_cond)).mappings():
        try:
            qp = quarantine_path(sr["quarantine_key"])
            if qp.exists():
                quarantine.add(sr["quarantine_key"])
        except (ValueError, AttributeError) as exc:
            blockers.append("Не удалось подтвердить карантин: " + str(exc))
    include("attachment_scans", scan_cond)
    for name in OWNED:
        t = tables[name]
        cond = t.c.deal_id == did
        if name == "notifications":
            linked = t.c.id.in_(exact_link_ids(db, t, t.c.link, did))
            check("уведомление другой сделки", name, and_(linked, t.c.deal_id.is_not(None), t.c.deal_id != did))
            cond = or_(cond, and_(linked, t.c.deal_id.is_(None)))
            selected = set(db.scalars(select(t.c.id).where(cond)))
            frontier = selected.copy()
            while frontier:
                children = db.execute(select(t.c.id, t.c.deal_id).where(t.c.parent_id.in_(frontier))).all()
                if any(child_deal not in (None, did) for _, child_deal in children):
                    blockers.append("дочернее уведомление другой сделки")
                frontier = {cid for cid, child_deal in children if child_deal in (None, did)} - selected
                selected |= frontier
            cond = t.c.id.in_(selected)
        include(name, cond)
    # Каталожное исполнение, цены и применимость: сохраняем справочник, который уже используется.
    ex = tables["equipment_executions"]
    derived = select(ex.c.id).where(ex.c.source_deal_id == did)
    for name in ("positions", "factory_price_history", "client_price_history", "part_applicability"):
        table = tables[name]
        outside = table.c.deal_id.is_distinct_from(did) if "deal_id" in table.c else True
        check("исполнение модели используется вне сделки", name, and_(table.c.execution_id.in_(derived), outside))
    include("equipment_executions", ex.c.source_deal_id == did)
    check("другая сделка ссылается на вложение", "position_images",
          and_(tables["position_images"].c.attachment_id.in_(ids), tables["position_images"].c.deal_id != did))
    include("deals", Deal.id == did)
    # Физически удаляем только файлы выделенной папки сделки. Ссылки на
    # старое или общее хранилище удаляются вместе с записью, сами файлы остаются.
    retained = set()
    try:
        files, retained = local_files(deal, files)
    except ValueError as exc:
        blockers.append(str(exc))
    if files:
        for table in tables.values():
            if table.name in ("deal_purge_files", "audit_log", "security_events", "change_events"):
                continue
            keys = [k for k in FILE_COLUMNS if k in table.c]
            if not keys:
                continue
            cond = or_(*(table.c[k].in_(files) for k in keys))
            if table.name in paths_by_table:
                cond = and_(cond, paths_by_table[table.name].is_not(true()))
            check("файл используется другой записью", table.name, cond)
    for path in sorted(files):
        digest.update(path.encode())
    for path in sorted(retained):
        digest.update(("retained:" + path).encode())
    for key in sorted(quarantine):
        digest.update(("quarantine:" + key).encode())
    queue = [("local", p) for p in sorted(files)] + [("quarantine", p) for p in sorted(quarantine)]
    for kind, path in queue:
        digest.update(root_identity(kind).encode())
        if db.get(DealPurgeFile, (kind, path)) is not None:
            blockers.append("файл уже в очереди другого удаления")
    result = dict(number=deal.number, token=digest.hexdigest(), counts=counts, files=len(queue), files_retained=len(retained), blockers=sorted(set(blockers)),
                  financial_impact={c: {k: str(v) for k, v in d.items()} for c, d in impact.items()})
    if not confirmation:
        return result
    if blockers or confirmation.number != deal.number or confirmation.token != result["token"]:
        raise HTTPException(409, "Данные изменились или есть блокирующие связи. Повторите проверку.")
    for table, condition in queries:
        deleted = db.execute(table.delete().where(condition))
        if deleted.rowcount != counts[table.name]:
            raise HTTPException(409, "Состав сделки изменился")
    purge_id = str(uuid4())
    for kind, path in queue:
        db.add(DealPurgeFile(kind=kind, storage_path=path, purge_id=purge_id, root_key=root_identity(kind)))
    audit(db, user.id, did, "deal", did, "purge", {"number": deal.number, "counts": counts},
          {"purge_id": purge_id, "files_queued": len(queue), "files_retained": len(retained)})
    db.commit()
    return {"deleted": True, "purge_id": purge_id, "files_pending": len(queue), "files_retained": len(retained)}


def safe_storage_path(path: str) -> Path:
    settings = get_settings()
    if settings.storage_provider != "local":
        raise ValueError("Для этого хранилища очистка файлов не настроена")
    root = Path(settings.storage_local_root).resolve()
    rel = Path(path)
    if rel.is_absolute() or ".." in rel.parts or not rel.parts:
        raise ValueError("Небезопасный путь файла")
    target = root / rel
    if not target.resolve().is_relative_to(root) or any((root / Path(*rel.parts[:i])).is_symlink() for i in range(1, len(rel.parts)+1)):
        raise ValueError("Небезопасный путь файла")
    return target


def local_files(deal, files):
    if not deal.storage_folder and not files:
        return set(), set()
    folder = Path(deal.storage_folder or "")
    if not deal.storage_folder or not folder.name.startswith(deal.number + "–"):
        raise ValueError("Не удалось подтвердить выделенную папку сделки")
    directory = safe_storage_path(str(folder))
    result = set()
    retained = set()
    for path in files:
        p = Path(path)
        safe_storage_path(path)
        if not p.is_relative_to(folder):
            retained.add(str(p))
            continue
        if p == folder:
            raise ValueError("Путь файла указывает на папку сделки")
        result.add(str(p))
    if directory.exists():
        if not directory.is_dir():
            raise ValueError("Папка сделки недоступна")
        for p in directory.rglob("*"):
            rel = str(folder / p.relative_to(directory))
            safe_storage_path(rel)
            if p.is_file():
                result.add(rel)
    return result, retained


def cleanup_files(db):
    """Идемпотентное удаление после коммита: при сбое запись остаётся в очереди."""
    for row in db.scalars(select(DealPurgeFile).limit(100).with_for_update(skip_locked=True)).all():
        try:
            if row.root_key != root_identity(row.kind):
                raise ValueError("Настройка хранилища изменилась")
            if row.kind == "local":
                path = safe_storage_path(row.storage_path)
                if shared_file(db, row.storage_path):
                    raise ValueError("Файл снова связан с операционной записью")
            elif row.kind == "quarantine":
                path = quarantine_path(row.storage_path)
                scans = Base.metadata.tables["attachment_scans"]
                if db.scalar(select(1).select_from(scans).where(scans.c.quarantine_key == row.storage_path)):
                    raise ValueError("Карантин снова связан со сканированием")
            else:
                raise ValueError("Неизвестный тип хранилища")
            path.unlink(missing_ok=True)
        except (OSError, ValueError):
            row.attempts += 1
            row.last_error = "Очистка не выполнена: проверьте хранилище и связанные записи"
            continue
        db.delete(row)
