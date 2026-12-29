"""D-349: /api/finance/reports — финансовые отчёты за период и пакет Excel/PDF. Доступ: ФД и ЗГД."""
from __future__ import annotations

from datetime import date
from urllib.parse import quote

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import Response
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..core.auth import CurrentUser, get_current_user
from ..core.download_audit import note
from ..db import get_db
from ..models import FinanceReportIssue
from ..services.deal_service import audit
from ..services.finance import access, reports, turnover

router = APIRouter(prefix="/api/finance/reports", tags=["finance"])
MIME = {"xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", "pdf": "application/pdf"}


def _archive(db: Session, user: CurrentUser):
    from ..services.finance.report_issues import can_access
    turnover.require_view(user)
    if not can_access(db, user):
        raise HTTPException(403, "Архив доступен только постоянным получателям с полными правами на отчёты")
    return select(FinanceReportIssue).where(FinanceReportIssue.user_id == user.id)


@router.get("/issues")
def issues(db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """Только метаданные личных выпусков, без двоичных файлов."""
    t = FinanceReportIssue
    rows = db.scalars(_archive(db, user).order_by(t.date_to.desc(), t.date_from.desc()))
    return [{"id": x.id, "title": reports.title_of(x.date_from, x.date_to), "kind": x.period_kind,
             "date_from": x.date_from, "date_to": x.date_to, "status": x.status,
             "generated_at": x.generated_at, "warnings": x.warnings} for x in rows]


@router.get("/issues/{issue_id}/download")
def download_issue(issue_id: str, format: str = Query(pattern="^(xlsx|pdf)$"),
                   db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    t = FinanceReportIssue
    x = db.scalar(_archive(db, user).where(t.id == issue_id, t.status == "ready"))
    if x is None:
        raise HTTPException(404, "Выпуск не найден")
    data = x.xlsx if format == "xlsx" else x.pdf
    name = quote(f"Финансы_{x.date_from}_{x.date_to}.{format}")
    note(entity_type="finance_report_issue", entity_id=x.id)
    return Response(data, media_type=MIME[format], headers={"Cache-Control": "private, no-store",
                    "Content-Disposition": f"attachment; filename*=UTF-8''{name}"})


def _period(date_from: date, date_to: date, compare: str = Query("prev", pattern="^(prev|year|none)$")) -> reports.Period:
    return reports.Period(date_from, date_to, compare)


def _reports(db: Session, user: CurrentUser, p: reports.Period, year_table: bool = False) -> reports.Reports:
    turnover.require_view(user)
    return reports.Reports(db, user, access.Visibility(db, user), p, year_table)


@router.get("")
def reports_overview(p: reports.Period = Depends(_period), table: str = Query("quarters", pattern="^(quarters|period)$"),
                     db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """Плитки, движение денег (по кварталам года или внутри периода), список отчётов и что проверить перед выпуском."""
    out = _reports(db, user, p, table == "quarters").overview()
    from ..services.finance.report_issues import can_access
    out["can_archive"] = can_access(db, user)
    db.commit()   # справочник статей мог появиться при первом обращении
    return out


@router.get("/view/{kind}")
def report_view(kind: str, p: reports.Period = Depends(_period), db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    out = _reports(db, user, p).view(kind)
    db.commit()
    return out


@router.get("/export")
def reports_export(p: reports.Period = Depends(_period), format: str = Query("xlsx", pattern="^(xlsx|pdf)$"), kinds: str = "",
                   db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """Пакет всех отчётов или выбранных (kinds через запятую)."""
    r = _reports(db, user, p)
    ks = [k for k in kinds.split(",") if k] or list(reports.KINDS)
    if any(k not in reports.KINDS for k in ks):
        raise HTTPException(422, "Такого отчёта нет")
    data, n = r.xlsx(ks) if format == "xlsx" else r.pdf(ks)
    info = {"date_from": p.a.isoformat(), "date_to": p.b.isoformat(), "compare": p.compare, "format": format, "reports": ",".join(ks)}
    note(entity_type="finance_reports", row_count=n, filters=info)
    audit(db, user.id, None, "finance_export", "reports", "export", after={"kind": "report", "rows": n, "filters": info})
    db.commit()
    name = f"{reports.KINDS[ks[0]][0] if len(ks) == 1 else 'Финансовые отчёты'} {p.title}.{format}".replace(" ", "_")
    return Response(data, media_type=MIME[format], headers={"Content-Disposition": f"attachment; filename*=UTF-8''{quote(name)}"})
