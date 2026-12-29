"""D-306: счётчик «Задачи» в меню — open / overdue / today только по моим и своим задачам.

today — как вкладка «Сегодня» (D-304/D-305): срок сегодня, а также новые задачи без срока, созданные за последние сутки.
Поставленные другим и наблюдаемые в счётчик не попадают (за них отвечает исполнитель).
"""
from __future__ import annotations

import os
import tempfile
from datetime import datetime, timedelta, timezone

import pytest

if not os.environ.get("DATABASE_URL"):
    pytest.skip("DATABASE_URL не задан — тест API на живой БД пропущен", allow_module_level=True)

os.environ.setdefault("APP_ENV", "dev")
os.environ.setdefault("AUTH_PROVIDER", "dev")
os.environ.setdefault("STORAGE_PROVIDER", "local")
os.environ.setdefault("STORAGE_LOCAL_ROOT", tempfile.mkdtemp())

from fastapi.testclient import TestClient  # noqa: E402

from app.core.clock import today as msk_today  # noqa: E402
from app.db import SessionLocal  # noqa: E402
from app.models import WorkTask  # noqa: E402
from app.services.work_tasks import adjust_due  # noqa: E402
from app.main import app  # noqa: E402
from scripts.seed import run as seed  # noqa: E402

H = lambda email: {"X-Dev-User": email}   # noqa: E731
MGR, OTHER = "manager@example.com", "evgeniy@dobrov.pro"


def _past_workday() -> str:
    """Рабочий день раньше сегодняшнего (adjust_due переносит выходные назад, так что результат всегда в прошлом)."""
    return adjust_due(msk_today() - timedelta(days=3)).isoformat()


def test_menu_counter_mine_only():
    seed()
    with TestClient(app) as c:
        other_id = c.get("/api/auth/me", headers=H(OTHER)).json()["id"]
        mgr_id = c.get("/api/auth/me", headers=H(MGR)).json()["id"]
        base = c.get("/api/work-tasks/count", headers=H(MGR)).json()
        assert {"open", "overdue", "today"} <= set(base)

        today = msk_today()
        made = []

        def mk(email, **kw):
            r = c.post("/api/work-tasks", headers=H(email), json={"title": f"D306 {len(made)}", **kw})
            assert r.status_code == 200, r.text
            made.append(r.json()["id"])
            return r.json()

        if adjust_due(today) == today:     # сегодня рабочий день — срок не переносится
            mk(MGR, due_on=today.isoformat(), due_time="23:59")            # своя, срок сегодня → today (время — чтобы не просрочилась к вечеру)
        mk(MGR)                                                            # своя новая без срока → today (свежая)
        mk(MGR, due_on=_past_workday())                                    # своя просроченная → overdue
        mk(OTHER, assignee_ids=[mgr_id], due_on=_past_workday())           # мне поставили, просрочена → overdue
        mk(MGR, assignee_ids=[other_id], due_on=_past_workday())           # я поставил другому, просрочена → не считается
        mk(OTHER, watcher_ids=[mgr_id], due_on=_past_workday())            # наблюдаю, просрочена → не считается
        stale = mk(MGR)                                                    # без срока, но старше суток → не today

        with SessionLocal() as db:
            t = db.get(WorkTask, stale["id"])
            t.created_at = datetime.now(timezone.utc) - timedelta(hours=30)
            db.commit()

        now = c.get("/api/work-tasks/count", headers=H(MGR)).json()
        today_added = 2 if adjust_due(today) == today else 1
        assert now["overdue"] - base["overdue"] == 2, now          # своя + мне поставили; поставленная другому и наблюдаемая — нет
        assert now["today"] - base["today"] == today_added, now     # срок сегодня + свежая без срока; старая без срока — нет
        assert now["open"] - base["open"] == today_added + 2 + 1, now

        # вкладка «Просроченные» видит и чужие — счётчик меню нет (D-306: группы «Мои» / «Поставил я / наблюдаю»)
        items = {t["id"]: t for t in c.get("/api/work-tasks", headers=H(MGR)).json()["items"] if t["id"] in made}
        late = [t for t in items.values() if t["overdue"]]
        assert len(late) == 4
        assert sorted(t["kind"] for t in late) == ["delegated", "own", "to_me", "watch"]

        # свежая без срока перестаёт быть «на сегодня», когда ей назначают срок в будущем
        # 30 дней, а не 10: перед каникулами близкий срок переносится назад — 30 декабря он вернулся бы на сегодня
        fresh = next(t for t in items.values() if t["due_on"] is None and t["id"] != stale["id"] and t["kind"] == "own")
        r = c.patch(f"/api/work-tasks/{fresh['id']}", headers=H(MGR), json={"due_on": (today + timedelta(days=30)).isoformat()})
        assert r.status_code == 200, r.text
        after = c.get("/api/work-tasks/count", headers=H(MGR)).json()
        assert after["today"] == now["today"] - 1 and after["open"] == now["open"]

        # выполненная пропадает из счётчика
        own_late = next(t for t in late if t["kind"] == "own")
        assert c.patch(f"/api/work-tasks/{own_late['id']}", headers=H(MGR), json={"status": "done"}).status_code == 200
        done = c.get("/api/work-tasks/count", headers=H(MGR)).json()
        assert done["overdue"] == after["overdue"] - 1 and done["open"] == after["open"] - 1

        for tid in made:
            c.delete(f"/api/work-tasks/{tid}", headers=H(OTHER if tid in {x["id"] for x in late if x["kind"] in ("to_me", "watch")} else MGR))
