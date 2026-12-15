"""Два независимых черновика, без отправки и без внутренних комментариев."""
from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill
from . import technical_case as tc


def restore(snapshot, previous, keys):
    tc.check(len(keys) == 1 and keys[0] in snapshot["rows"], "Выберите решение")
    key = keys[0]
    row = snapshot["rows"][key]
    old = previous["rows"].get(key)
    tc.check(old and row.get("decision") and row.get("decision") != old.get("decision")
             and row.get("answer") == old.get("answer")
             and row.get("requirement") == old.get("requirement"), "Решение не менялось в последней версии", 409)
    row.pop("decision")
    if old.get("decision"):
        row["decision"] = old["decision"]


def lines(rows, recipient):
    for r in rows:
        if r.get("internal") or r.get("blocked") or r.get("offer") or not r.get("question"):
            continue
        kind = r["question"][0]
        if recipient == "client":
            if not (r.get("clientCheck") or any(n["field"] == "requirement" for n in r.get("quality", []))):
                continue
            question = "Уточните действующее требование, единицу и допустимые пределы."
            previous = ""
        else:
            if kind != "factory" or not tc.needs_follow_up(r):
                continue
            question = tc.clarification(r)[1]
            if not (r.get("decision") or {}).get("kind"):
                question = ("Укажите фактическое значение, документ и страницу в поле «Ответ». "
                            "请在答复栏中注明实际值、文件及页码。")
            previous = (r.get("answer") or {}).get("value", "")
        yield [r["name"], r["unit"], r["requirement"], previous, question, ""]


def priority(rows):
    """Only fixed technical questions and explicitly requested alternatives, no internal notes."""
    for r in rows:
        if r.get("internal") or r.get("blocked") or r.get("offer") or not r.get("requirement"):
            continue
        decision=r.get("decision") or {}
        if decision and decision.get("kind")!="alternative":
            continue
        if decision:
            question=tc.clarification(r)[1]
        elif r.get("follow_call"):
            question="Подтвердите значение, оставшееся открытым при разговоре."
        elif (r.get("preliminary") or {}).get("result") in ("mismatch","variants"):
            question=tc.clarification(r)[1] or "Предложите исполнение в пределах требования."
        elif r.get("insight"):
            question=r["insight"]["question"]
        elif r.get("critical") and not (r.get("answer") or {}).get("value"):
            question="Укажите гарантированное значение и условия измерения."
        else:
            continue
        yield [r["name"],r["unit"],r["requirement"],(r.get("answer") or {}).get("value",""),question,""]


def workbook(rows, recipient, model, revision,focus=False):
    data = list(priority(rows) if focus else lines(rows, recipient))
    tc.check(data, "Нет вопросов этому адресату", 409)
    book = Workbook()
    sheet = book.active
    sheet.title = "Уточнения"
    sheet.freeze_panes = "B3"
    sheet.sheet_view.showGridLines = False
    sheet.merge_cells("A1:F1")
    label = "клиенту" if recipient == "client" else "заводу"
    tc.put(sheet["A1"], f"Черновик · вопросы {label} · {model} · v{revision}")
    if focus:
        tc.put(sheet["A1"], f"Ключевые вопросы · {model} · v{revision} · не заменяет полный опросник")
    sheet.row_dimensions[1].height = 28
    for letter, width in zip("ABCDEF", [34, 12, 40, 28, 58, 36]):
        sheet.column_dimensions[letter].width = width
    for i, fields in enumerate([["Характеристика", "Ед.", "Требование", "Прежний ответ", "Вопрос", "Ответ"], *data], 2):
        sheet.row_dimensions[i].height = 32 if i == 2 else 88
        for j, value in enumerate(fields, 1):
            cell = sheet.cell(i, j)
            tc.put(cell, value)
            cell.font = Font(name="Arial", bold=i == 2, color="FFFFFF" if i == 2 else "173654")
            cell.fill = PatternFill("solid", fgColor="173654" if i == 2 else "E5F3FF" if j == 6 else "F8FAFC" if i % 2 else "FFFFFF")
    if recipient == "client":
        sheet.column_dimensions["D"].hidden = True
    return tc.save(book)
