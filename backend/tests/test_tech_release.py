import pytest
from io import BytesIO
from zipfile import ZipFile
from docx import Document
from openpyxl import load_workbook
from app import adapters
from app.db import SessionLocal
from app.models import Deal, DealVersion, Position
from app.core.workflow import DealStatus
from app.services import technical_case as tc, tech_release as release
from tests.test_api_flow import H, CD, GD, MGR, _ok, client  # noqa: F401
from tests.test_tech_matrix import fixture


@pytest.mark.parametrize("limited", [True, False])
def test_issue(client, tmp_path, limited):  # noqa: F811
    api, url, a, _ = fixture(client)
    pid = url.split("/")[-1]
    key = api.split("/")[-2]
    h = H(CD)
    endpoint = api + "/release/"

    def status():
        return _ok(client.get(endpoint + "status", headers=h))

    def issue(token, mode="full", who=CD):
        return client.post(endpoint + "create", headers=H(who), json=dict(token=token, mode=mode))

    first = status()
    assert first["blockers"] and issue(first["token"]).status_code == 409
    assert issue(first["token"], who=MGR).status_code == 403
    wb = load_workbook(BytesIO(client.get(url + "/rfq?revision=2", headers=h).content))
    for row in list(wb.active.rows)[2:]:
        row[7].value = {
            "id.maker": a["name"],
            "id.brand": "Alpha",
            "id.country": "CN",
            "id.site": "A",
            "common.model": "Alpha",
            "common.width": "2600 мм",
        }.get(row[0].value, "Да")
        row[8].value = "PRIVATE_TEST_EVIDENCE"
        row[9].value = "Да / 是"
    out = BytesIO()
    wb.save(out)

    def apply(token=""):
        return _ok(
            client.post(
                url + "/answer",
                headers=h,
                files={"file": ("test.xlsx", out.getvalue())},
                data={"revision": 2, "apply": token},
            )
        )

    apply(apply()["token"])
    data = _ok(client.get(api, headers=h))["positions"][0]["data"]["rows"]
    for n, (kind, keys) in enumerate(
        [
            ("accept", [r["key"] for r in data if r["state"] in ("match", "fact", "review")]),
            ("offer" if limited else "agreed", ["common.width"]),
        ],
        3,
    ):
        _ok(
            client.post(
                url, headers=h, json=dict(revision=n, action="decision", kind=kind, keys=keys, terms=True)
            )
        )
    assert issue(first["token"]).status_code == 409
    if _ok(client.get(api, headers=h))["positions"][0]["data"]["candidate"]:
        assert any("ЗГД" in x for x in status()["blockers"])
        _ok(client.post(url, headers=H(GD), json=dict(action="site", kind="approve", revision=5)))
    draft = client.get(endpoint + "draft?token=" + status()["token"], headers=h)
    assert draft.status_code == 200, draft.text[:300]
    with ZipFile(BytesIO(draft.content)) as archive:
        assert len(archive.namelist()) == 14
        for path in archive.namelist():
            if path.endswith("xlsx"):
                sheet = load_workbook(BytesIO(archive.read(path))).active
                assert "ЧЕРНОВИК" in sheet["A2"].value
                text = str(list(sheet.values))
                assert "PRIVATE_TEST_EVIDENCE" not in text
                assert ("2600 мм" in text) == (not limited or path.startswith("Клиенту/"))
    doc = tmp_path / "stand.docx"
    Document().save(doc)
    stored = adapters.storage().upload(str(doc), key, "05_kp", "stand.docx")
    with SessionLocal() as db:
        deal = db.get(Deal, key)
        p = db.get(Position, pid)
        rev = tc.latest(db, pid)
        ready = release.kp_rows(p, rev)
        assert ready
        stamp = tc.digest([pid, rev.revision, p.qty, p.factory_id, ready])
        ver = DealVersion(
            deal_id=key,
            version_no=1,
            reason="approval",
            calc_input={},
            calc_result={},
            kp_path=stored.path,
            client_offer={"sha256": stored.sha256, "variants": {"v": {"technical": {pid: stamp}}}},
        )
        db.add(ver)
        db.flush()
        deal.status = DealStatus.APPROVED
        deal.approved_version_id = ver.id
        db.commit()
    state = status()
    position = state["items"][0]
    assert position["pendingKeys"] == []
    assert position["limitedKeys"] == (["common.width"] if limited else [])
    assert not position["needsCalculation"]
    assert not state["blockers"] and bool(state["contract"]) == limited
    assert state["variants"] == ["v"] and state["items"][0]["linked"] == ["v"]
    check = client.get(endpoint + "trace?token=" + state["token"], headers=h)
    assert check.status_code == 200
    trace = load_workbook(BytesIO(check.content)).active
    assert "Общий вариант: v" in trace["A2"].value
    width = next(row for row in list(trace.values)[4:] if row[4]=="2600 мм")
    assert width[6] == width[7] and bool(width[8]) != limited
    if limited:
        assert issue(state["token"]).status_code == 409
    else:
        package = _ok(issue(state["token"]))
        with ZipFile(BytesIO(client.get(endpoint + "archive/" + package["id"], headers=h).content)) as z:
            assert len(z.namelist()) == 14
            form=load_workbook(BytesIO(z.read(next(k for k in z.namelist() if k.endswith("factory.xlsx")))))
            sheet=form.active
            for i in range(4,sheet.max_row+1):
                sheet.cell(i,5).value="是"
            def verify():
                return client.post(endpoint+"order/"+package["id"]+"/"+pid,headers=H(MGR),
                                   files={"file":("order.xlsx",tc.save(form))})
            assert not _ok(verify())["issues"]
            sheet["E4"]=None
            assert len(_ok(verify())["issues"])==1
            sheet["D5"]="Исправлено"
            assert len(_ok(verify())["issues"])==2
            sheet["A2"]="Иная редакция"
            assert verify().status_code==422
    saved = _ok(issue(state["token"], "offer"))
    assert not _ok(client.get(endpoint+"compare/"+saved["id"],headers=H(MGR)))["changes"]
    assert _ok(issue(state["token"], "offer")) == saved
    assert len(status()["history"]) == (1 if limited else 2)
    path = endpoint + "archive/" + saved["id"]
    content = client.get(path, headers=H(MGR)).content
    with ZipFile(BytesIO(content)) as z:
        assert len(z.namelist()) == 6
        doc = Document(BytesIO(z.read("Клиенту/spec.docx")))
        assert "ЧЕРНОВИК" not in doc.sections[0].footer.paragraphs[0].text
    assert client.get(path, headers=h).content == content
