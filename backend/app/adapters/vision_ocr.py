"""D-237: Yandex Vision OCR — специализированное распознавание текста на сканах и фото (данные в РФ).

API: POST https://ocr.api.cloud.yandex.net/ocr/v1/recognizeText, заголовки «Authorization: Api-Key …» и «x-folder-id».
Ключ: YANDEX_VISION_API_KEY (сервисный аккаунт с ролью ai.vision.user, область ключа yc.ai.vision.execute) или,
если его нет, общий LLM_YANDEX_API_KEY, когда у него есть эта область. «x-data-logging-enabled: false» — Яндекс не сохраняет
запросы для улучшения сервиса (в сканах бывают личные данные). Ограничения: JPEG/PNG/PDF, до 10 МБ и 20 Мп на изображение.
"""
from __future__ import annotations

import base64
import os
from typing import Optional

import httpx

URL = "https://ocr.api.cloud.yandex.net/ocr/v1/recognizeText"
MODELS = ("page", "page-column-sort", "table", "handwritten")


class VisionOcrError(RuntimeError):
    pass


def key() -> str:
    return os.environ.get("YANDEX_VISION_API_KEY") or os.environ.get("LLM_YANDEX_API_KEY") or ""


def configured() -> bool:
    return bool(key() and os.environ.get("YANDEX_FOLDER_ID"))


def _text(result: dict) -> str:
    ta = (result or {}).get("textAnnotation") or {}
    if ta.get("fullText"):
        return ta["fullText"]
    lines = []
    for b in ta.get("blocks") or []:
        for ln in b.get("lines") or []:
            if ln.get("text"):
                lines.append(ln["text"])
    return "\n".join(lines)


def recognize(content: bytes, mime: str = "image/jpeg", model: str = "page", langs: Optional[list[str]] = None, timeout: float = 60.0) -> str:
    """Текст одной страницы (изображение или одностраничный PDF)."""
    if not configured():
        raise VisionOcrError("Vision OCR не подключён: нужен ключ с областью yc.ai.vision.execute и YANDEX_FOLDER_ID")
    mt = {"image/jpeg": "JPEG", "image/jpg": "JPEG", "image/png": "PNG", "application/pdf": "PDF"}.get(mime.lower(), "JPEG")
    body = {"mimeType": mt, "languageCodes": langs or ["ru", "en"], "model": model if model in MODELS else "page",
            "content": base64.b64encode(content).decode()}
    r = httpx.post(URL, json=body, timeout=timeout,
                   headers={"Authorization": f"Api-Key {key()}", "x-folder-id": os.environ.get("YANDEX_FOLDER_ID", ""),
                            "x-data-logging-enabled": "false"})
    if r.status_code != 200:
        hint = {401: "ключ не принят", 403: "у сервисного аккаунта нет роли ai.vision.user или у ключа нет области yc.ai.vision.execute",
                429: "превышена квота Vision OCR"}.get(r.status_code, "")
        raise VisionOcrError(f"Vision OCR: HTTP {r.status_code} — {(r.text or '')[:200]}" + (f". Что проверить: {hint}" if hint else ""))
    try:
        data = r.json()
    except ValueError as e:
        raise VisionOcrError("Vision OCR: ответ не JSON") from e
    return _text(data.get("result") or data).strip()
