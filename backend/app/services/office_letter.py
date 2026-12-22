"""Генерация официальных писем Канцелярии на фирменном бланке ООО «Берг-Хаус»."""
from __future__ import annotations

import copy
import re
from datetime import date
from typing import Optional

from docx import Document
from docx.enum.table import WD_CELL_VERTICAL_ALIGNMENT
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.shared import Cm, Pt, RGBColor
from docx.text.paragraph import Paragraph
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..core.clock import today as msk_today
from ..models import HrEmployee, OfficeDoc, OfficeSigner, User

from .letterhead import FILES, active
from .office_facsimile import frozen
from .russian_case import name_dative, position_dative

COMPANY_PHONE = "+7 (495) 287-42-95"   # D-337: рабочий телефон Берг-Хаус в строке исполнителя


def _fmt_date(d: Optional[date]) -> str:
    return d.strftime("%d.%m.%Y") if d else ""


def _short_fio(full_name: str) -> str:
    """«Добров Евгений Александрович» -> «Е.А. Добров»."""
    parts = [p for p in (full_name or "").strip().split() if p]
    if len(parts) >= 3:
        return f"{parts[1][0]}.{parts[2][0]}. {parts[0]}"
    if len(parts) == 2:
        return f"{parts[1][0]}. {parts[0]}"
    return (full_name or "").strip()


def _set_para(p, text: str) -> None:
    """Обновляет текст абзаца, сохраняя форматирование первого run."""
    if p.runs:
        p.runs[0].text = text
        for r in p.runs[1:]:
            r.text = ""
    else:
        p.add_run(text)


def _remove_para(p) -> None:
    el = p._element
    parent = el.getparent()
    if parent is not None:
        parent.remove(el)


def _insert_para_before(ref_para, text: str) -> None:
    """Клонирует pPr и стиль ref_para (сохраняя все отступы и выравнивание) и вставляет абзац перед ref_para."""
    new_p = copy.deepcopy(ref_para._element)
    ref_para._element.addprevious(new_p)
    _set_para(Paragraph(new_p, ref_para._parent), text)


def _split_body(raw: str) -> tuple[Optional[str], list[str]]:
    """Извлекает обращение (если первая строка начинается с «Уважаем...») и список абзацев тела письма."""
    text = (raw or "").replace("\r\n", "\n").strip()
    if not text:
        return None, []
    blocks = text.splitlines()
    salutation: Optional[str] = None
    if blocks and re.match(r"^(Уважаем|Добрый\s+день|Здравствуйте)", blocks[0], re.I):
        salutation = blocks.pop(0)
    return salutation, blocks


def _split_contact(contact: str) -> tuple[str, str]:
    """Пытается разделить строку контакта на должность и ФИО (если указаны через запятую или перевод строки)."""
    c = (contact or "").strip()
    if not c:
        return "", ""
    if "\n" in c:
        lines = [x.strip() for x in c.split("\n") if x.strip()]
        return (lines[0], " ".join(lines[1:])) if len(lines) > 1 else ("", lines[0])
    if "," in c:
        left, right = [x.strip() for x in c.split(",", 1)]
        return left, right
    return "", c


_NAME_WORD = re.compile(r"^(?:[А-ЯЁ][а-яё]+(?:-[А-ЯЁ][а-яё]+)?|[А-ЯЁ]\.(?:\s?[А-ЯЁ]\.)?)$")
_FAREWELL = re.compile(r"^(с\s+уважением|с\s+наилучшими\s+пожеланиями|искренне\s+ваш[аи]?|с\s+благодарностью|всего\s+доброго)\b", re.I)
PROJECT_MARK = "ПРОЕКТ"
GREY = RGBColor(0x80, 0x80, 0x80)


def _looks_like_name(text: str) -> bool:
    """«Иванов И.И.», «Иван Иванович Иванов», «И.И. Иванов» — ФИО; «начальник отдела снабжения» — нет."""
    words = (text or "").replace(".", ". ").split()
    return 1 < len(words) <= 4 and all(_NAME_WORD.match(w) for w in words)


def ref_line(db: Session, doc: OfficeDoc) -> str:
    """«На № … от …»: реквизиты из карточки исходящего (ref_number/ref_date), иначе из входящего-родителя —
    пара берётся целиком либо из реквизитов отправителя (sender_number + sender_date), либо из нашего вх. номера + даты регистрации."""
    num = (getattr(doc, "ref_number", "") or "").strip()
    on = getattr(doc, "ref_date", None)
    if not num and doc.reply_to_id:
        parent = db.get(OfficeDoc, doc.reply_to_id)
        if parent is not None:
            if (parent.sender_number or "").strip():
                num, on = parent.sender_number.strip(), parent.sender_date
            else:
                num, on = (parent.number or "").strip(), parent.reg_date
    if not num:
        return ""
    return f"На № {num} от {_fmt_date(on)}" if on else f"На № {num}"


def take_farewell(blocks: list[str]) -> str:
    """Если текст заканчивается прощанием («С уважением,», «С наилучшими пожеланиями» …) — убирает его из абзацев
    (вместе с пустыми строками в конце) и возвращает; шаблонная строка бланка тогда не дублируется."""
    while blocks and not blocks[-1].strip():
        blocks.pop()
    if blocks and _FAREWELL.match(blocks[-1].strip()):
        text = blocks.pop().strip()
        while blocks and not blocks[-1].strip():
            blocks.pop()
        return text if text.endswith(",") else text.rstrip(".!") + ","
    return ""


def letter_addressee(contact: str) -> tuple[str, str]:
    """D-337: контакт карточки («Иванов И.И., начальник отдела снабжения») → «кому»: должность и ФИО в дательном падеже."""
    role_str, person_str = _split_contact(contact or "")
    if _looks_like_name(role_str) and not _looks_like_name(person_str):   # «Иванов И.И., снабжение» → должность, ФИО
        role_str, person_str = person_str, role_str
    if role_str and not person_str and _looks_like_name(role_str):
        role_str, person_str = "", role_str
    return position_dative(role_str), name_dative(person_str)


def _company_phone(phone: str) -> str:
    """Рабочий телефон Берг-Хаус; добавочный номер сотрудника сохраняется («+7 (495) 287-42-95 доб. 105»)."""
    digits = re.sub(r"\D", "", phone or "")
    return phone.strip() if digits.startswith("74952874295") else COMPANY_PHONE


def executor_lines(db: Session, user_id: Optional[str]) -> tuple[str, str]:
    """Исполнитель: ФИО (из «Персонала», если учётная запись связана с сотрудником; иначе имя без пояснений в скобках),
    рабочий телефон Берг-Хаус (с добавочным, если он указан в контактах) и e-mail исполнителя."""
    u = db.get(User, user_id) if user_id else None
    if u is None:
        return "", ""
    emp = db.scalar(select(HrEmployee).where(HrEmployee.user_id == u.id))
    if emp is not None and (emp.last_name or "").strip():
        name = " ".join(x.strip() for x in (emp.last_name, emp.first_name, emp.middle_name) if (x or "").strip())
    else:
        name = re.sub(r"\s*\([^)]*\)", "", u.display_name or "").strip()
    phone = _company_phone((u.contacts or {}).get("work_phone") or "")
    return name, ", ".join(x for x in (f"Тел. {phone}", (u.email or "").strip()) if x)


def _grey(p) -> None:
    for r in p.runs:
        r.font.color.rgb = GREY


FAX_HEIGHT, FAX_MAX_W = Cm(2.05), Cm(4.9)          # размер факсимиле на письме (D-340: среднее между 1,5×3,8 и 2,6×6 см)
FAX_COLS = (Cm(6.75), Cm(5.0), Cm(4.75))             # должность | подпись | ФИО при факсимиле (в сумме = ширине строки шаблона)


def _set_col_widths(table, widths) -> None:
    from docx.oxml.ns import qn
    grid = table._tbl.tblGrid
    for col, w in zip(grid.findall(qn("w:gridCol")), widths):
        col.set(qn("w:w"), str(int(w / 635)))      # EMU → twips
    for row in table.rows:
        for cell, w in zip(row.cells, widths):
            cell.width = w


def _put_facsimile(table, image_path: str) -> None:
    """Факсимиле в строке подписи — между должностью и инициалами: высота 2,05 см, ширина не больше 4,9 см.
    Колонка подписи расширяется за счёт колонки должности, чтобы подпись не сжималась."""
    from PIL import Image
    with Image.open(image_path) as im:
        w, h = im.size
    height = FAX_HEIGHT
    width = int(height * w / h)
    if width > FAX_MAX_W:
        width, height = FAX_MAX_W, int(FAX_MAX_W * h / w)
    _set_col_widths(table, FAX_COLS)
    cells = table.rows[0].cells
    # The firm letterhead uses bottom-aligned cells for a handwritten signature.
    # An inline image increases the row height, so center all three cells only
    # for facsimile letters and remove asymmetric paragraph spacing.
    for cell in cells:
        cell.vertical_alignment = WD_CELL_VERTICAL_ALIGNMENT.CENTER
        for paragraph in cell.paragraphs:
            paragraph.paragraph_format.space_before = Pt(0)
            paragraph.paragraph_format.space_after = Pt(0)
    p = cells[1].paragraphs[0]
    _set_para(p, "")
    p.alignment = WD_ALIGN_PARAGRAPH.CENTER
    p.paragraph_format.line_spacing = 1
    run = p.runs[0] if p.runs else p.add_run()
    run.add_picture(image_path, width=width, height=height)


def build_letter_docx(db: Session, doc: OfficeDoc, dst_path: str, doc_dir: Optional[str] = None) -> str:
    """Формирует .docx письма на фирменном бланке из карточки OfficeDoc.
    Факсимиле (D-338) — только у подписанного факсимиле письма и только закреплённая при подписании копия из doc_dir."""
    word = Document(FILES[active(db)])

    # 1. Метаданные слева (дата, исходящий №, ссылка на входящий)
    t_meta = word.tables[0]
    c_left = t_meta.rows[0].cells[0]
    registered = bool((doc.number or "").strip())
    if registered:
        _set_para(c_left.paragraphs[0], _fmt_date(doc.reg_date or doc.signed_on or msk_today()))
        _set_para(c_left.paragraphs[1], f"Исх. № {doc.number}")
    else:   # до регистрации: без даты и номера, пометка «ПРОЕКТ»
        _set_para(c_left.paragraphs[0], PROJECT_MARK)
        _grey(c_left.paragraphs[0])
        _set_para(c_left.paragraphs[1], "Исх. № —")

    line = ref_line(db, doc)
    from .office import version_line   # D-339: «Взамен исх. № … от …» / «В дополнение к исх. № … от …»
    vline = version_line(db, doc)
    lines = [x for x in (line, vline) if x]
    if lines:
        p_ref = c_left.paragraphs[2]
        _set_para(p_ref, lines[0])
        if len(lines) > 1:
            new_p = copy.deepcopy(p_ref._element)
            p_ref._element.addnext(new_p)
            _set_para(Paragraph(new_p, p_ref._parent), lines[1])
    else:
        _remove_para(c_left.paragraphs[2])

    # 2. Блок адресата справа
    c_right = t_meta.rows[0].cells[2]
    role_str, person_str = (doc.to_position or "").strip(), (doc.to_name or "").strip()   # «кому», выверено в форме
    if not (role_str or person_str):
        role_str, person_str = letter_addressee(doc.contact or "")
    company_str = (doc.counterparty or "").strip()
    address_str = " ".join((doc.address or "").split())
    role_str = role_str[:1].upper() + role_str[1:]
    # оформление строки — по образцу бланка: должность (серым), организация (жирным), ФИО и адрес — обычным
    tpls = list(c_right.paragraphs)
    styled = [(x, tpls[min(i, len(tpls) - 1)]) for i, x in enumerate((role_str, company_str, person_str, address_str)) if x]
    anchor = tpls[0]
    for text, src in styled:
        new_p = copy.deepcopy(src._element)
        anchor._element.addprevious(new_p)
        _set_para(Paragraph(new_p, c_right), text)
    for old in tpls[1:] if styled else []:
        _remove_para(old)
    if styled:
        _remove_para(anchor)
    else:
        for old in tpls[1:]:
            _remove_para(old)
        _set_para(anchor, "")

    # 3. Тема, обращение, текст, приложение
    p_subject = next((p for p in word.paragraphs if p.style.name == "БХ Заголовок к тексту"), None)
    p_salut = next((p for p in word.paragraphs if p.style.name == "БХ Обращение"), None)
    body_paras = [p for p in word.paragraphs if p.style.name == "БХ Основной текст"]
    p_attach = next((p for p in word.paragraphs if p.style.name == "БХ Приложение"), None)
    exec_paras = [p for p in word.paragraphs if p.style.name == "БХ Исполнитель"]

    subj = (doc.subject or "").strip()
    if p_subject is not None:
        if subj:
            _set_para(p_subject, subj)
        else:
            _remove_para(p_subject)

    raw_body = (doc.body or "").strip()
    salutation, blocks = _split_body(raw_body)
    if p_salut is not None:
        if salutation:
            _set_para(p_salut, salutation)
        else:
            _remove_para(p_salut)

    farewell = take_farewell(blocks)   # прощание из текста — в шаблонную строку (её стиль и отступ перед подписью), без дубля
    if farewell:
        for p in [p for p in word.paragraphs if p.style.name == "БХ С уважением"][:1]:
            _set_para(p, farewell)

    if body_paras:
        ref = body_paras[0]
        for blk in blocks:
            _insert_para_before(ref, blk)
        for old_p in body_paras:
            _remove_para(old_p)

    # Приложение (если указано количество приложений в карточке; иначе убрать шаблонную строку при заполненном тексте)
    if p_attach is not None:
        if doc.attachments_count:
            _set_para(p_attach, f"Приложения: {doc.attachments_count}")
        else:
            _remove_para(p_attach)

    # 4. Подписант
    if doc.signer_id and len(word.tables) > 1:
        signer = db.get(OfficeSigner, doc.signer_id)
        if signer:
            t_sig = word.tables[1]
            _set_para(t_sig.rows[0].cells[0].paragraphs[0], (signer.position or "").strip() or "Руководитель")
            _set_para(t_sig.rows[0].cells[2].paragraphs[0], _short_fio(signer.full_name))
            image = frozen(doc_dir) if doc.sign_method == "facsimile" and doc.signed_on and doc.number else None
            if image:
                _put_facsimile(t_sig, image)

    # 5. Исполнитель внизу первой страницы — только если указан в письме (D-337); иначе блока нет
    name_str, contact_str = executor_lines(db, doc.letter_executor_id) if doc.letter_executor_id else ("", "")
    if name_str and len(exec_paras) >= 2:
        _set_para(exec_paras[0], f"Исп.: {name_str}")
        _set_para(exec_paras[1], contact_str)
        for p in exec_paras[2:]:
            _remove_para(p)
    else:
        for p in exec_paras:
            _remove_para(p)

    word.save(dst_path)
    return dst_path


def letter_filename(doc: OfficeDoc, ext: str = "docx") -> str:
    """Аккуратное имя файла для скачивания письма на бланке."""
    num = re.sub(r"[^\w.\-]+", "_", (doc.number or "черновик").strip())
    cp = re.sub(r"[^\wА-Яа-яЁё.\-]+", "_", (doc.counterparty or "").strip())[:36].strip("_")
    base = f"Письмо_{num}_{cp}" if cp else f"Письмо_{num}"
    return f"{base}.{ext}"


def docx_to_pdf(docx_path: str, out_dir: str, timeout: int = 60) -> str:
    """DOCX → PDF через LibreOffice (отдельный профиль, макросы выключены). Ошибка — RuntimeError."""
    import os
    import shutil
    import subprocess
    from pathlib import Path
    exe = shutil.which("soffice") or shutil.which("libreoffice")
    if not exe:
        raise RuntimeError("LibreOffice недоступен")
    profile = Path(out_dir) / "lo-profile"
    profile.mkdir(parents=True, exist_ok=True)
    try:
        subprocess.run([exe, "-env:UserInstallation=" + profile.as_uri(), "--headless", "--nologo", "--norestore", "--nodefault",
                        "--convert-to", "pdf", "--outdir", out_dir, docx_path],
                       cwd=out_dir, timeout=timeout, check=True, stdin=subprocess.DEVNULL, capture_output=True)
    except (subprocess.SubprocessError, OSError) as e:
        raise RuntimeError("Не удалось сформировать PDF") from e
    pdf = os.path.join(out_dir, os.path.splitext(os.path.basename(docx_path))[0] + ".pdf")
    if not os.path.isfile(pdf) or os.path.getsize(pdf) == 0:
        raise RuntimeError("Не удалось сформировать PDF")
    return pdf
