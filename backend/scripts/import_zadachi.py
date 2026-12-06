"""D-298: перенос задачника «Задачи и поручения» (tasks.dobrov.pro) в раздел CRM «Задачи».

Вход — выгрузка без паролей и ключей (JSON, команда в docstring ниже) и распакованный архив вложений.
  • Сотрудники сопоставляются с пользователями CRM: почта (и доп. адреса) → «Фамилия Имя» в начале имени пользователя.
    Руководитель задачника (meEmail, «Добров Евгений») — пользователь с ролью ЗГД; можно указать --boss-email.
    Если кого-то не нашли — перенос не выполняется (решение владельца 06.12: сотрудникам заводим учётные записи).
  • Правила видимости переносятся как были: личная задача сотрудника — только он; задача коллегам — автор и исполнители;
    задача руководителю — руководитель среди исполнителей; «коллегам и руководителю» — руководитель наблюдателем.
  • Повторный запуск не дублирует (legacy_id); --update обновляет статус, срок и поля уже перенесённых задач
    (для последней выгрузки перед отключением задачника).
  • Встречи календаря и журнал писем не переносятся на этом этапе — только считаются в отчёте (календарь — этап 4).
  • В вывод — только количества и имена сотрудников без сопоставления; содержимое задач не печатается.

Выгрузка на сервере задачника (по одной строке):
  cd /opt/zadachi
  docker compose exec -T db psql -U zadachi -d zadachi -tAc "$(cat export.sql)" > /root/zadachi-export.json
Перенос на сервере CRM:
  docker compose ... cp zadachi-export.json backend:/tmp/z/ ; docker compose ... cp files backend:/tmp/z/files
  docker compose ... exec -T backend python -m scripts.import_zadachi /tmp/z/zadachi-export.json /tmp/z/files          # пробный
  docker compose ... exec -T backend python -m scripts.import_zadachi /tmp/z/zadachi-export.json /tmp/z/files --yes    # перенос
"""
from __future__ import annotations

import json
import os
import re
import sys
from collections import Counter
from datetime import date, datetime, timezone
from typing import Optional

EXPORT_SQL = (
    "select json_build_object("
    "'tasks',(select coalesce(json_agg(t order by t.id),'[]'::json) from tasks t),"
    "'comments',(select coalesce(json_agg(c order by c.id),'[]'::json) from comments c),"
    "'attachments',(select coalesce(json_agg(a order by a.id),'[]'::json) from attachments a),"
    "'meetings',(select count(*) from meetings),"
    "'inbound_emails',(select count(*) from inbound_emails),"
    "'people',(select value::json->'people' from app_state where key='digest_settings'),"
    "'me_email',(select value::json->>'meEmail' from app_state where key='digest_settings'),"
    "'users',(select json_object_agg(k, json_build_object('email', v->>'email')) from app_state, json_each(value::json) as x(k,v) where key='users'))"
)
BOSS_NAME = "Добров Евгений"


def _norm(s: str) -> str:
    return re.sub(r"\s+", " ", (s or "").replace("ё", "е").replace("Ё", "Е")).strip().lower()


def _people(s: str) -> list[str]:
    return [p.strip() for p in (s or "").split(",") if p.strip()]


def _dt(v) -> Optional[datetime]:
    if not v:
        return None
    try:
        d = datetime.fromisoformat(str(v).replace("Z", "+00:00"))
        return d if d.tzinfo else d.replace(tzinfo=timezone.utc)
    except ValueError:
        return None


def _date(v) -> Optional[date]:
    try:
        return date.fromisoformat(str(v)[:10]) if v else None
    except ValueError:
        return None


def resolve_people(db, data: dict, boss_email: str = "") -> tuple[dict[str, str], str, list[str]]:
    """Имя в задачнике → id пользователя CRM. Возвращает (карта, id руководителя, несопоставленные)."""
    from sqlalchemy import select

    from app.core.roles import Role
    from app.models import User
    users = db.scalars(select(User).where(User.is_active.is_(True))).all()
    by_email = {(u.email or "").lower(): u for u in users if u.email}
    emails: dict[str, set[str]] = {}
    for name, v in (data.get("users") or {}).items():
        if v and v.get("email"):
            emails.setdefault(name, set()).add(v["email"].lower())
    for name, v in (data.get("people") or {}).items():
        for e in [v.get("email"), *(v.get("aliases") or [])] if v else []:
            if e:
                emails.setdefault(name, set()).add(str(e).lower())
    names = set(emails)
    for t in data.get("tasks") or []:
        names |= set(_people(t.get("assignee", ""))) | ({t["created_by"]} if t.get("created_by") else set())
    for c in data.get("comments") or []:
        if c.get("author") not in ("me", "ai", "", None):
            names.add(c["author"])
    for a in data.get("attachments") or []:
        if a.get("added_by"):
            names.add(a["added_by"])
    names.discard(BOSS_NAME)

    def find(name: str, mails: set[str]) -> Optional[str]:
        for e in mails:
            if e in by_email:
                return by_email[e].id
        hits = [u for u in users if _norm(u.display_name).startswith(_norm(name))]
        return hits[0].id if len(hits) == 1 else None
    boss = None
    for e in [boss_email, data.get("me_email") or ""]:
        if e and e.lower() in by_email:
            boss = by_email[e.lower()]
            break
    if boss is None:
        hits = [u for u in users if _norm(u.display_name).startswith(_norm(BOSS_NAME))]
        gds = [u for u in users if Role.GD.value in (u.roles or [])]
        boss = hits[0] if len(hits) == 1 else (gds[0] if len(gds) == 1 else None)
    m: dict[str, str] = {}
    missing = []
    for n in sorted(names):
        uid = find(n, emails.get(n, set()))
        if uid:
            m[n] = uid
        else:
            missing.append(n)
    if boss is None:
        missing.insert(0, f"{BOSS_NAME} (руководитель)")
    else:
        m[BOSS_NAME] = boss.id
    return m, boss.id if boss else "", missing


def shape(t: dict, m: dict[str, str], boss: str) -> dict:
    """Задача задачника → автор, исполнители, наблюдатели CRM (правила видимости — как были)."""
    people = [m[p] for p in _people(t.get("assignee", "")) if p in m]
    by = m.get(t.get("created_by") or "") if t.get("created_by") else boss
    if t["kind"] == "own":
        if t.get("created_by") and not t.get("assignee"):      # задача руководителю от сотрудника
            return {"author_id": by, "assignee_ids": [boss], "watcher_ids": []}
        if t.get("assignee"):                                   # личная задача сотрудника
            return {"author_id": people[0] if people else by, "assignee_ids": [], "watcher_ids": []}
        return {"author_id": boss, "assignee_ids": [], "watcher_ids": []}      # своя задача руководителя
    watchers = [boss] if t.get("created_by") and t.get("with_admin") else []
    return {"author_id": by, "assignee_ids": [p for p in people if p != by], "watcher_ids": watchers}


def run(json_path: str, files_dir: str, yes: bool = False, update: bool = False, boss_email: str = "") -> int:
    from sqlalchemy import func, select

    from app import adapters
    from app.db import SessionLocal
    from app.models import Deal, WorkTask, WorkTaskComment, WorkTaskFile
    from app.services.deal_service import audit
    from app.services.work_tasks import STATUSES
    data = json.load(open(json_path, encoding="utf-8"))
    src = Counter(tasks=len(data.get("tasks") or []), comments=len(data.get("comments") or []),
                  files=sum(1 for a in data.get("attachments") or [] if a.get("kind", "file") == "file"),
                  links=sum(1 for a in data.get("attachments") or [] if a.get("kind") == "link"),
                  crm_links=len(data.get("crm_links") or []))
    with SessionLocal() as db:
        m, boss, missing = resolve_people(db, data, boss_email)
        print("== перенос задачника «Задачи и поручения» в раздел «Задачи» (без содержимого задач)")
        print(f"в выгрузке: задач {src['tasks']}, комментариев {src['comments']}, файлов {src['files']}, ссылок {src['links']}, "
              f"привязок к сделкам {src['crm_links']}; встреч {data.get('meetings', 0)} и писем {data.get('inbound_emails', 0)} — не переносятся на этом этапе")
        print(f"сотрудников сопоставлено: {len(m)}")
        if missing:
            print("нет учётной записи в CRM (завести и повторить): " + ", ".join(missing))
        missing_files = [a for a in data.get("attachments") or [] if a.get("kind", "file") == "file"
                         and not os.path.isfile(os.path.join(files_dir, a["pathname"].lstrip("/")))]
        if missing_files:
            print(f"файлов нет в архиве: {len(missing_files)}")
        if not yes:
            print("Пробный прогон: ничего не изменено. Чтобы перенести, добавьте --yes")
            return 0 if not missing else 1
        if missing:
            print("Остановлено: не у всех сотрудников есть учётная запись. Ничего не изменено.")
            return 1
        have = {t.legacy_id: t for t in db.scalars(select(WorkTask).where(WorkTask.legacy_id.is_not(None))).all()}
        used = set(db.scalars(select(WorkTask.seq)).all())
        top = max(used | {0})
        res = Counter()
        links = {int(r["task_id"]): r for r in data.get("crm_links") or []}
        by_legacy: dict[int, WorkTask] = {}
        for t in data.get("tasks") or []:
            sh = shape(t, m, boss)
            fields = dict(title=(t.get("title") or "(без названия)")[:500], details=t.get("details") or "", project=(t.get("project") or "")[:255],
                          priority=t.get("priority") if t.get("priority") in ("low", "medium", "high", "critical") else "medium",
                          status=t.get("status") if t.get("status") in STATUSES else "new", due_on=_date(t.get("due_date")),
                          first_due_on=_date(t.get("original_due_date")) or _date(t.get("due_date")), postpone_count=int(t.get("postpone_count") or 0),
                          completed_at=_dt(t.get("completed_at")), estimate_minutes=t.get("estimate_minutes"), **sh)
            lk = links.get(int(t["id"]))
            if lk:
                d = db.get(Deal, lk.get("deal_id")) if lk.get("deal_id") else None
                if d is None and lk.get("deal_number"):
                    d = db.scalars(select(Deal).where(Deal.number == lk["deal_number"])).first()
                fields["deal_id"] = d.id if d else None
                res["привязок к сделкам"] += 1 if d else 0
            ex = have.get(int(t["id"]))
            if ex is not None:
                if update:
                    for k, v in fields.items():
                        setattr(ex, k, v)
                    res["задач обновлено"] += 1
                by_legacy[int(t["id"])] = ex
                continue
            seq = int(t["id"]) if int(t["id"]) not in used else top + 1
            used.add(seq)
            top = max(top, seq)
            w = WorkTask(seq=seq, legacy_id=int(t["id"]), **fields)
            w.created_at = _dt(t.get("created_at")) or datetime.now(timezone.utc)
            db.add(w)
            by_legacy[int(t["id"])] = w
            res["задач перенесено"] += 1
        db.flush()
        have_c = set(db.scalars(select(WorkTaskComment.legacy_id).where(WorkTaskComment.legacy_id.is_not(None))).all())
        for c in data.get("comments") or []:
            if int(c["id"]) in have_c or int(c["task_id"]) not in by_legacy:
                continue
            a = c.get("author") or ""
            uid = m[BOSS_NAME] if a == "me" else m.get(a)
            db.add(WorkTaskComment(task_id=by_legacy[int(c["task_id"])].id, author_id=uid, author_label="ИИ" if a == "ai" else ("" if uid else a),
                                   body=c.get("body") or "", at=_dt(c.get("created_at")) or datetime.now(timezone.utc), legacy_id=int(c["id"])))
            res["комментариев перенесено"] += 1
        have_f = set(db.scalars(select(WorkTaskFile.legacy_id).where(WorkTaskFile.legacy_id.is_not(None))).all())
        st = adapters.storage()
        for a in data.get("attachments") or []:
            if int(a["id"]) in have_f or int(a["task_id"]) not in by_legacy:
                continue
            w = by_legacy[int(a["task_id"])]
            if a.get("kind") == "link":
                db.add(WorkTaskComment(task_id=w.id, author_id=m.get(a.get("added_by") or "") or m[BOSS_NAME], body=f"Ссылка: {a.get('name') or ''} {a.get('url')}".strip(),
                                       at=_dt(a.get("created_at")) or datetime.now(timezone.utc), legacy_id=-int(a["id"])))
                res["ссылок перенесено (комментарием)"] += 1
                continue
            path = os.path.join(files_dir, a["pathname"].lstrip("/"))
            if not os.path.isfile(path):
                res["файлов не найдено"] += 1
                continue
            name = (a.get("name") or os.path.basename(path))[:255]
            stored = st.upload(path, f"Задачи/{w.seq}", "06_mail", f"{int(a['id'])}-{name}")
            db.add(WorkTaskFile(task_id=w.id, file_name=name, storage_path=stored.path, sha256=stored.sha256, size=stored.size,
                                content_type=(a.get("content_type") or "")[:200], scan_status="legacy_unscanned",
                                uploaded_by=m.get(a.get("added_by") or "") or None, at=_dt(a.get("created_at")) or datetime.now(timezone.utc),
                                legacy_id=int(a["id"])))
            res["файлов перенесено"] += 1
        audit(db, None, None, "work_task", "import", "import_zadachi", None, dict(res), comment="import_zadachi")
        db.commit()
        for k in sorted(res):
            print(f"{k}: {res[k]}")
        tot = db.scalar(select(func.count(WorkTask.id)).where(WorkTask.legacy_id.is_not(None)))
        print(f"сверка: в выгрузке задач {src['tasks']}, в CRM перенесённых {tot}" + (" — совпадает" if tot == src["tasks"] else " — НЕ совпадает"))
        return 0 if tot == src["tasks"] else 2


if __name__ == "__main__":
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    if "--sql" in sys.argv:
        print(EXPORT_SQL)
        sys.exit(0)
    if len(args) < 2:
        print(__doc__)
        sys.exit(2)
    be = next((a.split("=", 1)[1] for a in sys.argv if a.startswith("--boss-email=")), "")
    sys.exit(run(args[0], args[1], yes="--yes" in sys.argv, update="--update" in sys.argv, boss_email=be))
