"""Фирменный бланк деловой переписки."""
from functools import lru_cache
from pathlib import Path
from zipfile import ZipFile
from typing import Literal

from sqlalchemy import select

from ..models import LegalEntity, RateSetting
from .settings_service import set_value

Variant = Literal["main", "backup"]
KEY = "office.letterhead"
ROOT = Path(__file__).resolve().parents[1] / "templates"
FILES = {"main": ROOT / "letter_template.docx", "backup": ROOT / "letter_backup.docx"}


def active(db):
    value = db.scalar(select(RateSetting.value).where(
        RateSetting.key == KEY, RateSetting.valid_to.is_(None)
    ).order_by(RateSetting.valid_from.desc()).limit(1))
    return "backup" if value == "backup" else "main"


def change(db, variant: Variant, actor):
    db.scalar(select(LegalEntity).where(LegalEntity.code == "ru").with_for_update())
    if active(db) != variant:
        set_value(db, KEY, variant, actor, "Бланк исходящих писем")
    db.commit()


def is_ru(db, entity_id):
    return bool(entity_id and db.scalar(select(LegalEntity.code).where(LegalEntity.id == entity_id)) == "ru")


@lru_cache(maxsize=1)
def logo():
    with ZipFile(FILES["main"]) as archive:
        return archive.read(next(n for n in archive.namelist() if n.startswith("word/media/") and n.endswith(".png")))


def branded(db, content, entity_id=None):
    if entity_id and not is_ru(db, entity_id):
        return content
    main = active(db) == "main"
    contacts = ('<div style="font:12px/1.6 Arial,sans-serif;color:#425363">'
                'ул. Ленинградская, влд. 39, стр. 6, г. Химки, Московская обл., 141402<br>'
                'Тел. +7 (495) 287-42-95 · mail@berg-haus.com · www.berg-haus.com</div>')
    font = "Georgia,serif" if main else "Arial,sans-serif"
    return ('<div style="max-width:720px;font:15px/1.5 Arial,sans-serif;color:#222">'
            '<div style="padding:12px 0;border-bottom:1px solid #b52632;text-align:center">'
            '<img src="cid:letterhead@berg-haus.com" alt="" width="92" height="48" align="left">'
            f'<strong style="font: bold 21px {font}">ООО «Берг-Хаус»</strong>'
            f'{contacts if main else ""}<div style="clear:both"></div></div>{content}'
            f'{"" if main else contacts}</div>')
