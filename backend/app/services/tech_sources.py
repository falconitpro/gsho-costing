"""Локальное извлечение ТЗ и свободных ответов. Не вызывает переводчик или LLM."""

import re
from collections import Counter

from openpyxl.utils import get_column_letter

from . import technical_case as tc

HEADERS = {
    "name": (
        "параметр",
        "показатель",
        "наименование",
        "характеристика",
        "наименование характеристики",
        "наименование параметра",
        "техническая характеристика",
        "参数",
        "参数名称",
        "项目",
        "parameter",
        "item",
        "description",
    ),
    "unit": (
        "ед изм",
        "ед измерения",
        "единица измерения",
        "ед",
        "单位",
        "unit",
        "units",
    ),
    "customer": (
        "тз",
        "требования тз",
        "требование",
        "требования",
        "требование заказчика",
        "требования заказчика",
        "требования клиента",
        "требование клиента",
        "по тз",
        "customer requirement",
        "requirement",
        "客户要求",
        "技术要求",
    ),
    "factory": (
        "ответ",
        "ответ завода",
        "ответ поставщика",
        "предложение поставщика",
        "значение завода",
        "предлагаемое значение",
        "фактическое значение",
        "факт",
        "factory answer",
        "supplier response",
        "offered",
        "actual value",
        "实际值",
        "工厂回复",
        "厂家回复",
        "供应商答复",
    ),
    "both": ("значение", "значение параметра", "value", "数值", "参数值"),
}


def role(value):
    name = re.sub(r"[.\s]+", " ", tc.norm(value)).strip()
    return next((k for k, v in HEADERS.items() if name in v), "")


def table(rows, label, requirements):
    """Не переносить соседний столбец при пустом ответе или неоднозначном заголовке."""
    lines, errors = [], []
    target = "customer" if requirements else "factory"
    mapping = None
    section = ""
    for n, raw in enumerate(rows, 1):
        tc.check(n <= 3000, "Разделите таблицу на части до 3000 строк")
        cells = [str(x).strip() if x is not None else "" for x in raw]
        if not any(cells):
            continue
        where = f"{label} · {n}"
        if n <= 2 and ("Ключ / 编码" in cells or "Подтверждаю / 确认" in cells):
            return [], [
                {
                    "file": label,
                    "reason": "Фирменный опросник: загрузите файл через основной или повторный запрос с проверкой версии.",
                }
            ]
        kinds = [role(c) for c in cells]
        if "name" in kinds and any(
            k in kinds for k in ("customer", "factory", "both", "unit")
        ):
            pick = target if target in kinds else "both"
            if (
                kinds.count("name") != 1
                or kinds.count(pick) != 1
                or kinds.count("unit") > 1
            ):
                errors.append(
                    {
                        "file": where,
                        "reason": "Не найден однозначный столбец "
                        + ("требований" if requirements else "ответа завода"),
                    }
                )
                mapping = False
            else:
                mapping = (
                    kinds.index("name"),
                    kinds.index(pick),
                    kinds.index("unit") if "unit" in kinds else None,
                )
            section = ""
            continue
        if mapping is False:
            continue
        if not mapping:
            content = [c for c in cells if c]
            if len(content) > 2:
                lines.append(
                    (where, "Условие строки " + str(n) + " | " + " / ".join(content))
                )
            else:
                lines.append((where, " | ".join(content)))
            continue
        i, j, u = mapping
        key = cells[i] if i < len(cells) else ""
        value = cells[j] if j < len(cells) else ""
        unit = cells[u] if u is not None and u < len(cells) else ""
        if not value:
            if key and sum(bool(c) for c in cells) == 1:
                section = key[:120]
            errors.append(
                {
                    "file": where,
                    "reason": "Пустая ячейка "
                    + get_column_letter(j + 1)
                    + str(n)
                    + " или заголовок раздела",
                }
            )
            continue
        if not key:
            key = f"Условие строки {n}"
        if section and re.search(
            r"выработ|клети|тоннел|габариты груза", tc.norm(section)
        ):
            key = section + ": " + key
        if (
            unit
            and unit not in ("—", "-")
            and re.fullmatch(r"[\d.,≥≤<>=±×+−%\s-]+", value)
        ):
            value += " " + unit
        address = f"{get_column_letter(i + 1)}{n} → {get_column_letter(j + 1)}{n}"
        lines.append(
            (
                f"{label} · {address}" + (" · " + section if section else ""),
                key + " | " + value,
            )
        )
    return lines, errors


def office(path, name, requirements):
    from docx import Document
    from .client_request import _eml_text

    lines, errors = [], []

    def add(rows, title):
        a, b = table(rows, name + " · " + title, requirements)
        lines.extend(a)
        errors.extend(b)

    try:
        ext = name.lower().rsplit(".", 1)[-1]
        if ext == "docx":
            doc = Document(path)
            lines.extend(
                (f"{name} · абз. {i}", p.text)
                for i, p in enumerate(doc.paragraphs, 1)
                if p.text.strip()
            )
            for n, t in enumerate(doc.tables, 1):
                add(([cell.text for cell in row.cells] for row in t.rows), f"табл. {n}")
        elif ext in {"txt", "eml"}:
            if ext == "eml":
                text = _eml_text(path)
            else:
                from pathlib import Path

                data = Path(path).read_bytes()
                try:
                    text = data.decode("utf-8-sig")
                except UnicodeError:
                    text = data.decode("cp1251")
            lines.extend(
                (f"{name} · строчка {i}", v)
                for i, v in enumerate(text.splitlines(), 1)
                if v.strip()
            )
        elif ext == "csv":
            import csv
            from pathlib import Path

            raw = Path(path).read_bytes()
            try:
                text = raw.decode("utf-8-sig")
            except UnicodeError:
                text = raw.decode("cp1251")
            try:
                dialect = csv.Sniffer().sniff(text[:4096], delimiters=";,\t")
            except csv.Error:
                dialect = csv.excel_tab if "\t" in text else csv.excel
            add(csv.reader(text.splitlines(), dialect), "CSV")
        elif ext in ("xlsx", "xlsm"):
            from openpyxl import load_workbook

            book = load_workbook(path, read_only=True, data_only=True)
            try:
                for sheet in book.worksheets:
                    if sheet.sheet_state != "visible":
                        errors.append(
                            {
                                "file": name,
                                "reason": "Пропущен скрытый лист " + sheet.title,
                            }
                        )
                        continue
                    tc.check(
                        (sheet.max_column or 0) <= 256,
                        "Сократите таблицу до 256 столбцов",
                    )
                    add(sheet.iter_rows(values_only=True), sheet.title)
            finally:
                book.close()
        else:
            return [], [{"file": name, "reason": "Пересохраните в XLSX или CSV"}]
    except tc.HTTPException:
        raise
    except Exception:
        return [], [
            {
                "file": name,
                "reason": "Файл не прочитан локально. Проверьте формат или пересохраните документ.",
            }
        ]
    if not lines and not errors:
        errors.append(
            {
                "file": name,
                "reason": "Нет доступного текста. Проверьте изображения и вложения.",
            }
        )
    return lines, errors


def prepare(lines):
    """Разделять перечисления только при наличии самостоятельных пар имя:значение."""
    from .tech_phrases import enumerated, extract
    clean = []
    originals = {}
    for label, text in lines:
        if not text.strip():
            continue
        raw = text.strip()
        if re.match(
            r"^(?:от|кому|копия|from|to|cc|bcc|sent|отправлено|subject|тема)\s*:",
            raw,
            re.I,
        ):
            continue
        tc.check(len(raw) <= 4000, "Строка превышает 4000 знаков. Разделите текст.")
        parts = enumerated(raw)
        for i, part in enumerate(parts, 1):
            where = label + (f" · часть {i}" if len(parts) > 1 else "")
            phrase = re.sub(r"^(?:[•▪●]\s*|\d+(?:\.\d+)*[.)]\s+)", "", part.strip())
            pair = extract(phrase) if "|" not in phrase else None
            if pair:
                phrase = ": ".join(pair)
            phrase = (
                re.sub(r"\s*(?:：|\t+|\s=\s|\s+-\s+(?=\d))\s*", ": ", phrase, count=1)
                if not re.search(r"[:|]", phrase)
                else phrase
            )
            if phrase and not re.search(r"[:|]", phrase):
                phrase = re.sub(
                    r"^([^\d:]{3,70}?)\s+((?:не более|не менее|≤|≥)?\s*\d[\d., ]*\s*(?:мм|кг|т|квт|mm|kg|kw|吨|毫米))$",
                    r"\1: \2",
                    phrase,
                    flags=re.I,
                )
            clean.append((where, phrase or raw))
            originals[where] = raw
    return clean, originals


def annotate(items, originals, rows):
    count = Counter(x["key"] for x in items if x.get("key"))
    for x in items:
        x["quote"] = originals.get(x["file"].split("; ")[0], x["quote"])
        k = x.get("key")
        reason = "Нет однозначной привязки"
        level = "low"
        if x.get("internal"):
            reason = "Внутренние данные Берг-Хаус"
        elif k and count[k] > 1:
            reason = "Несколько значений одного поля"
        elif x.get("measurement"):
            reason = x["measurement"]
        elif k and k in rows:
            exact = x.get("method") == "exact" and tc.norm(rows[k]["name"]) == tc.norm(
                x["name"]
            )
            level = "high" if exact else "medium"
            reason = (
                "Однозначное название"
                if exact
                else "Синоним, перевод или ранее выбранное поле"
            )
        elif x.get("route"):
            reason = x["route"]
        x.update(confidence=level, explanation=reason)


def factory(items, rows):
    """Сопоставление RU/EN/CN без присвоения статуса подтверждения."""
    from collections import defaultdict
    from .tech_language import translate
    from .tech_intake import proposals, measurement
    from .tech_review import review
    from .offers_service import req_status

    names = defaultdict(set)
    for key, row in rows.items():
        if row.get("internal") or row.get("blocked"):
            continue
        for title in (row["name"], translate(row)[0]):
            if title:
                names[tc.norm(title)].add(key)
    for target, aliases in {
        "common.width": ("width", "overall width", "整车宽度", "宽度", "车宽"),
        "common.length": ("length", "overall length", "整车长度", "长度", "车长"),
        "common.height": ("height", "overall height", "整车高度", "高度", "车高"),
        "common.payload": (
            "rated payload",
            "payload",
            "rated load",
            "额定载荷",
            "载重量",
        ),
        "common.model": ("model", "型号", "设备型号", "модель машины"),
        "id.maker": ("manufacturer", "制造商", "изготовитель"),
        "id.brand": ("brand", "品牌", "бренд", "торговая марка"),
        "id.country": ("country of origin", "生产国", "страна производства"),
        "id.site": ("factory address", "生产地址", "адрес завода"),
    }.items():
        if (
            target in rows
            and not rows[target].get("internal")
            and not rows[target].get("blocked")
        ):
            for label in aliases:
                names[label].add(target)
    proposals(items, rows)
    review(items, rows)
    for item in items:
        name = re.sub(
            r"(?<=[\u3400-\u9fff])\s+(?=[\u3400-\u9fff])", "", tc.norm(item["name"])
        )
        if name == tc.norm(item["value"]):
            item.update(key="", route="Не найдено отдельное значение")
            continue
        if item.get("internal") or item.get("route", "").startswith("Условия объекта"):
            item["key"] = ""
            continue
        choices = names.get(name, set())
        if len(choices) > 1:
            item.update(
                key="",
                route="Несколько полей с таким названием",
                suggestions=[
                    {"key": k, "reason": "Сверьте раздел"} for k in sorted(choices)[:6]
                ],
            )
            continue
        if choices:
            item.update(key=next(iter(choices)), method="exact")
        r = rows.get(item["key"])
        if not r or r.get("internal") or r.get("blocked"):
            item["key"] = ""
            continue
        val = item["value"]
        m = re.fullmatch(r"([+−-]?[\d., ]+)\s*(mm|kg|t|kW|m|毫米|公斤|吨|千瓦|米)", val)
        if m:
            unit = {
                "mm": "мм",
                "kg": "кг",
                "t": "т",
                "kW": "кВт",
                "m": "м",
                "毫米": "мм",
                "公斤": "кг",
                "吨": "т",
                "千瓦": "кВт",
                "米": "м",
            }[m[2]]
            val = m[1].strip() + " " + unit
            item["value"] = val
        item["measurement"] = measurement(val, r["unit"])
        item["comparison"] = (
            req_status(val, r["requirement"], r["unit"]) if r["requirement"] else "fact"
        )
        item["previous"] = r.get("answer", {}).get("value", "")
        if item["previous"] or r.get("decision"):
            item["route"] = "Заменит предыдущий ответ и снимет визу"
