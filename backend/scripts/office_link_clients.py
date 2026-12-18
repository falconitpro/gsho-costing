"""D-336: разовая привязка уже зарегистрированных писем канцелярии к клиентам и контактам.

Те же правила, что при регистрации: ответ — к клиенту входящего, иначе по ИНН из текста, иначе по названию
(только однозначное совпадение). Контакт из поля «Контакт» заводится у клиента или связывается с тем же человеком.
Письма, уже привязанные вручную или ранее, не меняются. В вывод попадают только количества — без персональных данных.

  docker compose -f docker-compose.yml -f docker-compose.prod.yml exec -T backend python -m scripts.office_link_clients          # пробный
  docker compose -f docker-compose.yml -f docker-compose.prod.yml exec -T backend python -m scripts.office_link_clients --yes    # привязка
"""
from __future__ import annotations

import sys

from sqlalchemy import select


def main(apply: bool) -> dict:
    from app.db import SessionLocal
    from app.models import OfficeDoc
    from app.services import office_clients

    stats = {"letters": 0, "linked": 0, "not_found": 0, "contacts": 0}
    with SessionLocal() as db:
        docs = db.scalars(select(OfficeDoc).where(OfficeDoc.kind.in_(("in", "out")), OfficeDoc.status != "cancelled")
                          .order_by(OfficeDoc.kind, OfficeDoc.created_at)).all()   # входящие раньше ответов
        for d in docs:
            stats["letters"] += 1
            had = bool(d.client_id)
            if not had:
                if office_clients.link(db, d, None):
                    stats["linked"] += 1
                else:
                    stats["not_found"] += 1
            if d.client_id and not d.contact_id and office_clients.ensure_contact(db, d, None) is not None:
                stats["contacts"] += 1
            db.flush()
        if apply:
            db.commit()
        else:
            db.rollback()
    return stats


if __name__ == "__main__":
    yes = "--yes" in sys.argv
    s = main(yes)
    print(("Привязано" if yes else "Пробный запуск (без записи): было бы привязано") +
          f" писем к клиентам: {s['linked']}, без совпадения: {s['not_found']}, контактов связано или заведено: {s['contacts']}, всего писем: {s['letters']}")
