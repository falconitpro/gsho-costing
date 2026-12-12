"""D-317 (этап 5б): опросник заводу по всем позициям и решения по отклонениям ответа завода от ТЗ."""
from __future__ import annotations

import os
import tempfile
import zipfile
from datetime import datetime, timezone
from typing import Any, Optional

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..core.auth import CurrentUser, get_current_user
from ..db import get_db
from ..models import Factory, FactoryOffer, PositionTechParam
from ..services import deviations as dv
from ..services.legal_remarks import kp_warnings as kp_remarks   # D-318: в окне отправки КП — и критичные замечания юриста
from ..services import tech_params_service as tps
from ..services.deal_service import audit
from .common import get_deal_or_404
from .tech_params import _can_edit, _pos

router = APIRouter(prefix="/api/deals", tags=["deviations"])


def _editable(user: CurrentUser, deal) -> bool:
    try:
        _can_edit(user, deal)
        return True
    except HTTPException:
        return False


@router.get("/{deal_id}/deviations")
def list_deviations(deal_id: str, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    deal = get_deal_or_404(db, deal_id, user)
    items = dv.items(deal)
    return {"items": items, "pending": sum(1 for x in items if x["pending"]), "decisions": dv.DECISIONS,
            "can_edit": _editable(user, deal), "warnings": dv.kp_warnings(deal) + kp_remarks(db, deal)}


class DecisionIn(BaseModel):
    decision: str = ""            # agreed | alternative | local_ru | cannot | "" (снять решение)
    comment: str = ""
    option: Optional[dict[str, Any]] = None   # для local_ru: {name, supplier, cost, currency}


@router.post("/{deal_id}/deviations/{row_id}")
def decide(deal_id: str, row_id: str, body: DecisionIn, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    deal = get_deal_or_404(db, deal_id, user)
    _can_edit(user, deal)
    row = db.get(PositionTechParam, row_id)
    if row is None:
        raise HTTPException(404, "Строка не найдена")
    pos = _pos(db, deal, row.position_id)
    res = dv.decide(db, deal, pos, row, body.decision, body.comment, user.id, user.display_name or user.email, body.option)
    audit(db, user.id, deal.id, "deviation", row.id, "decision", before=res["before"], after=res["after"])
    db.commit()
    db.refresh(deal)
    return next((x for x in dv.items(deal) if x["row_id"] == row.id), {"row_id": row.id, "decision": ""})


def _questionnaire_files(db, deal, user, factory_id: str, action: str):
    if not user.can("tech_params"):
        raise HTTPException(403)
    f = db.get(Factory, factory_id)
    if f is None:
        raise HTTPException(404, "Завод не найден")
    from ..services.suppliers import require_approved
    require_approved(f, action)
    positions = [p for p in deal.positions if p.tech_param_rows]
    if not positions:
        raise HTTPException(422, "В позициях нет таблицы характеристик — сначала подтвердите запрос клиента или заполните позиции")
    paths = [(tps.build_request_xlsx(db, p, f, deal.number, user.id)[0], p) for p in positions]
    return f, positions, paths


@router.get("/{deal_id}/questionnaire")
def questionnaire(deal_id: str, factory_id: str, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """Опросник одному заводу по всем позициям сделки: двуязычный Excel на позицию (требования заказчика из ТЗ, строки
    «реализуется в России» не идут заводу), одна позиция — файл, несколько — ZIP."""
    deal = get_deal_or_404(db, deal_id, user)
    f, positions, paths = _questionnaire_files(db, deal, user, factory_id, "сформировать ему опросник")
    audit(db, user.id, deal.id, "questionnaire", f.id, "exported", after={"positions": [p.id for p in positions]})
    db.commit()
    if len(paths) == 1:
        return FileResponse(paths[0][0], filename=os.path.basename(paths[0][0]))
    dst = os.path.join(tempfile.mkdtemp(), f"{deal.number}_опросник_{(f.short_name or f.name)[:30]}.zip".replace("/", "_"))
    with zipfile.ZipFile(dst, "w", zipfile.ZIP_DEFLATED) as z:
        for i, (path, p) in enumerate(paths, 1):
            base, ext = os.path.splitext(os.path.basename(path))
            z.write(path, f"{i:02d}_{base}{ext}".replace("/", "_"))
    return FileResponse(dst, filename=os.path.basename(dst))


def factory_emails(f) -> list[str]:
    """Контакты завода по направлению «Заявки и КП»; если таких нет — все контакты с почтой (как в запросе по позиции)."""
    contacts = f.contacts or []
    rfq = [c for c in contacts if "rfq" in (c.get("roles") or [])]
    return list(dict.fromkeys(c.get("email") for c in (rfq or contacts) if c.get("email")))


@router.get("/{deal_id}/questionnaire/recipients")
def questionnaire_recipients(deal_id: str, factory_id: str, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    from .. import adapters
    get_deal_or_404(db, deal_id, user)
    f = db.get(Factory, factory_id)
    if f is None:
        raise HTTPException(404, "Завод не найден")
    return {"to": factory_emails(f), "mail_live": adapters.live("mail")}


class SendIn(BaseModel):
    factory_id: str
    to: list[str] = []          # пусто — контакты завода
    cc: list[str] = []
    note: str = ""              # текст от менеджера в начале письма


@router.post("/{deal_id}/questionnaire/send")
def questionnaire_send(deal_id: str, body: SendIn, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """D-319: отправка опросника заводу письмом через подключённую почту (Microsoft 365): одно письмо, файл на каждую позицию.
    Письмо уходит из ящика сотрудника (если домен разрешён) или из общего ящика; копия файлов — в папку 01 сделки, запись в ленте,
    по каждой позиции — ответ-кандидат завода «ждём ответа». Почта не подключена или у завода нет адреса — ничего не отмечается."""
    import html
    from .. import adapters
    from ..adapters.mail import MailNotAllowed, OutgoingMail
    from ..services.letterhead import branded
    from ..models import Attachment, FeedEntry
    from ..services.deal_service import ensure_folders
    deal = get_deal_or_404(db, deal_id, user)
    _can_edit(user, deal)
    f, positions, paths = _questionnaire_files(db, deal, user, body.factory_id, "отправить ему опросник")
    to = [a.strip() for a in (body.to or factory_emails(f)) if a and "@" in a]
    if not to:
        raise HTTPException(422, "В карточке завода нет e-mail: добавьте контакт или укажите адрес")
    if not adapters.live("mail"):
        raise HTTPException(422, "Почта системы не подключена — скачайте опросник и отправьте вручную")
    names = "".join(f"<li>{html.escape(p.designation or p.model or '')} × {p.qty}</li>" for p in positions)
    note = f"<p>{html.escape(body.note).replace(chr(10), '<br>')}</p>" if body.note.strip() else ""
    subject = f"Опросник по техническим требованиям / 技术要求问卷 — {deal.number}"
    html_body = (f"{note}<p>Просим заполнить приложенные опросники по позициям и ответить на это письмо. "
                 f"请填写附件中的问卷并回复此邮件。</p><ol>{names}</ol><p>Сделка / 项目: {html.escape(deal.number)}</p>"
                 f"<p>{html.escape(user.display_name or '')}<br>ООО «БЕРГ-ХАУС»</p>")
    try:
        msg_id = adapters.mail().send(OutgoingMail(to=to, cc=[a for a in body.cc if a], subject=subject, body_html=branded(db, html_body, deal.seller_entity_id),
                                                   attachments=[p for p, _ in paths], sender=user.email or "", box="supply", actor=user.id,
                                                   deal_id=deal.id, ref=f"questionnaire:{f.id}"))
    except MailNotAllowed as e:
        raise HTTPException(403, f"Письмо не отправлено: {e}")
    except Exception as e:
        raise HTTPException(502, f"Письмо не отправлено: {e}")
    now = datetime.now(timezone.utc)
    try:
        ensure_folders(db, deal)
        st = adapters.storage()
        for path, p in paths:
            stored = st.upload(path, deal.storage_folder, "01_rfq", os.path.basename(path))
            db.add(Attachment(deal_id=deal.id, folder="01_rfq", entity="position", entity_id=p.id, file_name=os.path.basename(path),
                              storage_path=stored.path, storage_url=stored.url, sha256=stored.sha256, size=stored.size, uploaded_by=user.id))
    except Exception:
        pass   # письмо ушло; копия файла — не повод показывать ошибку
    offers = []
    for _, p in paths:
        offer = db.scalar(select(FactoryOffer).where(FactoryOffer.deal_id == deal.id, FactoryOffer.factory_id == f.id, FactoryOffer.source_position_id == p.id,
                                                     FactoryOffer.mirror_of_id.is_(None), FactoryOffer.end_supplier_id.is_(None)))
        if offer is None:
            offer = FactoryOffer(deal_id=deal.id, source_position_id=p.id, factory_id=f.id, model=p.model if f.id == p.factory_id else "", currency=p.currency)
            db.add(offer)
        offer.request_sent_at = now
        db.flush()
        offers.append(offer.id)
    db.add(FeedEntry(deal_id=deal.id, kind="mail_out", direction="out", counterparty=f.name, subject=subject,
                     body=f"Опросник по {len(paths)} поз. Кому: {', '.join(to)}" + (f"; копия: {', '.join(body.cc)}" if body.cc else ""), user_id=user.id))
    audit(db, user.id, deal.id, "questionnaire", f.id, "sent", after={"positions": [p.id for _, p in paths], "to": to, "cc": body.cc, "message_id": msg_id})
    db.commit()
    return {"sent": True, "to": to, "files": len(paths), "offers": offers, "message_id": msg_id}
