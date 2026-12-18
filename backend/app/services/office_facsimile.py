"""D-338: факсимиле подписанта — проверка и хранение изображения, закрепление в подписанном письме.

Изображение хранится у сервера (не в базе и не в открытом доступе): <storage>/_office_signers/<id>/facsimile.png.
При загрузке файл пересохраняется как PNG без метаданных; белый фон скана становится прозрачным, поля обрезаются.
При подписании копия кладётся в папку письма — замена факсимиле в справочнике подписанное письмо не меняет.
"""
from __future__ import annotations

import hashlib
import os
import shutil
from io import BytesIO
from typing import Optional

from ..core.config import get_settings

MAX_BYTES = 1024 * 1024
MIN_SIDE, MAX_SIDE = 60, 4000
FROZEN = "facsimile.png"   # имя закреплённой копии в папке письма (в список файлов письма не входит)


class FacsimileError(ValueError):
    pass


def signer_path(signer_id: str) -> str:
    return os.path.join(get_settings().storage_local_root, "_office_signers", signer_id, "facsimile.png")


def normalize(raw: bytes) -> tuple[bytes, int, int]:
    """PNG или JPEG → прозрачный PNG без метаданных, обрезанный по подписи. Ошибка — FacsimileError с текстом для человека."""
    from PIL import Image, UnidentifiedImageError
    if not raw:
        raise FacsimileError("Файл пустой")
    if len(raw) > MAX_BYTES:
        raise FacsimileError("Факсимиле — не больше 1 МБ")
    try:
        img = Image.open(BytesIO(raw))
        fmt = img.format
        img.load()
    except (UnidentifiedImageError, OSError, Image.DecompressionBombError):
        raise FacsimileError("Нужно изображение PNG или JPEG")
    if fmt not in ("PNG", "JPEG"):
        raise FacsimileError("Нужно изображение PNG или JPEG")
    if min(img.size) < MIN_SIDE or max(img.size) > MAX_SIDE:
        raise FacsimileError(f"Размер изображения — от {MIN_SIDE} до {MAX_SIDE} точек по стороне")
    img = img.convert("RGBA")
    alpha = img.getchannel("A")
    if alpha.getextrema()[0] == 255:   # без прозрачности (скан, JPEG) — светлый фон убираем, край штриха мягкий
        lum = img.convert("L")
        img.putalpha(lum.point(lambda v: 0 if v >= 225 else 255 if v < 170 else int(255 * (225 - v) / 55)))
    box = img.getchannel("A").getbbox()
    if box is None:
        raise FacsimileError("На изображении не найдена подпись")
    img = img.crop(box)
    if min(img.size) < 20:
        raise FacsimileError("Подпись на изображении слишком мелкая")
    out = BytesIO()
    img.save(out, format="PNG", optimize=True)
    return out.getvalue(), img.size[0], img.size[1]


def store(signer_id: str, png: bytes) -> str:
    path = signer_path(signer_id)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "wb") as f:
        f.write(png)
    os.replace(tmp, path)
    return hashlib.sha256(png).hexdigest()


def remove(signer_id: str) -> None:
    path = signer_path(signer_id)
    if os.path.exists(path):
        os.unlink(path)


def freeze(signer_id: str, doc_dir: str) -> str:
    """Копия факсимиле в папку письма в момент подписания."""
    src = signer_path(signer_id)
    if not os.path.isfile(src):
        raise FacsimileError("У подписанта не загружено факсимиле")
    dst = os.path.join(doc_dir, FROZEN)
    shutil.copyfile(src, dst)
    return dst


def frozen(doc_dir: Optional[str]) -> Optional[str]:
    if not doc_dir:
        return None
    p = os.path.join(doc_dir, FROZEN)
    return p if os.path.isfile(p) else None
