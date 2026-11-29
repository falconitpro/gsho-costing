"""D-214: общий поиск (Ctrl+K) — сделки, клиенты, контакты, машины, наряды и обращения, документы Канцелярии, сотрудники, каталог.

Каждая группа ищется только если у пользователя есть доступ к разделу, и результаты проходят ту же проверку видимости,
что и сам раздел (сделка — can_see_deal, документ — office.can_see, наряд инженера — только свой, сотрудник — область юрлиц).
В выдаче — только то, что нужно, чтобы узнать объект и перейти к нему: без сумм, без личных данных, без текста документов.
Поиск контактов — по ФИО, почте и телефону; найденный контакт показывается как «ФИО — клиент» (почта и телефон не выводятся).
"""
from __future__ import annotations

from fastapi import APIRouter, Depends
from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from ..core.auth import CurrentUser, get_current_user
from ..core.roles import Role
from ..db import get_db
from ..models import (Client, ClientContact, ClientContactLink, Deal, HrEmployee, HrEmployment, OfficeDoc, ServiceRequest, WorkOrder)

router = APIRouter(prefix="/api/search", tags=["search"])
PER_GROUP = 6


def _no_deals(user: CurrentUser) -> bool:
    """Инженер и бухгалтер по зарплате не работают со сделками и клиентами (D-181, D-205)."""
    return bool(user.roles) and all(r in (Role.ENGINEER, Role.PAYROLL) for r in user.roles)


@router.get("")
def search(q: str = "", user: CurrentUser = Depends(get_current_user), db: Session = Depends(get_db)):
    q = (q or "").strip()
    groups: list[dict] = []
    if len(q) < 2:
        return {"q": q, "groups": groups}
    like = f"%{q}%"

    def add(key: str, title: str, items: list[dict]) -> None:
        if items:
            groups.append({"key": key, "title": title, "items": items[:PER_GROUP]})

    # сделки: номер, клиент, название — с той же видимостью, что в списке сделок
    if not _no_deals(user):
        from .common import can_see_deal
        rows = db.execute(select(Deal, Client.name).join(Client, Client.id == Deal.client_id)
                          .where(Deal.deleted_at.is_(None), or_(Deal.number.ilike(like), Client.name.ilike(like), Deal.contract_number.ilike(like)))
                          .order_by(Deal.requested_at.desc()).limit(60)).all()
        add("deals", "Сделки", [{"id": d.id, "title": d.number, "sub": " · ".join(x for x in (cn, f"договор {d.contract_number}" if d.contract_number else "") if x), "url": f"/deals/{d.id}"}
                                for d, cn in rows if can_see_deal(user, d)])
        # клиенты: название, ИНН
        cl = db.scalars(select(Client).where(Client.is_active.is_not(False), or_(Client.name.ilike(like), Client.inn.like(f"{q}%")))
                        .order_by(Client.name).limit(PER_GROUP)).all()
        add("clients", "Клиенты", [{"id": c.id, "title": c.name, "sub": f"ИНН {c.inn}" if c.inn else "", "url": f"/clients?client={c.id}"} for c in cl])

    # контакты клиентов: ФИО, почта, телефон — показываем только ФИО, должность и клиента
    if user.can("client_contacts") and not _no_deals(user):
        digits = "".join(ch for ch in q if ch.isdigit())
        conds = [ClientContact.full_name.ilike(like), ClientContact.work_email.ilike(like)]
        if len(digits) >= 4:
            conds += [ClientContact.work_phone.like(f"%{digits[-10:]}%"), ClientContact.mobile_phone.like(f"%{digits[-10:]}%")]
        rows = db.execute(select(ClientContact, ClientContactLink, Client.name).join(ClientContactLink, ClientContactLink.contact_id == ClientContact.id)
                          .join(Client, Client.id == ClientContactLink.client_id)
                          .where(ClientContact.anonymized_at.is_(None), ClientContact.is_active.is_(True), ClientContactLink.is_active.is_(True), or_(*conds))
                          .order_by(ClientContact.full_name).limit(PER_GROUP)).all()
        add("contacts", "Контакты", [{"id": c.id, "title": c.full_name, "sub": " · ".join(x for x in (c.position, cn) if x),
                                      "url": f"/clients?client={link.client_id}"} for c, link, cn in rows])

    # каталог: запчасти (артикул, OEM, кросс-номер), модели, машины клиентов по заводскому номеру — общий поиск каталога со своими правами
    if not (bool(user.roles) and all(r == Role.PAYROLL for r in user.roles)):
        from ..services import catalog_search
        cs = catalog_search.search(db, user, q, limit=PER_GROUP)
        add("machines", "Машины клиентов", [{"id": m["id"], "title": f"{m['title']} · зав. № {m['serial']}", "sub": m["client_name"],
                                            "url": f"/clients?client={m['client_id']}"} for m in cs["machines"]])
        add("parts", "Запчасти", [{"id": p["id"], "title": f"{p['article']} — {p['name_ru']}", "sub": p.get("match", ""), "url": f"/catalog?s=parts&part={p['id']}"}
                                  for p in cs["parts"]])
        add("models", "Модели техники", [{"id": m["id"], "title": m["title"], "sub": m.get("match", ""), "url": f"/catalog?s=equipment&model={m['id']}"} for m in cs["models"]])

    # сервис: наряды и обращения по номеру и клиенту; инженер — только свои наряды
    if user.can("service_orders"):
        from ..services import work_orders as wos
        act = wos.actor_of(user)
        st = select(WorkOrder, Client.name).join(Client, Client.id == WorkOrder.client_id).where(or_(WorkOrder.number.ilike(like), Client.name.ilike(like)))
        if act.engineer_only:
            st = st.where(WorkOrder.engineer_id == user.id)
        rows = db.execute(st.order_by(WorkOrder.created_at.desc()).limit(PER_GROUP)).all()
        add("orders", "Наряды", [{"id": w.id, "title": w.number, "sub": cn, "url": f"/service?o={w.id}"} for w, cn in rows])
        if not act.engineer_only:
            rows = db.execute(select(ServiceRequest, Client.name).join(Client, Client.id == ServiceRequest.client_id)
                              .where(or_(ServiceRequest.number.ilike(like), Client.name.ilike(like)))
                              .order_by(ServiceRequest.created_at.desc()).limit(PER_GROUP)).all()
            add("requests", "Обращения в сервис", [{"id": r.id, "title": r.number, "sub": cn, "url": "/service?tab=requests"} for r, cn in rows])

    # Канцелярия: номер и тема — только документы, которые пользователь и так видит (в т. ч. запрет на приказы с оплатой труда)
    if True:   # видимость решает office.can_see: исполнитель, маршрут, «кто ещё видит», ознакомление
        from ..services import office as office_svc
        docs = db.scalars(select(OfficeDoc).where(or_(OfficeDoc.number.ilike(like), OfficeDoc.subject.ilike(like)))
                          .order_by(OfficeDoc.created_at.desc()).limit(80)).all()
        add("office", "Канцелярия", [{"id": d.id, "title": d.number or "без номера", "sub": d.subject, "url": f"/office?doc={d.id}"}
                                     for d in docs if office_svc.can_see(user, d)])

    # Персонал: ФИО и табельный номер — в области юрлиц пользователя
    if user.can("hr_core"):
        from ..services import hr_core as hc
        scope = hc.allowed_employers(db, user)
        seen = set()
        items = []
        for e, m in db.execute(select(HrEmployee, HrEmployment).join(HrEmployment, HrEmployment.employee_id == HrEmployee.id)
                               .where(or_(HrEmployee.last_name.ilike(like), HrEmployee.first_name.ilike(like), HrEmployee.personnel_no.ilike(like)))
                               .order_by(HrEmployee.last_name).limit(60)).all():
            if e.id in seen or not hc.in_scope(scope, m.employer_id):
                continue
            seen.add(e.id)
            items.append({"id": e.id, "title": hc.full_name(e), "sub": e.personnel_no, "url": f"/hr?e={e.id}"})
        add("employees", "Сотрудники", items)

    return {"q": q, "groups": groups}
