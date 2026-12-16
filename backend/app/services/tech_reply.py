"""Подготовка внешнего ответа. Ни одного решения или подтверждения по результатам чтения."""

import re
from collections import Counter

from openpyxl import load_workbook
from openpyxl.utils import get_column_letter

from . import technical_case as tc


def changed_form(path, name, snapshot, pid, details):
    """Уцелевшие строки изменённого бланка: только на проверку, без виз и отметок завода."""
    from . import tech_profiles as profiles

    if not name.lower().endswith((".xlsx", ".xlsm")):
        return None
    try:
        book = load_workbook(path, read_only=True, data_only=False, keep_links=False)
    except Exception:
        return None
    try:
        for sheet in book.worksheets[:10]:
            if sheet.sheet_state != "visible":
                continue
            rows = sheet.iter_rows(max_col=32)
            first = next(rows, ())
            if len(first) < 5 or not (
                str(first[3].value).startswith(("Пилот / 试用版", "Берг-Хаус · "))
                or re.fullmatch("[a-f0-9]{64}", str(first[4].value))
            ):
                continue
            source = name + " · " + sheet.title
            for follow in [False, True]:
                if follow and not any(
                    tc.needs_follow_up(r) for r in snapshot["rows"].values()
                ):
                    continue
                try:
                    data = tc.questionnaire(snapshot, follow)
                except tc.HTTPException:
                    continue
                if profiles.token(data, pid) == first[4].value or (
                    follow and profiles.token(tc.questionnaire(snapshot, True, unlinked=True),pid)==first[4].value
                ):
                    break
            else:
                return [], [
                    dict(
                        file=source,
                        reason="Наш опросник другой позиции или редакции. Можно принять исходник, но не переносить ответы.",
                    )
                ]
            header = [cell.value for cell in next(rows, ())]
            names = [
                "Ключ / 编码",
                "Параметр",
                "Ед. / 单位",
                "Требование заказчика / 客户要求",
                "Ответ завода / 供应商答复",
                "Источник / 依据",
            ]
            if any(header.count(h) != 1 for h in names):
                return [], [
                    dict(
                        file=source,
                        reason="Изменены столбцы нашего опросника. Сохраните исходник и проверьте заголовки.",
                    )
                ]
            columns = [header.index(h) for h in names]
            expected = {f["key"]: f for f in data["fields"]}
            found, extracted, errors = set(), [], []
            for n, row in enumerate(rows, 3):
                tc.check(n <= 3000, "Разделите таблицу на части до 3000 строк")
                if not row or not any(c.value is not None for c in row):
                    continue
                where = f"{source} · {get_column_letter(columns[4] + 1)}{n}"
                if any(row[i].data_type in ("f", "e") for i in columns):
                    errors.append(
                        dict(
                            file=where,
                            reason="Формула или ошибка в строке. Проверьте оригинал.",
                        )
                    )
                    continue
                k, title, unit, req, answer, evidence = (
                    profiles._answer(row[i].value) for i in columns
                )
                field = expected.get(k)
                if (
                    not field
                    or k in found
                    or [title, unit, req]
                    != [
                        field["name"].strip(),
                        field["unit"].strip(),
                        profiles.bilingual(field).strip(),
                    ]
                ):
                    errors.append(
                        dict(
                            file=where,
                            reason="Изменена или не опознана строка: " + title[:100],
                        )
                    )
                    continue
                found.add(k)
                if not answer:
                    continue
                tc.check(
                    len(title) + len(answer) + len(evidence) < 3900,
                    "Сократите строку ответа",
                )
                details[where] = dict(templateKey=k, inferred=True, note=evidence)
                extracted.append((where, title + " | " + answer))
            kind = "дозапрос" if follow else "основной опросник"
            errors.insert(
                0,
                dict(
                    file=source,
                    reason=f"Наш {kind}: неполный или изменённый бланк. Не сверено строк: {len(expected) - len(found)}. Только черновик, без подтверждения.",
                ),
            )
            return extracted, errors
    finally:
        book.close()
    return None


def sentence(raw):
    """Убираем только однозначную связку, без изменения цифр и условий."""
    line = raw.strip()
    if "|" in line or "\t" in line or len(line) > 4000:
        return raw
    result = re.fullmatch(
        r"(.{2,90}?)\s+(?:составляет|равна?|равно|is|equals|will be)\s+(.+)", line, re.I
    ) or re.fullmatch(r"([\u3400-\u9fff]{2,25})(?:为|是)(.+)", line)
    if result:
        return result[1] + " | " + result[2].rstrip(".。")
    compact = re.fullmatch(
        r"([\u3400-\u9fff]{2,22})([+−-]?\d[\d.,]*\s*(?:mm|毫米|吨|kg|千克|kW|千瓦))",
        line,
        re.I,
    )
    if compact:
        return compact[1] + " | " + compact[2]
    return raw


def pasted(lines, table, details):
    # Таблица, скопированная из почты/Excel. Не разрезаем текст по запятым в числах.
    result, errors, block = [], [], []

    def flush():
        if not block:
            return
        if len(block) == 1:
            result.extend(block)
        else:
            data, issues = table(
                (line.split("\t") for _, line in block),
                block[0][0] + " · таблица",
                False,
                details,
            )
            result.extend(data)
            errors.extend(issues)
        block.clear()

    for source, raw in lines:
        if "\t" in raw and " | " not in raw:
            if block and source.rsplit(" · ", 1)[0] != block[-1][0].rsplit(" · ", 1)[0]:
                flush()
            block.append((source, raw))
        else:
            flush()
            result.append((source, raw))
    flush()
    return result, errors


def checks(items, rows, model, profile):
    codes = re.compile(
        r"(?<![A-Z0-9])[A-Z]{1,10}-?\d{2,6}(?:[A-Z][A-Z0-9]*)?(?![A-Z0-9])"
    )

    def extract(text):
        return {re.sub("[- ]", "", c) for c in codes.findall((text or "").upper())}

    expected = extract(model)
    declared = set()
    families = set()
    for x in items:
        if x.get("method") == "component":
            continue
        if x.get("key") == "common.model" or tc.norm(x["name"]) in {
            "тип машины",
            "модель",
            "модель машины",
            "модель оборудования",
            "model",
            "machine model",
            "型号",
            "设备型号",
        }:
            declared.update(extract(x["value"]))
            if re.search(r"самосвал|dump truck|矿用卡车", x["value"], re.I):
                families.add("truck")
            if re.search(
                r"\b(?:пдм|lhd)\b|погрузочно-доставочн|铲运机", x["value"], re.I
            ):
                families.add("lhd")
    warning = ""
    if len(declared) > 1 or len(families) > 1:
        warning = "В пакете несколько моделей. Разделите ответы по машинам."
    elif families and profile.split("-")[0] not in families:
        warning = "Тип машины в ответе не совпадает с профилем позиции."
    elif expected and declared and expected.isdisjoint(declared):
        warning = "Модель в ответе отличается от модели позиции."
    # A single machine code in a type cell is evidence for a draft, not a visa.
    target=rows.get("common.model") or {}
    if (not warning and len(declared)==1 and target and not target.get("answer")
            and not target.get("decision") and not any(i.get("key")=="common.model" for i in items)):
        candidates=[x for x in items if tc.norm(x.get("name",""))=="тип машины"
            and not any(x.get(k) for k in ("key","internal","note","conflict","clarification","chineseOnly"))
            and x.get("file") and len(codes.findall(x["value"].upper()))==1]
        if len(candidates)==1:
            item=candidates[0]
            code=codes.findall(item["value"].upper())[0]
            if (not extract(item.get("original")) or extract(item.get("original"))==declared) and not re.search(
                    r"[/;?]|\b(?:или|аналог|вариант|опция)\b",item["value"],re.I):
                item.update(key="common.model",value=code,quote=item.get("quote") or item["value"],
                    confidence="medium",route="Модель из типа машины · сверить обозначение",
                    suggestions=[],explanation="Исходное обозначение сохранено в цитате")
    count = Counter(x["key"] for x in items if x.get("key"))
    for x in items:
        key = x.get("key")
        row = rows.get(key)
        if not row:
            continue
        if count[key] > 1:
            x["conflict"] = True
        if (
            x.get("note")
            or x.get("chineseOnly")
            or x.get("measurement")
            or x.get("clarification")
        ):
            continue
        if (
            x.get("original")
            and not x.get("sameNumber")
            and x["value"] != x["original"]
        ):
            x["explanation"] = "Сверьте оригинал и перевод перед переносом"
    return dict(declared=sorted(declared), expected=model or "", warning=warning)


def additional(s, item, by):
    """Вне состава опросника. Не меняет его ключи, ТЗ или выпуск документов."""
    name, value = item.name.strip(), item.value.strip()
    tc.check(
        not item.key and name and value and item.file.strip() and item.quote.strip(),
        "Дополнение требует названия, значения и источника",
    )
    tc.check(
        not item.internal
        and not tc.office_only(name)
        and not tc.profiles.supplier_only(" ".join((name, value, item.quote))),
        "Внутренние сведения не являются ответом завода",
    )
    tc.check(
        not any(tc.norm(r["name"]) == tc.norm(name) for r in s["rows"].values()),
        "Такая характеристика уже есть в карте. Выберите её вместо дополнения.",
    )
    extras = s.setdefault("supplemental", [])
    tc.check(len(extras) < 500, "Достигнут предел дополнительных сведений")
    tc.check(
        not any(
            tc.norm(x["name"]) == tc.norm(name)
            and tc.norm(x["value"]) == tc.norm(value)
            for x in extras
        ),
        "Это дополнение уже сохранено",
    )
    extras.append(
        dict(
            name=name,
            value=value,
            unit=item.unit,
            file=item.file,
            quote=item.quote,
            confirmed=False,
            by=by,
        )
    )
