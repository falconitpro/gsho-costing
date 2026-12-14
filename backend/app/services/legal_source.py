"""D-233: договор заказчика в PDF или сканом — текст для юридического анализа.

Исходник не меняется. Из PDF с текстом берётся текстовый слой; из скана или фото — распознавание мультимодальной моделью
(задача «Распознавание сканов договоров», только российские провайдеры). Строки PDF склеиваются в абзацы по пунктам договора
(«4.2. …»), и получается DOCX «Текст договора из …», с которым работают правила, ИИ-анализ и рабочая копия, как с обычным DOCX.
Рабочая копия из распознанного текста помечается: сверить с оригиналом.
"""
from __future__ import annotations

import os
import re
from typing import Callable, Optional

from .legal_rules import CLAUSE_RE

SOURCE_EXT = (".doc", ".docx", ".pdf", ".jpg", ".jpeg", ".png", ".tif", ".tiff", ".webp")
END = re.compile(r"[.;:!?»)]\s*$")


def is_source(name: str) -> bool:
    return (name or "").lower().endswith(SOURCE_EXT)


def needs_conversion(name: str) -> bool:
    return not (name or "").lower().endswith(".docx")


def reflow(text: str) -> list[str]:
    """Строки PDF/распознавания → абзацы: новый абзац с номера пункта, заголовка или после законченной фразы."""
    out: list[str] = []
    for raw in (text or "").splitlines():
        t = re.sub(r"\s+", " ", raw).strip()
        if not t or re.fullmatch(r"(стр\.?|страница)?\s*\d{1,3}(\s*(из|/)\s*\d{1,3})?", t, re.I):   # пустые строки и номера страниц
            continue
        head = bool(CLAUSE_RE.match(t)) or (t.isupper() and len(t) < 90)
        if not out or head or END.search(out[-1]) or out[-1].isupper():
            out.append(t)
        elif out[-1].endswith("-") and len(out[-1]) > 1 and out[-1][-2].isalpha():
            out[-1] = out[-1][:-1] + t                    # перенос слова
        else:
            out[-1] = f"{out[-1]} {t}"
    return out


def to_docx(path: str, out_path: str, ocr: Optional[Callable[[list[tuple[str, bytes]]], str]] = None) -> dict:
    """Текст договора из PDF/скана → DOCX. ocr(images) -> text вызывается, только если текстового слоя нет.
    Возвращает {"path", "method": "text"|"ocr", "pages", "paragraphs"}."""
    from docx import Document
    from .contract_recognize import file_text, page_images, OCR_MAX_PAGES
    if str(path).lower().endswith(".doc"):
        from .legacy_word import convert
        from pathlib import Path
        from io import BytesIO
        data = convert(path)
        doc = Document(BytesIO(data))
        if not (any(p.text.strip() for p in doc.paragraphs) or doc.tables):
            raise ValueError("В DOC нет текста. Загрузите скан отдельно.")
        Path(out_path).write_bytes(data)
        return {"path": out_path, "method": "word", "pages": 0, "paragraphs": len(doc.paragraphs)}
    text, method, pages = file_text(path), "text", 0
    if len(text.strip()) < 200:
        imgs = page_images(path, OCR_MAX_PAGES)
        if not imgs:
            raise ValueError("Файл не читается: нужен DOCX, PDF или изображение")
        if ocr is None:
            raise ValueError("Это скан — для распознавания нужен ИИ («Настройки → ИИ»)")
        text, method, pages = ocr(imgs), "ocr", len(imgs)
    paras = reflow(text)
    if sum(len(p) for p in paras) < 200:
        raise ValueError("Текст договора не распознан")
    d = Document()
    d.add_paragraph(f"ТЕКСТ ДОГОВОРА ИЗ ФАЙЛА «{os.path.basename(path)}» — "
                    + ("распознан со скана ИИ, сверить с оригиналом" if method == "ocr" else "извлечён из PDF, сверить с оригиналом"))
    for p in paras:
        d.add_paragraph(p)
    d.save(out_path)
    return {"path": out_path, "method": method, "pages": pages, "paragraphs": len(paras)}


def ocr_with(llm) -> Callable[[list[tuple[str, bytes]]], str]:
    def run(imgs: list[tuple[str, bytes]]) -> str:
        parts = []
        for i in range(0, len(imgs), 3):
            r = llm.vision("Это страницы договора (скан). Перепиши текст дословно, сохраняя нумерацию пунктов (1.1., 4.2.3.), суммы, даты и реквизиты. "
                           "Каждый пункт — с новой строки. Нечитаемое — [неразборчиво]. Выведи только текст.", imgs[i:i + 3])
            parts.append(r.text or "")
        return "\n".join(parts)
    return run
