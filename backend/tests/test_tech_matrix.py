from io import BytesIO
from openpyxl import load_workbook
from tests.test_api_flow import CD, H, MGR, _ok, client  # noqa: F401


def fixture(client):
    h = H(MGR)
    customer = _ok(client.get("/api/refs/clients", headers=h))[0]
    deal = _ok(client.post("/api/deals", headers=h, json={"client_id": customer["id"], "site": "Matrix"}), 201)
    root = "/api/deals/" + deal["id"]
    api = root + "/technical"
    a, b = _ok(client.get(api, headers=h))["factories"][:2]
    pid = _ok(
        client.post(
            root + "/positions",
            headers=h,
            json=dict(
                factory_id=a["id"], machine_type="ПДМ", model="Alpha", qty=2, unit_price=11, currency="CNY"
            ),
        ),
        201,
    )["id"]
    url = api + "/" + pid
    _ok(
        client.post(
            url,
            headers=h,
            json=dict(
                action="setup",
                revision=0,
                recipient=a["id"],
                profile="lhd-bev",
                details=dict(brand="Alpha", country="CN", site="A"),
            ),
        )
    )
    _ok(
        client.post(
            url,
            headers=h,
            json=dict(
                action="requirements", revision=1, items=[dict(key="common.width", value="не более 2500 мм")]
            ),
        )
    )
    return api, url, a, b


def test_rivals(client):  # noqa: F811
    api, url, a, b = fixture(client)
    h = H(MGR)
    fid = b["id"]

    def cmd(n, action, user=CD, code=200, **data):
        res = client.post(url, headers=H(user), json=dict(action=action, revision=n, recipient=fid, **data))
        assert res.status_code == code, res.text

    def read(n):
        return _ok(client.get(url + "/comparison?revision=" + str(n), headers=h))

    cmd(2, "invite", MGR, details=dict(brand="Beta", site="B", country="CN"), final="Beta")
    cmd(3, "critical", keys=["common.width"], terms=True)
    cmd(4, "reserve", MGR, 403)
    cmd(4, "reserve")
    wb = load_workbook(BytesIO(client.get(url + "/rfq?revision=5&factory=" + fid, headers=h).content))
    for row in list(wb.active.rows)[2:]:
        if row[0].value == "common.width":
            row[7].value = "2,6 м"
            row[8].value = "Паспорт B"
            row[9].value = "Да / 是"
    out = BytesIO()
    wb.save(out)

    def post(target, token=""):
        return client.post(
            url + "/answer",
            headers=h,
            files={"file": ("b.xlsx", out.getvalue())},
            data=dict(revision=5, factory=target, apply=token),
        )

    assert post("").status_code == 422
    _ok(post(fid, _ok(post(fid))["token"]))
    x, y = read(6)
    assert x["stats"]["confirmed"] == 0 and y["stats"]["critical"] == 1 and y["reserve"]
    cmd(6, "primary", MGR, 403, terms=True)
    cmd(6, "primary", terms=True)
    x, y = read(7)
    assert x["id"] == fid and y["reserve"] and x["stats"]["confirmed"] == 1
    cmd(7, "primary", CD, 422, terms=True)
    _ok(
        client.post(
            url,
            headers=h,
            json=dict(action="requirements", revision=7, items=[dict(key="common.width", value="2400 мм")]),
        )
    )
    assert not any(i["stats"]["confirmed"] for i in read(8))
    assert _ok(client.get(api, headers=h))["positions"][0]["factory"] == a["id"]
