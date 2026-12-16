"""Локальная проверка на вымышленных данных, без запросов к модели."""
from io import BytesIO
from time import perf_counter

import pytest
from openpyxl import load_workbook

from app.services import tech_profiles as profiles, technical_case as tc, tech_intake as ti


@pytest.mark.parametrize("profile", sorted(profiles.PROFILES))
def test_profile_transfer(profile):
    data = profiles.preview(profile, [])
    rows = {r["key"]: r for r in data["fields"]}
    assert rows and len(rows) == len(data["fields"])
    assert all(r["name"] and r["zh"] for r in rows.values())
    lines = [("ТЗ", r["name"]+": "+str(i)) for i, r in enumerate(rows.values(), 1)]
    parsed = ti.proposals(tc.classify(lines, rows),rows)
    assert len(parsed) == len(rows)
    correct = sum(r["key"] == key for r, key in zip(parsed, rows))
    wrong = sum(bool(r["key"]) and r["key"] != key for r,key in zip(parsed, rows))
    assert not wrong
    cn = ti.proposals(tc.classify([("ТЗ",r["zh"]+": "+str(i)) for i,r in enumerate(rows.values(),1)],rows),rows)
    assert len(cn)==len(rows) and all(not r["key"] or r["key"]==key for r,key in zip(cn,rows))
    matched=sum(bool(r["key"]) for r in cn)
    workbook = load_workbook(BytesIO(profiles.workbook(data, profile)))
    expected = {}
    for index, line in enumerate(list(workbook.active.rows)[2:], 1):
        expected[line[0].value] = line[7].value = str(1000 + index)
        line[8].value = "Тест"
        line[9].value = "Да / 是"
    content = tc.save(workbook)
    reply = profiles.review(content, data, profile)
    assert {r["key"]:r["value"] for r in reply["rows"] if r["confirmed"]} == expected
    with pytest.raises(ValueError):
        profiles.review(content, data, profile+"-other")
    print("PROFILE",profile,len(rows),correct,matched,reply["confirmed"])


def test_ambiguous_translation():
    rows={k:dict(name=k,zh="额定功率") for k in ("Двигатель","Насос")}
    item=ti.proposals(tc.classify([("ТЗ","额定功率: 150")],rows),rows)[0]
    assert not item["key"] and item["conflict"]


def test_large_revision():
    data=profiles.preview("lhd-bev",[])
    data["fields"]=[dict(data["fields"][0],key=f"custom.{i}",name=f"Размер {i}",
                         requirement="≥ 150",requirement_zh="≥ 150") for i in range(600)]
    start=perf_counter()
    content=profiles.workbook(data,"large")
    result=profiles.review(content,data,"large")
    assert len(result["rows"])==600 and not result["confirmed"]
    print("ROUNDTRIP_600_MS",round(1000*(perf_counter()-start)))
    data["fields"][599]["requirement"]="≥ 160"
    with pytest.raises(ValueError):
        profiles.review(content,data,"large")
