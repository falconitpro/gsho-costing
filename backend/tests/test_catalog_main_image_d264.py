"""D-264: основная картинка машины в каталоге — загрузка при добавлении и в карточке, замена, удаление, показ в дереве и паспорте машины."""
from __future__ import annotations

import os
import tempfile
import uuid

import pytest

if not os.environ.get("DATABASE_URL"):
    pytest.skip("DATABASE_URL не задан", allow_module_level=True)
os.environ.setdefault("APP_ENV", "dev")
os.environ.setdefault("AUTH_PROVIDER", "dev")
os.environ.setdefault("STORAGE_PROVIDER", "local")
os.environ.setdefault("STORAGE_LOCAL_ROOT", tempfile.mkdtemp())

from fastapi.testclient import TestClient  # noqa: E402

from app.main import app  # noqa: E402
from scripts.seed import TEST_LOGIN as GD, run as seed  # noqa: E402

H = lambda e: {"X-Dev-User": e}  # noqa: E731
PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 64
JPG = b"\xff\xd8\xff\xe0" + b"\x00" * 64


def test_main_image():
    seed()
    t = uuid.uuid4().hex[:6]
    with TestClient(app) as c:
        f = c.get("/api/refs/factories", headers=H(GD)).json()[0]
        r = c.post("/api/catalog/equipment", headers=H("manager@example.com"), json={"factory_id": f["id"], "machine_type": "Погрузчик", "model": f"IMG-{t}",
                                                                                   "tech_params": []})
        assert r.status_code == 201, r.text
        mid = r.json()["model_id"]
        url = f"/api/catalog/models/{mid}/main-image"
        assert c.post(url, headers=H("manager@example.com"), files={"file": ("x.pdf", b"%PDF", "application/pdf")}).status_code == 422
        assert c.post(url, headers=H("manager@example.com"), files={"file": ("x.png", b"not an image", "image/png")}).status_code == 422
        assert c.post(url, headers=H("lawyer@example.com"), files={"file": ("x.png", PNG, "image/png")}).status_code == 403
        r = c.post(url, headers=H("manager@example.com"), files={"file": ("машина.png", PNG, "image/png")})
        assert r.status_code == 200, r.text
        assert r.json()["main_image_url"].startswith(url)
        g = c.get(url, headers=H("engineer@example.com"))
        assert g.status_code == 200 and g.content == PNG
        card = c.get(f"/api/catalog/models/{mid}/card", headers=H(GD)).json()
        assert card["main_image_url"].startswith(url) and card["main_image_name"] == "машина.png"
        tree = c.get("/api/catalog/tree?include_pending=true", headers=H(GD)).json()
        found = [m for fct in tree for ty in fct["types"] for m in ty["models"] if m["id"] == mid]
        assert found and found[0]["image_url"].startswith(url)
        assert c.post(url, headers=H(GD), files={"file": ("new.jpg", JPG, "image/jpeg")}).status_code == 200   # замена
        assert c.get(url, headers=H(GD)).content == JPG
        assert c.delete(url, headers=H(GD)).status_code == 200
        assert c.get(url, headers=H(GD)).status_code == 404
