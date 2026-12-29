"""D-348: /api/finance/turnover — обороты по контрагентам. Доступ: ФД и ЗГД."""
from __future__ import annotations

from urllib.parse import quote

from fastapi import APIRouter, Depends, Query
from fastapi.responses import Response
from sqlalchemy.orm import Session

from ..core.auth import CurrentUser, get_current_user
from ..core.clock import today as msk_today
from ..core.download_audit import note
from ..db import get_db
from ..services.deal_service import audit
from ..services.finance import access, turnover, txview

router = APIRouter(prefix="/api/finance/turnover", tags=["finance"])
XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


@router.get("")
def turnover_list(f: txview.Filters = Depends(), db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """Контрагенты с приходом, расходом, числом операций и датой последней."""
    turnover.require_view(user)
    rows, hidden, catalog = txview.load(db, access.Visibility(db, user), f)
    out = turnover.listing(rows, hidden, f)
    out["catalog"] = [c for c in catalog.values() if not c.get("archived")]
    db.commit()   # справочник статей мог появиться при первом обращении
    return out


@router.get("/detail")
def turnover_detail(f: txview.Filters = Depends(), db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """Итоги и разрезы по выбранным контрагентам (cp_key через «|») или по всем."""
    turnover.require_view(user)
    vis = access.Visibility(db, user)
    rows, hidden, catalog = txview.load(db, vis, f)
    out = turnover.detail(db, vis, rows, hidden, catalog, f)
    db.commit()
    return out


@router.get("/operations")
def turnover_operations(f: txview.Filters = Depends(), limit: int = Query(100, ge=1, le=500), offset: int = Query(0, ge=0),
                        db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    turnover.require_view(user)
    rows, _, catalog = txview.load(db, access.Visibility(db, user), f)
    bal = turnover.running(rows)
    items = txview.dtos(db, rows[offset:offset + limit], catalog)
    for x in items:
        x["balance"] = bal[x["id"]]
    db.commit()
    return {"total": len(rows), "items": items}


@router.get("/export")
def turnover_export(f: txview.Filters = Depends(), db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    turnover.require_view(user)
    vis = access.Visibility(db, user)
    rows, hidden, catalog = txview.load(db, vis, f)
    data = turnover.workbook(db, vis, user, rows, hidden, catalog, f)
    filters = {k: v for k, v in f.as_dict().items() if k not in ("search", "cp_key")}   # имена и ИНН в журнал не пишем
    if f.cp_keys:
        filters["counterparties"] = len(f.cp_keys)
    note(entity_type="finance_transactions", row_count=len(rows), filters=filters)
    audit(db, user.id, None, "finance_export", "turnover", "export", after={"kind": "turnover", "rows": len(rows), "filters": filters})
    db.commit()
    return Response(data, media_type=XLSX, headers={"Content-Disposition": f"attachment; filename*=UTF-8''{quote(f'Обороты_{msk_today().isoformat()}.xlsx')}"})
