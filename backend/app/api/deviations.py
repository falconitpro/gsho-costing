"""D-317 (этап 5б): опросник заводу по всем позициям и решения по отклонениям ответа завода от ТЗ."""
from __future__ import annotations

import os
import tempfile
import zipfile
from typing import Any, Optional

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel
from sqlalchemy.orm import Session

from ..core.auth import CurrentUser, get_current_user
from ..db import get_db
from ..models import Factory, PositionTechParam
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


@router.get("/{deal_id}/questionnaire")
def questionnaire(deal_id: str, factory_id: str, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """Опросник одному заводу по всем позициям сделки: двуязычный Excel на позицию (требования заказчика из ТЗ, строки
    «реализуется в России» не идут заводу), одна позиция — файл, несколько — ZIP. Отправка письмом — следующим шагом."""
    deal = get_deal_or_404(db, deal_id, user)
    if not user.can("tech_params"):
        raise HTTPException(403)
    f = db.get(Factory, factory_id)
    if f is None:
        raise HTTPException(404, "Завод не найден")
    from ..services.suppliers import require_approved
    require_approved(f, "сформировать ему опросник")
    positions = [p for p in deal.positions if p.tech_param_rows]
    if not positions:
        raise HTTPException(422, "В позициях нет таблицы характеристик — сначала подтвердите запрос клиента или заполните позиции")
    paths = []
    for p in positions:
        path, _ = tps.build_request_xlsx(db, p, f, deal.number, user.id)
        paths.append((path, p))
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
