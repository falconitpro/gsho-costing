"""Генерация официальных писем Канцелярии на фирменном бланке ООО «Берг-Хаус» (Концепция 3)."""
from __future__ import annotations

import copy
import os
import re
from datetime import date
from typing import Optional

from docx import Document
from sqlalchemy.orm import Session

from ..core.clock import today as msk_today
from ..models import OfficeDoc, OfficeSigner, User

TEMPLATE_PATH = os.path.join(os.path.dirname(os.path.dirname(__file__)), "templates", "letter_template.docx")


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
    # Оставить только первый w:r (сохранив его rPr), остальным runs очистить текст
    w_ns = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
    runs = new_p.findall(f"{w_ns}r")
    if runs:
        for r in runs[1:]:
            new_p.remove(r)
        t_el = runs[0].find(f"{w_ns}t")
        if t_el is not None:
            t_el.text = text
            t_el.set("{http://www.w3.org/XML/1998/namespace}space", "preserve")
    ref_para._element.addprevious(new_p)


def _split_body(raw: str) -> tuple[Optional[str], list[str]]:
    """Извлекает обращение (если первая строка начинается с «Уважаем...») и список абзацев тела письма."""
    text = (raw or "").replace("\r\n", "\n").strip()
    if not text:
        return None, []
    # Если есть пустые строки — делим по двойному переводу; иначе по одиночным
    blocks = [b.strip() for b in re.split(r"\n\s*\n", text) if b.strip()]
    if len(blocks) == 1 and "\n" in blocks[0]:
        blocks = [line.strip() for line in blocks[0].split("\n") if line.strip()]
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


def build_letter_docx(db: Session, doc: OfficeDoc, dst_path: str) -> str:
    """Формирует .docx письма на фирменном бланке Концепции 3 из карточки OfficeDoc."""
    word = Document(TEMPLATE_PATH)

    # 1. Метаданные слева (дата, исходящий №, ссылка на входящий)
    t_meta = word.tables[0]
    c_left = t_meta.rows[0].cells[0]
    dt_str = _fmt_date(doc.reg_date or doc.signed_on or msk_today())
    _set_para(c_left.paragraphs[0], dt_str)
    num_str = f"Исх. № {doc.number}" if (doc.number or "").strip() else "Исх. № [номер]"
    _set_para(c_left.paragraphs[1], num_str)

    reply_line = ""
    if doc.reply_to_id:
        parent = db.get(OfficeDoc, doc.reply_to_id)
        if parent:
            p_num = (parent.sender_number or parent.number or "").strip()
            p_dt = _fmt_date(parent.sender_date or parent.reg_date)
            if p_num and p_dt:
                reply_line = f"На № {p_num} от {p_dt}"
            elif p_num:
                reply_line = f"На № {p_num}"
    if reply_line:
        _set_para(c_left.paragraphs[2], reply_line)
    else:
        _remove_para(c_left.paragraphs[2])

    # 2. Блок адресата справа
    c_right = t_meta.rows[0].cells[2]
    role_str, person_str = _split_contact(doc.contact or "")
    company_str = (doc.counterparty or "").strip()
    if role_str or company_str or person_str:
        if role_str:
            _set_para(c_right.paragraphs[0], role_str)
        else:
            _set_para(c_right.paragraphs[0], "")
        _set_para(c_right.paragraphs[1], company_str)
        if person_str:
            _set_para(c_right.paragraphs[2], person_str)
        else:
            _remove_para(c_right.paragraphs[2])
        if not role_str and len(c_right.paragraphs) > 1:
            _remove_para(c_right.paragraphs[0])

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

    raw_body = (doc.body or "").strip() or (doc.summary or "").strip()
    salutation, blocks = _split_body(raw_body)
    if p_salut is not None:
        if salutation:
            _set_para(p_salut, salutation)
        elif raw_body:
            _remove_para(p_salut)

    if body_paras and blocks:
        ref = body_paras[0]
        for blk in blocks:
            _insert_para_before(ref, blk)
        for old_p in body_paras:
            _remove_para(old_p)

    # Приложение (если указано количество приложений в карточке; иначе убрать шаблонную строку при заполненном тексте)
    if p_attach is not None:
        if doc.attachments_count:
            _set_para(p_attach, f"Приложение: на {doc.attachments_count} л. в 1 экз.")
        elif raw_body:
            _remove_para(p_attach)

    # 4. Подписант
    if doc.signer_id and len(word.tables) > 1:
        signer = db.get(OfficeSigner, doc.signer_id)
        if signer:
            t_sig = word.tables[1]
            _set_para(t_sig.rows[0].cells[0].paragraphs[0], (signer.position or "").strip() or "Руководитель")
            _set_para(t_sig.rows[0].cells[2].paragraphs[0], _short_fio(signer.full_name))

    # 5. Исполнитель (внизу первой страницы)
    exec_user_id = doc.executor_id or doc.created_by
    if exec_user_id and len(exec_paras) >= 2:
        u = db.get(User, exec_user_id)
        if u:
            name_str = (u.full_name or "").strip()
            contact_parts = [x for x in [getattr(u, "phone", None), getattr(u, "email", None)] if x]
            if name_str:
                _set_para(exec_paras[0], name_str)
            if contact_parts:
                _set_para(exec_paras[1], ", ".join(contact_parts))
            else:
                _set_para(exec_paras[1], "mail@berg-haus.com")

    word.save(dst_path)
    return dst_path


def letter_filename(doc: OfficeDoc) -> str:
    """Аккуратное имя файла для скачивания письма на бланке."""
    num = re.sub(r"[^\w.\-]+", "_", (doc.number or "черновик").strip())
    cp = re.sub(r"[^\wА-Яа-яЁё.\-]+", "_", (doc.counterparty or "").strip())[:36].strip("_")
    base = f"Письмо_{num}_{cp}" if cp else f"Письмо_{num}"
    return f"{base}.docx"
