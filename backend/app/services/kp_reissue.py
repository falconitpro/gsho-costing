"""Перевыпуск: файлы группируются отдельно от коммерческих редакций и истории отправок."""
from hashlib import sha256
from pathlib import Path
from uuid import uuid4
from zipfile import ZipFile

from fastapi import HTTPException
from sqlalchemy import select

from .. import adapters
from ..models import Attachment
from .deal_service import ensure_folders


def history(db, deal):
    rows = db.scalars(select(Attachment).where(
        Attachment.deal_id == deal.id, Attachment.entity == "kp_reissue", Attachment.folder == "05_kp"
    ).order_by(Attachment.uploaded_at.desc(), Attachment.entity_id.desc()))
    groups = {}
    for row in rows:
        entry = groups.setdefault(row.entity_id, {"id": row.entity_id, "at": row.uploaded_at, "source": row.comment})
        entry[row.category] = "/api/files/" + row.storage_path
    return list(groups.values())


def fingerprint(path, *context):
    # ZIP timestamps vary per render. Compare the actual document, including pictures and headers.
    digest = sha256(repr(context).encode())
    with ZipFile(path) as z:
        for name in sorted(z.namelist()):
            digest.update(name.encode())
            digest.update(sha256(z.read(name)).digest())
    return digest.hexdigest()


def original(target, directory):
    if not target.kp_path:
        raise HTTPException(409, "Нет исходного файла КП. Сначала сформируйте КП.")
    try:
        path = adapters.storage().download(target.kp_path, str(Path(directory) / "original.docx"))
        digest = sha256(Path(path).read_bytes()).hexdigest()
    except Exception as exc:
        raise HTTPException(409, "Не удалось получить прежний файл. Перевыпуск отменён.") from exc
    known = (target.client_offer or {}).get("sha256")
    if known and digest != known:
        raise HTTPException(409, "Прежний файл не совпадает с сохранённой версией КП.")
    return path, digest


def save_files(db, deal, user, source, old, new, pdf):
    ensure_folders(db, deal)
    group = str(uuid4())
    saved = {}
    for category, path, suffix in (("old", old, "до_перевыпуска.docx"), ("word", new, "новый.docx"), ("pdf", pdf, "новый.pdf")):
        name = f"{deal.number}_КП_{group}_{suffix}"
        file = adapters.storage().upload(path, deal.storage_folder, "05_kp", name)
        if file.sha256 != sha256(Path(path).read_bytes()).hexdigest():
            raise HTTPException(409, "Не удалось проверить копию КП. Исходное КП сохранено.")
        db.add(Attachment(deal_id=deal.id, folder="05_kp", entity="kp_reissue", entity_id=group,
                          category=category, comment=source, file_name=name, storage_path=file.path,
                          storage_url=file.url, sha256=file.sha256, size=file.size, uploaded_by=user.id,
                          scan_status="generated"))
        saved[category] = file
    return group, saved
