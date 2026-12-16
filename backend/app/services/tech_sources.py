"""Локальное извлечение ТЗ и свободных ответов. Не вызывает переводчик или LLM."""

import re
from collections import Counter

from openpyxl.utils import get_column_letter

from . import technical_case as tc

HEADERS = {
    "name": (
        "технические характеристики",
        "название", "описание параметра", "технические параметры", "характеристики", "параметры",
        "feature", "property", "technical data", "specification item", "技术指标", "名称", "指标名称",
        "technical parameter", "parameter name", "技术参数", "参数项目", "наименование показателя",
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
        "параметры, требуемые заказчику", "параметры требуемые заказчику",
        "required value", "customer specification", "客户技术要求", "要求值", "требуемое значение",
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
        "factory response", "vendor reply", "manufacturer response", "offered specification",
        "фактические параметры завода", "ответ изготовителя оборудования", "предложение изготовителя",
        "供方答复", "厂家响应", "供应商回复",
        "данные поставщика", "предложение завода", "предложение", "по факту", "данные завода",
        "ответ производителя", "завод", "ответ участника", "manufacturer value", "supplier answer",
        "actual", "factory value", "reply", "response", "proposal", "供方响应", "响应值", "厂家参数", "回复",
        "offered value", "supplier's offer", "工厂答复", "厂家提供值", "实际参数", "ответ изготовителя",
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
    "both": ("значение", "значения", "значение параметра", "value", "values", "数值", "参数值"),
}


def role(value):
    name = re.sub(r"[.\s]+", " ", tc.norm(value)).strip()
    parts = re.split(r"\s*[/／]\s*|\s*\n\s*", value.strip())
    if len(parts) > 1:
        roles = {next((k for k, v in HEADERS.items() if tc.norm(p) in v), "") for p in parts}
        if len(roles) == 1 and "" not in roles:
            return roles.pop()
        if len(roles - {""}) > 1:
            return "ambiguous"
    return next((k for k, v in HEADERS.items() if name in v), "")


def _bilingual(cells):
    # Две локализации одного поля, не два разных предложения.
    def tag(value):
        compact = re.sub(r"[.\s()（）/／]", "", value.casefold())
        return {
            "параметр": "ru", "参数": "cn", "едизм单位": "unit", "ед单位": "unit",
            "значениерус数值俄文": "answer", "значениекит数值中文": "original",
            "значениерус": "answer", "значениекит": "original",
            "требованиязаказчика客户要求": "req", "требованиязаказчикакит客户要求中文": "req_cn",
            "комментарийдокумент备注文件编号": "note",
        }.get(compact)
    tags = [tag(c) for c in cells]
    if not {"ru", "cn", "answer", "original"}.issubset(tags):
        return None
    if any(tags.count(t) > 1 for t in set(tags) if t) or any(
        not t and role(c) in ("factory", "both", "customer", "ambiguous", "unit", "name")
        for c, t in zip(cells, tags)
    ):
        return {}
    return {t: i for i, t in enumerate(tags) if t}


def table(rows, label, requirements, details=None):
    """Не переносить соседний столбец при пустом ответе или неоднозначном заголовке."""
    lines, errors = [], []
    target = "customer" if requirements else "factory"
    mapping = None
    note_index = None
    notes = []
    layout = None
    blanks = 0
    section = ""
    for n, raw in enumerate(rows, 1):
        tc.check(n <= 3000, "Разделите таблицу на части до 3000 строк")
        cells = [str(x).strip() if x is not None else "" for x in raw]
        if not any(cells):
            continue
        where = f"{label} · {n}"
        if requirements and mapping and "табл." in label and len(set(c for c in cells if c))==1 and sum(bool(c) for c in cells)>1 and not layout:
            if max(mapping[:2])<len(cells) and cells[mapping[0]]==cells[mapping[1]] and len(cells[mapping[0]])>3:
                section=cells[mapping[0]][:120]
                continue
        if "Ключ / 编码" in cells or "Подтверждаю / 确认" in cells or (n == 1 and "Пилот / 试用版" in cells):
            return [], [
                {
                    "file": label,
                    "reason": "Наш опросник. Проверьте позицию и редакцию, загрузите его отдельно. Исходник можно принять без переноса значений.",
                }
            ]
        if "参数" in cells and any(c.casefold() == "параметр" for c in cells):
            layout = _bilingual(cells)
            if layout is not None:
                if not mapping and n <= 15:
                    lines.clear()
                mapping = False
                section = ""
                if not layout or (requirements and "req" not in layout):
                    errors.append({"file": where, "reason": "Неоднозначные столбцы или нет требований заказчика"})
                    layout = None
                continue
        if layout:
            def get(tag):
                idx = layout.get(tag, len(cells))
                return cells[idx] if idx < len(cells) else ""

            if sum(bool(c) for c in cells) == 1 and cells[0] and 0 not in layout.values():
                section = cells[0][:100]
                continue
            primary, secondary = ("req", "req_cn") if requirements else ("answer", "original")
            selected = primary if get(primary) else secondary
            title = "ru" if get("ru") else "cn"
            key, value = get(title), get(selected)
            note = "" if requirements else get("note")
            if not value:
                if note:
                    errors.append({"file": where, "reason": "Только комментарий: " + note[:500] + (" · " + key[:120] if key else "")})
                elif key:
                    blanks += 1
                continue
            if not key:
                errors.append({"file": where, "reason": "Значение без названия параметра: " + value[:300]})
                continue
            i, j = layout[title], layout[selected]
            unit = get("unit").split(" / ")[0].strip()
            if unit in ("указать", "Да/Нет", "дата"):
                unit = ""
            mapping = (i, j, None)
            kinds = []
        else:
            kinds = [role(c) for c in cells]
        if "ambiguous" in kinds and any(k in kinds for k in ("name","customer","factory","unit","both")):
            errors.append({"file": where, "reason": "В одном заголовке разные роли. Разделите столбцы."})
            mapping = False
            continue
        if not requirements and kinds.count("name") == 2 and "参数" in cells and "Параметр" in cells:
            kinds[cells.index("参数")] = ""
        if "name" in kinds and any(
            k in kinds for k in ("customer", "factory", "both", "unit")
        ):
            if mapping is None and n <= 15 and not requirements:
                lines.clear()
            pick = target if target in kinds else "both"
            notes = [idx for idx, c in enumerate(cells) if tc.norm(c) in {
                "примечание", "комментарий", "комментарий завода", "notes", "note", "comments", "comment",
                "remarks", "remark", "备注", "примечание / 备注", "комментарий / 备注",
                "примечание завода", "условия поставщика", "factory remarks", "供应商备注"}]
            note_index = notes[0] if notes else None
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
            if not requirements and len(content)==2 and details is not None:
                details[where] = dict(inferred=True)
            if not requirements and len(content) in (3, 4):
                parts = content[1:] if re.fullmatch(r"\d+(?:\.\d+)*[.)]?", content[0]) else content
                if len(parts) == 2 or (len(parts) == 3 and re.fullmatch(
                    r"мм|mm|м|m|кг|kg|т|t|квт|kw|квт·ч|kwh|м³|m³|%|°|шт|毫米|千克|吨", parts[1], re.I
                ) and re.fullmatch(r"[+−-]?[\d., ]+", parts[2])):
                    lines.append((where, parts[0] + " | " + parts[-1] + (" " + parts[1] if len(parts) == 3 else "")))
                    if details is not None:
                        details[where] = dict(inferred=True)
                    continue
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
        if not layout:
            unit = cells[u] if u is not None and u < len(cells) else ""
            if not requirements and note_index is not None:
                comments = [(idx, cells[idx]) for idx in notes if idx < len(cells) and cells[idx]]
                if comments and not value:
                    errors.append({"file": where, "reason": "Только комментарий: " +
                                   " · ".join(f"{get_column_letter(idx+1)}{n}: {c[:300]}" for idx,c in comments)[:600] +
                                   " · " + key[:120]})
                    continue
        if not value:
            if requirements and key and re.search(r"\b(?:должн\w*|необходимо|обязан\w*)\b",key,re.I):
                lines.append((where, "Условие строки "+str(n)+" | "+key))
                continue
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
        if section and not requirements and tc.norm(key) in ("модель", "model", "型号", "марка", "тип", "производитель"):
            if not re.search(r"общие данные|общие характеристики|general (data|information)|总体参数", section, re.I):
                key = section.split(" / ")[0] + ": " + key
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
        origin = f"{label} · {address}" + (" · " + section if section else "")
        if not layout and not requirements and details is not None and note_index is not None and note_index < len(cells):
            combined = " · ".join(c for _, c in comments)
            tc.check(len(key)+len(value)+len(combined) <= 3900, f"{where}: слишком длинный комментарий")
            details[origin] = dict(note=combined)
        if layout and details is not None:
            original = get(secondary) if selected == primary else ""
            tc.check(len(original) + len(note) + len(key) + len(value) <= 3900,
                     f"{where}: сократите текст и комментарий до 3900 знаков")
            tc.check(origin not in details, "Совпадают имена файлов и адреса строк. Разберите файлы отдельно.")
            details[origin] = dict(original=original, note=note, chineseOnly=selected == secondary,
                                   sameNumber=bool(re.fullmatch(r"[+−-]?\d+(?:[.,]\d+)?", original)
                                                   and original == get(primary)))
        lines.append((origin, key + " | " + value))
    if blanks:
        errors.append({"file": label, "reason": f"Пустых значений: {blanks} (не перенесены)"})
    return lines, errors


def cell_notes(archive,sheet,errors):
    """Read Excel comments without expanding the entire workbook."""
    import posixpath
    from xml.etree import ElementTree as xml
    from zipfile import BadZipFile
    notes={}
    parent,base=posixpath.split(sheet._worksheet_path)
    rels=posixpath.join(parent,"_rels",base+".rels")
    if rels not in archive.namelist():
        return notes
    def parse(part):
        if archive.getinfo(part).file_size>1_000_000:
            raise ValueError()
        raw=archive.read(part)
        if b"<!DOCTYPE" in raw.upper():
            raise ValueError()
        return xml.fromstring(raw)
    try:
        for link in parse(rels):
            if not link.get("Type","").endswith("/comments") or link.get("TargetMode")=="External":
                continue
            part=posixpath.normpath(posixpath.join(parent,link.attrib["Target"])).lstrip("/")
            for comment in parse(part).iterfind(".//{*}comment"):
                ref=comment.get("ref","")
                m=re.fullmatch(r"[A-Z]{1,3}(\d+)",ref)
                if m:
                    content="".join(t.text or "" for t in comment.iterfind(".//{*}t")).strip()
                    if content:
                        notes.setdefault(int(m[1]),[]).append(ref+": "+content[:500])
    except (BadZipFile,KeyError,ValueError,xml.ParseError):
        errors.append(dict(file=sheet.title,reason="Проверьте примечания в исходной книге"))
    return notes


def office(path, name, requirements, details=None):
    from docx import Document
    from .legacy_word import WordError, document
    from .client_request import _eml_text

    lines, errors = [], []

    def add(rows, title):
        a, b = table(rows, name + " · " + title, requirements, details)
        lines.extend(a)
        errors.extend(b)

    try:
        ext = name.lower().rsplit(".", 1)[-1]
        if ext in ("doc", "docx"):
            doc = document(path) if ext == "doc" else Document(path)
            structured = requirements and any(
                any("параметры, требуемые заказчику" in tc.norm(c.text) for c in t.rows[0].cells)
                for t in doc.tables if len(t.rows)
            )
            for i, p in enumerate(doc.paragraphs, 1):
                where = f"{name} · абз. {i}"
                if not p.text.strip():
                    continue
                if structured and tc.norm(p.text).startswith("на поставку ") and len(p.text)<600:
                    errors.append(dict(file=where,reason="Сверьте состав позиции по заголовку: "+p.text.strip()))
                    continue
                if structured and re.fullmatch(
                    r'(?:техническое задание|(?:ао|оао|пао|ооо) [«"].{1,100}[»"]|[_«][_\s»а-я.0-9]{4,80}|на поставку [^\d]{2,170})',
                    tc.norm(p.text)):
                    continue
                if requirements and doc.tables and re.fullmatch(
                    r"(?:утверждаю|согласовано|согласован[оа]?|главный (?:инженер|энергетик|механик)|директор|начальник)\b[^\d]{0,110}",
                    tc.norm(p.text)) and not re.search(r"обязан|должен|требу",tc.norm(p.text)):
                    continue
                if ext == "doc" and re.search(
                    r"(?:параметр|характеристика|参数).{0,36}(?:тз|требовани|客户要求).{0,32}(?:ответ|предложение|工厂回复)",
                    tc.norm(p.text),
                ):
                    errors.append({"file": where, "reason": "Не разделены столбцы ТЗ и ответа в DOC. Сверьте таблицу с оригиналом."})
                    continue
                lines.append((where, p.text))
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
        elif ext == "xls":
            import xlrd
            with xlrd.open_workbook(path, on_demand=True) as book:
                for sheet in book.sheets():
                    if sheet.visibility:
                        errors.append(dict(file=name, reason="Пропущен скрытый лист " + sheet.name))
                        continue
                    tc.check(sheet.nrows <= 3000 and sheet.ncols <= 256, "Разделите таблицу XLS")
                    def values(row):
                        return [None if c.ctype == xlrd.XL_CELL_ERROR else
                                xlrd.xldate_as_datetime(c.value, book.datemode).isoformat() if c.ctype == xlrd.XL_CELL_DATE else
                                int(c.value) if c.ctype == xlrd.XL_CELL_NUMBER and c.value.is_integer() else c.value
                                for c in row]
                    add((values(sheet.row(i)) for i in range(sheet.nrows)), sheet.name)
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
                    warnings={n:"Примечание Excel: "+"; ".join(values)[:850]
                              for n,values in cell_notes(book._archive,sheet,errors).items()}
                    def typed():
                        for n,line in enumerate(sheet.iter_rows(),1):
                            formats=[f"{c.coordinate}: {c.value} ({c.number_format}, {c.data_type})"
                                     for c in line if c.value is not None and "%" in (c.number_format or "")]
                            if formats:
                                warnings[n]="Формат Excel: "+"; ".join(formats)[:450]+". Сверьте долю и проценты. "+warnings.get(n,"")
                            yield [c.value for c in line]
                    start=len(lines)
                    add(typed(),sheet.title)
                    if details is not None:
                        for address,_ in lines[start:]:
                            pos=re.search(r"→ [A-Z]+(\d+)",address)
                            if pos and int(pos[1]) in warnings:
                                d=details.setdefault(address,{})
                                d["note"]=" ".join([warnings[int(pos[1])],d.get("note","")]).strip()
            finally:
                book.close()
        else:
            return [], [{"file": name, "reason": "Пересохраните в XLSX или CSV"}]
    except WordError as exc:
        return [], [{"file": name, "reason": str(exc)}]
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


def prepare(lines, reply=False):
    """Разделять перечисления только при наличии самостоятельных пар имя:значение."""
    from .tech_phrases import enumerated, extract
    from .tech_reply import sentence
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
        if len(parts) == 1 and " | " not in raw:
            # Несколько независимых характеристик в абзаце письма.
            segments = re.split(r"(?<=[а-яА-Яa-zA-Z³%])\.\s+|。\s*", raw.rstrip("。"))
            if len(segments) > 1 and all(extract(s) for s in segments):
                parts = segments
        for i, part in enumerate(parts, 1):
            where = label + (f" · часть {i}" if len(parts) > 1 else "")
            phrase = re.sub(r"^(?:[•▪●]\s*|\d+(?:\.\d+)*[.)]\s+)", "", part.strip())
            if reply:
                phrase = sentence(phrase)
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
    from .tech_bounds import compare
    from .tech_triage import incomplete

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
        "id.maker": ("manufacturer", "制造商", "изготовитель", "завод-изготовитель (полное наименование)"),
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
    tentative = {
        "длина (транспортное положение)": "common.length",
        "ширина": "common.width", "высота": "common.height",
        "дорожный просвет (клиренс)": "common.clearance",
        "радиус поворота внешний": "common.turn", "радиус поворота внутренний": "common.inner_turn",
        "полная масса": "common.gross_mass", "снаряженная масса": "common.curb_mass",
        "грузоподъемность": "common.payload", "тип машины": "common.model",
    }
    proposals(items, rows)
    review(items, rows)
    for item in items:
        name = re.sub(
            r"(?<=[\u3400-\u9fff])\s+(?=[\u3400-\u9fff])", "", tc.norm(item["name"])
        )
        from .tech_matching import component
        part = re.search(r" · [A-Z]+\d+ → [A-Z]+\d+ · (.+)$",item.get("file",""))
        if part:
            item["component"] = part[1]
        choices = names.get(name, set())
        link = component(item, rows, choices) if not item.get("templateKey") else None
        if link and link in choices and tentative.get(name) in rows and rows[tentative[name]].get("requirement") and not rows[link].get("requirement"):
            link=tentative[name]
        if link is None and re.search(r": (?:модель|model|型号|тип|марка|производитель)$", name):
            item.update(key="", route="Проверьте модель или марку именно этого узла", method="component")
            continue
        if name == tc.norm(item["value"]):
            item.update(key="", route="Не найдено отдельное значение")
            continue
        if item.get("internal") or item.get("route", "").startswith("Условия объекта"):
            item["key"] = ""
            continue
        if item.get("templateKey") in rows:
            item.update(key=item["templateKey"], method="partial")
        elif link is not None:
            item.update(key=link, method="component", suggestions=[])
            if not link:
                item.update(route="Нет однозначного поля в разделе узла")
                if item.get("component") and ": " not in item["name"]:
                    item["name"]=item["component"].split(" / ")[0]+": "+item["name"]
                continue
        elif len(choices) > 1:
            item.update(
                key="",
                route="Несколько полей с таким названием",
                suggestions=[
                    {"key": k, "reason": "Сверьте раздел"} for k in sorted(choices)[:6]
                ],
            )
            continue
        if link is not None:
            item["route"] = "Сверьте узел и исполнение"
        elif item.get("method") == "partial":
            item["route"] = "Проверьте изменённый бланк"
        elif tentative.get(name) in rows and rows[tentative[name]].get("requirement") and not any(
            rows[k].get("requirement") for k in choices if k!=tentative[name]
        ):
            item.update(key=tentative[name],method="suggestion")
        elif choices:
            item.update(key=next(iter(choices)), method="exact")
        elif tentative.get(name) in rows and not item.get("key"):
            item.update(key=tentative[name], method="suggestion")
        r = rows.get(item["key"])
        if not r or r.get("internal") or r.get("blocked"):
            item["key"] = ""
            if item.get("component") and name in {"тип охлаждения","номинальное напряжение / ток","степень защиты","масса","кпд"}:
                item["name"]=item["component"].split(" / ")[0]+": "+item["name"]
            continue
        val = item["value"]
        m = re.fullmatch(r"([+−-]?[\d., ]+)\s*(mm|kg|t|kW|m|毫米|公斤|吨|千瓦|米|千克|立方米|千瓦时|伏|安培|m³|kWh)", val)
        if m:
            unit = {
                "千克": "кг", "立方米": "м³", "千瓦时": "кВт·ч", "伏": "В",
                "安培": "А", "m³": "м³", "kWh": "кВт·ч",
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
        if not r["unit"] and tc.norm(item["name"]).startswith(("модель ", "обозначение ")) and re.fullmatch(r"[\w.-]+",val):
            item["measurement"] = ""
        gap = incomplete(r["requirement"], val)
        if tc.norm(val) in {"соответствует","符合","满足","complies","tbd","—","-","/","нет данных"}:
            gap = ("Нет значения", "Запросите конкретное значение или описание исполнения.")
        if gap:
            item.update(comparison="unknown", measurement=gap[1], clarification=gap[1])
        else:
            item["comparison"] = compare(val, r["requirement"], r["unit"])[0] if r["requirement"] else "fact"
        item["previous"] = r.get("answer", {}).get("value", "")
        if item["previous"] or r.get("decision"):
            item["route"] = "Заменит предыдущий ответ и снимет визу"
