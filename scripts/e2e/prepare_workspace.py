"""Подготовить одноразовый стенд. Запуск из backend по инструкции в docs."""
import os
import sys
from pathlib import Path

from sqlalchemy.engine import make_url

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "backend"))
if (os.getenv("BH_DISPOSABLE_DB") != "1" or os.getenv("APP_ENV") != "dev"
        or os.getenv("AUTH_PROVIDER") != "dev" or os.getenv("MAIL_PROVIDER") != "console"
        or os.getenv("STORAGE_PROVIDER") != "local"
        or make_url(os.environ["DATABASE_URL"]).host not in {"127.0.0.1", "localhost", "::1"}):
    raise SystemExit("Используйте одноразовую локальную БД, dev, консольную почту и локальные файлы.")

from fastapi.testclient import TestClient  # noqa: E402
from app.db import SessionLocal  # noqa: E402
from app.main import app  # noqa: E402
from app.models import User  # noqa: E402
from app.services.service_refs import load_drafts  # noqa: E402
from scripts.seed import run  # noqa: E402
from tests.test_service_core import _assign, _order  # noqa: E402

run()
with SessionLocal() as db:
    for name, role in [("purchasing.ui", "purchasing"), ("intl.ui", "intl_cn")]:
        email = name + "@example.com"
        if not db.query(User).filter_by(email=email).first():
            db.add(User(external_id=email, email=email, display_name=role, roles=[role]))
    load_drafts(db)
    db.commit()

with TestClient(app) as c:
    wo = _assign(c, _order(c)[1])
    assert wo["checklist"]
    print(wo["id"])
