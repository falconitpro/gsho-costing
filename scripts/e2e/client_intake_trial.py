"""Испытание приёма запроса клиента (CCXLI–CCXLIV) на синтетических обезличенных документах разной формы.
Запуск из backend: DATABASE_URL=… python ../scripts/e2e/client_intake_trial.py [каталог для файлов]
Режимы: без ИИ (разбор по правилам) и с подставным ответом модели (проверяется всё, что система делает после модели).
Ничего не отправляет, внешние сервисы не вызывает. Черновики после замера удаляются."""
import io
import json
import os
import subprocess
import sys
import tempfile

sys.path.insert(0, os.getcwd())
from fastapi.testclient import TestClient  # noqa: E402

from app.adapters.llm import LLMNotConfigured  # noqa: E402
from app.main import app  # noqa: E402
from app.services import ai_gateway  # noqa: E402

H = {"X-Dev-User": "manager@example.com"}
OUT = sys.argv[1] if len(sys.argv) > 1 else tempfile.mkdtemp(prefix="trial-")
os.makedirs(OUT, exist_ok=True)

LHD = [("Грузоподъёмность", "т", "не менее 14 т"), ("Вместимость ковша", "м3", "не менее 6 м3"), ("Ширина машины", "мм", "не более 2600 мм"),
       ("Ёмкость батареи", "кВт·ч", "не менее 350 кВт·ч"), ("Время зарядки", "ч", "не более 2 ч"), ("Преодолеваемый уклон", "град", "14 град"),
       ("Клиренс", "мм", "не менее 300 мм")]
TRUCK = [("Грузоподъёмность", "т", "не менее 45 т"), ("Объём кузова", "м3", "не менее 22 м3"), ("Ширина машины", "мм", "не более 3200 мм"),
         ("Ёмкость батареи", "кВт·ч", "не менее 500 кВт·ч"), ("Максимальная скорость", "км/ч", "не менее 25 км/ч")]
SITE = [("Температура эксплуатации", "°C", "от -20 до +40 °C"), ("Высота выработки", "мм", "не более 4500 мм"), ("Влажность воздуха", "%", "до 95 %")]


def letter() -> str:
    rows = "\n".join(f"{n}: {v}" for n, _, v in LHD)
    return ("Добрый день!\nПросим направить коммерческое предложение.\nПогрузочно-доставочная машина на аккумуляторной батарее — 2 шт.\n"
            f"{rows}\nВ приложении к заявке указано иначе.\nГрузоподъёмность: 15 т\nСрок поставки: не более 180 дней\nГарантия: 24 месяца")


def prose() -> str:
    return ("Коллеги, добрый день. Нам на рудник нужна погрузочно-доставочная машина на аккумуляторах, две единицы. Машина должна возить "
            "не меньше четырнадцати тонн, проходить в выработку шириной 3 метра и работать смену без подзарядки. Ковш кубов на шесть. "
            "Зарядка желательно не дольше двух часов. Прошу дать предложение до конца месяца.")


def model_only() -> str:
    return "Здравствуйте. Просим выставить КП на аккумуляторную ПДМ УЧ-14E — 1 шт. Характеристики по вашему каталогу."


def docx_spec(path: str, machines: list, site: list | None = None, tail: list | None = None) -> None:
    from docx import Document
    d = Document()
    d.add_heading("Техническое задание на поставку подземной техники", 1)
    if site:
        d.add_paragraph("Общие условия эксплуатации на объекте")
        t = d.add_table(rows=0, cols=3)
        for row in site:
            for c, x in zip(t.add_row().cells, row):
                c.text = x
        d.add_paragraph("")
    for n, (title, qty, rows) in enumerate(machines, 1):
        d.add_paragraph(f"{n}. {title} — {qty} шт.")
        t = d.add_table(rows=1, cols=3)
        for c, x in zip(t.rows[0].cells, ("Параметр", "Ед. изм.", "Требование")):
            c.text = x
        for row in rows:
            for c, x in zip(t.add_row().cells, row):
                c.text = x
        d.add_paragraph("")
    for line in tail or []:
        d.add_paragraph(line)
    d.save(path)


def xlsx_table(path: str) -> None:
    from openpyxl import Workbook
    wb = Workbook()
    ws = wb.active
    ws.title = "Состав"
    ws.append(["№", "Наименование", "Количество"])
    ws.append([1, "Погрузочно-доставочная машина на АКБ 14 т", "2 шт."])
    ws.append([2, "Шахтный самосвал на АКБ 45 т", "3 шт."])
    for title, rows in (("ПДМ", LHD), ("Самосвал", TRUCK)):
        s = wb.create_sheet(title)
        s.append(["Погрузочно-доставочная машина на АКБ 14 т — 2 шт." if title == "ПДМ" else "Шахтный самосвал на АКБ 45 т — 3 шт."])
        s.append(["Параметр", "Ед. изм.", "Требование"])
        for row in rows:
            s.append(list(row))
    wb.save(path)


def xlsx_form(path: str) -> None:
    from openpyxl import Workbook
    wb = Workbook()
    ws = wb.active
    ws.title = "Опросный лист"
    ws.append(["Опросный лист на погрузочно-доставочную машину"])
    ws.append(["Дизельная ПДМ — 1 шт."])
    ws.append(["Вопрос", "Ответ заказчика"])
    for q, a in (("Грузоподъёмность, т", "10"), ("Вместимость ковша, м3", "4"), ("Ширина машины, мм", "не более 2300"), ("Мощность двигателя, кВт", "не менее 200"),
                 ("Кабина закрытая с кондиционером", "да"), ("Система пожаротушения", "наличие"), ("Централизованная смазка", "нет"),
                 ("Дистанционное управление", "")):
        ws.append([q, a])
    wb.save(path)


TENDER = [("Дизельная ПДМ 10 т", 1, [("Грузоподъёмность", "т", "не менее 10 т"), ("Вместимость ковша", "м3", "не менее 4 м3"), ("Мощность двигателя", "кВт", "не менее 200 кВт")]),
          ("Шахтный самосвал на АКБ 45 т", 3, TRUCK),
          ("Ножничный подъёмник", 1, [("Грузоподъёмность платформы", "кг", "не менее 2000 кг"), ("Высота подъёма", "м", "не менее 6 м")])]
TAIL = ["Срок поставки: не более 240 дней с даты договора", "Гарантия: не менее 12 месяцев", "Условия оплаты: 30 % предоплата, 70 % по факту поставки"]


def ideal(machines: list, site: list | None, types: dict) -> dict:
    """Подставной ответ модели: так выглядел бы безошибочный разбор. Проверяется работа системы после модели."""
    def req(n, u, v):
        return {"name": n, "unit": u, "requirement": v, "quote": f"{n}", "required": True}
    return {"items": [{"client_text": t, "machine_type": types.get(t, ""), "model": "", "qty": q, "qty_quote": t, "quote": t, "profile": "",
                       "requirements": [req(*r) for r in rows]} for t, q, rows in machines],
            "common": [req(*r) for r in site or []], "total_qty": None, "total_quote": "", "conflicts": [], "summary": ""}


class Fake:
    model = "подставной ответ"
    answer: dict = {}

    def complete_json(self, system, user, **kw):
        return Fake.answer


def off(db, uid, task):
    raise LLMNotConfigured("нет ключа")


def measure(c: TestClient, name: str, expect: dict, text: str = "", file: str = "", answer: dict | None = None) -> dict:
    ai_gateway.llm_for = (lambda db, uid, task: Fake()) if answer is not None else off
    Fake.answer = answer or {}
    cl = c.get("/api/refs/clients", headers=H).json()[0]
    mt = next(t for t in c.get("/api/refs/machine-types", headers=H).json() if t["section_id"] and t["status"] == "approved" and not t["archived"])
    deal = c.post("/api/deals", headers=H, json={"client_id": cl["id"], "site": "Учебный рудник", "machine_type_id": mt["id"]}).json()
    base = f"/api/deals/{deal['id']}/client-requests"
    files = [("files", (os.path.basename(file), open(file, "rb").read()))] if file else None
    r = c.post(f"{base}/parse", headers=H, data={"text": text}, files=files)
    row = {"name": name, "mode": "подставной ответ модели" if answer is not None else "без ИИ", "expect": expect}
    if r.status_code != 201:
        return {**row, "error": f"{r.status_code}: {r.text[:160]}"}
    v = r.json()
    items = v["items"]
    reqs = [x for i in items for x in i["requirements"]]
    q = c.get(f"{base}/{v['id']}/questions", headers=H)
    row.update(kind=v.get("kind_title") or v["analysis"]["kind"], unread=len(v["unread"]), machines=len(items),
               qty=sum(i["qty"] or 0 for i in items), profiles=sum(1 for i in items if i["profile"]), reqs=len(reqs),
               linked=sum(1 for x in reqs if x.get("field")), hints=sum(1 for x in reqs if x.get("hint")), conflicts=len(v["conflicts"]),
               common=len((v["analysis"].get("common") or {}).get("rows") or []), check=v["review"]["check"], auto=v["review"]["auto"],
               questions=len((q.json() or {}).get("items") or []) if q.status_code == 200 else None,
               per=[(i["client_text"][:60], i["qty"], i["profile"], len(i["requirements"]), sum(1 for x in i["requirements"] if x.get("field"))) for i in items],
               free=[x["name"] for x in reqs if not x.get("field")], model=[i["proposed_model"] for i in items], blockers=v["blockers"])
    c.delete(f"{base}/{v['id']}", headers=H)
    return row


def main() -> None:
    from urllib.parse import urlparse
    if urlparse(os.getenv("DATABASE_URL", "")).hostname not in ("localhost", "127.0.0.1") or os.getenv("APP_ENV", "dev") != "dev":
        raise SystemExit("Только локальная учебная база dev")
    p = lambda n: os.path.join(OUT, n)  # noqa: E731
    one = [("Погрузочно-доставочная машина на АКБ", 2, LHD)]
    two = one + [("Шахтный самосвал на АКБ", 3, TRUCK)]
    docx_spec(p("ТЗ_одна_машина.docx"), one)
    docx_spec(p("ТЗ_две_машины.docx"), two)
    subprocess.run(["soffice", "--headless", "--convert-to", "doc:MS Word 97", "--outdir", OUT, p("ТЗ_две_машины.docx")], check=True, capture_output=True)
    docx_spec(p("Тендерная_документация.docx"), TENDER, SITE, TAIL)
    subprocess.run(["soffice", "--headless", "--convert-to", "pdf", "--outdir", OUT, p("Тендерная_документация.docx")], check=True, capture_output=True)
    xlsx_table(p("Таблица_требований.xlsx"))
    xlsx_form(p("Опросный_лист.xlsx"))
    with TestClient(app) as c:
        types = {"Погрузочно-доставочная машина на АКБ": "Аккумуляторная ПДМ", "Шахтный самосвал на АКБ": "Шахтный самосвал на АКБ",
                 "Дизельная ПДМ 10 т": "Дизельная ПДМ", "Шахтный самосвал на АКБ 45 т": "Шахтный самосвал на АКБ", "Ножничный подъёмник": "Ножничный подъёмник"}
        E = lambda m, q, r, **k: {"machines": m, "qty": q, "reqs": r, **k}  # noqa: E731
        runs = [
            measure(c, "Письмо: одна машина, пары «параметр: значение», противоречие", E(1, 2, 8, conflicts=1), text=letter()),
            measure(c, "Письмо свободным текстом, без пар", E(1, 2, 5), text=prose()),
            measure(c, "Письмо свободным текстом, без пар", E(1, 2, 5), text=prose(), answer=ideal(
                [("Погрузочно-доставочная машина на аккумуляторах", 2, [("Грузоподъёмность", "т", "не менее 14 т"), ("Ширина выработки", "м", "3 м"),
                                                                          ("Работа без подзарядки", "", "смена"), ("Вместимость ковша", "м3", "6 м3"),
                                                                          ("Время зарядки", "ч", "не более 2 ч")])], None, {"Погрузочно-доставочная машина на аккумуляторах": "Аккумуляторная ПДМ"})),
            measure(c, "Запрос только с моделью", E(1, 1, 0), text=model_only()),
            measure(c, "ТЗ DOCX: одна машина, таблица", E(1, 2, 7), file=p("ТЗ_одна_машина.docx")),
            measure(c, "ТЗ DOC (Word 97–2003): две машины", E(2, 5, 12), file=p("ТЗ_две_машины.doc")),
            measure(c, "Таблица XLSX: состав и листы по машинам", E(2, 5, 12), file=p("Таблица_требований.xlsx")),
            measure(c, "Опросный лист XLSX", E(1, 1, 7), file=p("Опросный_лист.xlsx")),
            measure(c, "Тендерная документация DOCX: три типа машин, общие условия, условия сделки", E(3, 5, 10, common=3), file=p("Тендерная_документация.docx")),
            measure(c, "Тендерная документация PDF", E(3, 5, 10, common=3), file=p("Тендерная_документация.pdf")),
            measure(c, "Тендерная документация DOCX: три типа машин, общие условия, условия сделки", E(3, 5, 10, common=3), file=p("Тендерная_документация.docx"),
                    answer=ideal(TENDER, SITE, types)),
            measure(c, "ТЗ DOC (Word 97–2003): две машины", E(2, 5, 12), file=p("ТЗ_две_машины.doc"), answer=ideal(two, None, types)),
        ]
    json.dump(runs, open(p("trial.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    for r in runs:
        print(json.dumps(r, ensure_ascii=False))


if __name__ == "__main__":
    main()
