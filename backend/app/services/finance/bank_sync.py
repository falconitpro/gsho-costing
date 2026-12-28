"""D-266: автоматическая загрузка банковской выписки (этап 1 — каркас и адаптер Сбера).

Конвейер тот же, что у файла: строки → дубли → контрагент по ИНН (D-262) → договор из назначения (D-263) → предпросмотр.
Режимы (D-268, решение владельца 04.12):
- auto (по умолчанию) — исправные строки проводятся сами: новая операция (не дубль, без ошибок), контрагент по ИНН найден
  в справочнике (не в архиве, не на согласовании), ссылка на договор в назначении либо отсутствует, либо однозначно найдена
  в реестре. Остальные строки («спорные») — в предпросмотр, проводит бухгалтер;
- preview — всё в предпросмотр, проводит человек.

Расписание (задание «bank statements sync», каждый цикл ≈ раз в час):
- за вчера — один раз после 06:00 МСК, пока вчерашний день не загружен полностью (loaded_through);
- за сегодня — в рабочие часы (08:00–20:00 МСК); открытый предпросмотр того же дня заменяется свежим, чтобы не плодить дубли.
Пакет без новых строк (всё уже проведено) не сохраняется. Новый пакет — уведомление ФД и бухгалтерии.

Провайдеры:
- sber_api — Sber API (СберБизнес API): OAuth 2.0 (код авторизации уполномоченного лица → access 60 мин + refresh), TLS-сертификат
  клиента, метод выписки GET /fintech/api/v2/statement/transactions (accountNumber, statementDate, page; ссылки next).
  Адреса и поля ответа — по документации developers.sber.ru; ДО ВКЛЮЧЕНИЯ — ПРОВЕРКА НА ПЕСОЧНИЦЕ (SBER_API_BASE).
- alfa_api — заготовка (DirectBank / Alfa API) — следующий этап.
- demo — только стенд (APP_ENV != prod): синтетические операции, чтобы проверить конвейер и экран.
Секреты приложения — только в backend/.env (вводит владелец); refresh-токен — в базе зашифрованным (ключ MFA_ENCRYPTION_KEY).
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import secrets
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal
from typing import Optional

from sqlalchemy import select
from sqlalchemy.orm import Session

from ...core.clock import today as msk_today
from ...models.finance import BankConnection, FinanceAccount, FinanceImportBatch
from . import dedup

log = logging.getLogger("gsho.bank_sync")
PROVIDERS = {"sber_api": "Сбербанк — Sber API", "alfa_api": "Альфа-Банк — API (следующий этап)", "demo": "Демо (только тестовый стенд)"}


class BankNotReady(RuntimeError):
    """Провайдер не настроен или нет доступа — текст для экрана."""


@dataclass
class Txn:
    booked_on: date
    direction: str          # in | out
    amount: Decimal
    counterparty: str
    counterparty_inn: str
    purpose: str
    external_ref: str
    currency: str = ""


def _env(name: str, default: str = "") -> str:
    return (os.environ.get(name) or default).strip()


# ------------------------------------------------------------------ провайдеры

class Provider:
    code = ""
    needs_oauth = False

    def ready(self) -> tuple[bool, str]:
        return False, "не настроен"

    def fetch(self, conn: BankConnection, account_number: str, day: date) -> list[Txn]:
        raise BankNotReady("Провайдер не настроен")


class DemoProvider(Provider):
    code = "demo"

    def ready(self) -> tuple[bool, str]:
        from ...core.config import get_settings
        return (get_settings().env != "prod", "только тестовый стенд")

    def fetch(self, conn, account_number, day):
        seed = int(hashlib.sha256(f"{conn.account_id}{day}".encode()).hexdigest()[:6], 16)
        return [Txn(day, "in", Decimal(100000 + seed % 50000), 'АО "Демо-Клиент"', "7707083893", f"Оплата по договору № Д-{seed % 90 + 10} от 01.11.2026",
                    f"demo-{day}-{seed % 1000}-1"),
                Txn(day, "out", Decimal(5000 + seed % 3000), 'ООО "Демо-Перевозчик"', "7728168971", "Оплата за перевозку по счёту 15", f"demo-{day}-{seed % 1000}-2")]


class SberApiProvider(Provider):
    """Sber API. Переменные backend/.env: SBER_API_CLIENT_ID, SBER_API_CLIENT_SECRET, SBER_API_CERT, SBER_API_CERT_KEY (пути к файлам
    TLS-сертификата клиента), SBER_API_CA (цепочка сертификатов Минцифры), SBER_API_BASE (по умолчанию — промышленный шлюз),
    SBER_API_AUTH_URL (страница входа уполномоченного лица), SBER_API_REDIRECT_URI (адрес CRM: /api/finance/bank/sber/callback)."""
    code = "sber_api"
    needs_oauth = True
    SCOPE = "openid GET_STATEMENT_ACCOUNT"

    def __init__(self):
        self.client_id = _env("SBER_API_CLIENT_ID")
        self.client_secret = _env("SBER_API_CLIENT_SECRET")
        self.cert, self.key, self.ca = _env("SBER_API_CERT"), _env("SBER_API_CERT_KEY"), _env("SBER_API_CA")
        self.base = _env("SBER_API_BASE", "https://fintech.sberbank.ru:9443").rstrip("/")
        self.auth_url = _env("SBER_API_AUTH_URL", "https://sbi.sberbank.ru:9443/ic/sso/api/v2/oauth/authorize")
        self.redirect_uri = _env("SBER_API_REDIRECT_URI")

    def ready(self) -> tuple[bool, str]:
        miss = [n for n, v in (("SBER_API_CLIENT_ID", self.client_id), ("SBER_API_CLIENT_SECRET", self.client_secret), ("SBER_API_CERT", self.cert),
                               ("SBER_API_CERT_KEY", self.key), ("SBER_API_REDIRECT_URI", self.redirect_uri)) if not v]
        if miss:
            return False, "не заданы в backend/.env: " + ", ".join(miss)
        bad = [p for p in (self.cert, self.key, self.ca) if p and not os.path.isfile(p)]
        if bad:
            return False, "нет файлов сертификата: " + ", ".join(bad)
        return True, "настроен"

    def _client(self):
        import httpx
        return httpx.Client(timeout=30.0, cert=(self.cert, self.key), verify=self.ca or True)

    def authorize_url(self, state: str) -> str:
        from urllib.parse import urlencode
        return f"{self.auth_url}?" + urlencode({"response_type": "code", "client_id": self.client_id, "redirect_uri": self.redirect_uri,
                                               "scope": self.SCOPE, "state": state, "nonce": secrets.token_hex(8)})

    def _token(self, data: dict) -> dict:
        with self._client() as c:
            r = c.post(f"{self.base}/ic/sso/api/v2/oauth/token", data={**data, "client_id": self.client_id, "client_secret": self.client_secret},
                       headers={"Accept": "application/json"})
        if r.status_code >= 400:
            raise BankNotReady(f"Сбер не выдал токен ({r.status_code}): {r.text[:200]}")
        return r.json()

    def exchange_code(self, code: str) -> dict:
        return self._token({"grant_type": "authorization_code", "code": code, "redirect_uri": self.redirect_uri})

    def access_token(self, conn: BankConnection) -> str:
        from ..mfa import decrypt, encrypt
        if not conn.token_blob:
            raise BankNotReady("Нет доступа к выписке: уполномоченное лицо должно войти в СберБизнес через CRM («Подключить»)")
        tok = self._token({"grant_type": "refresh_token", "refresh_token": decrypt(conn.token_blob, conn.token_kid)})
        if tok.get("refresh_token"):   # Сбер выдаёт новый refresh-токен при каждом обновлении — сохраняем
            conn.token_blob, conn.token_kid = encrypt(tok["refresh_token"])
        return tok["access_token"]

    def fetch(self, conn, account_number, day):
        ok, why = self.ready()
        if not ok:
            raise BankNotReady(why)
        token = self.access_token(conn)
        out: list[Txn] = []
        url, params = f"{self.base}/fintech/api/v2/statement/transactions", {"accountNumber": account_number, "statementDate": day.isoformat(), "page": 1}
        with self._client() as c:
            for _ in range(200):
                r = c.get(url, params=params, headers={"Authorization": f"Bearer {token}", "Accept": "application/json"})
                if r.status_code == 404 or (r.status_code == 400 and "DATA_NOT_FOUND" in r.text):
                    break
                if r.status_code >= 400:
                    raise BankNotReady(f"Сбер: выписка не получена ({r.status_code}): {r.text[:200]}")
                j = r.json()
                out += [t for t in (parse_sber(x, account_number) for x in (j.get("transactions") or [])) if t]
                nxt = next((x.get("href") for x in (j.get("_links") or j.get("links") or []) if x.get("rel") == "next"), None)
                if not nxt:
                    break
                params["page"] += 1
        return out


def _pick(d: dict, *keys: str, default=""):
    for k in keys:
        cur = d
        for part in k.split("."):
            cur = cur.get(part) if isinstance(cur, dict) else None
        if cur not in (None, ""):
            return cur
    return default


def parse_sber(x: dict, own_account: str) -> Optional[Txn]:
    """Операция выписки Sber API → строка. Имена полей — по документации (сверить на песочнице): сумма amount.amount / amountRub.amount,
    направление direction CREDIT|DEBIT, даты operationDate / documentDate, назначение paymentPurpose, реквизиты сторон rurTransfer.*."""
    try:
        amount = Decimal(str(_pick(x, "amount.amount", "amountRub.amount", "amount", default="0")).replace(",", "."))
    except Exception:   # noqa: BLE001
        return None
    d = str(_pick(x, "operationDate", "documentDate", "valueDate"))[:10]
    try:
        booked = date.fromisoformat(d)
    except ValueError:
        return None
    direction = {"CREDIT": "in", "DEBIT": "out"}.get(str(_pick(x, "direction")).upper())
    rur = x.get("rurTransfer") or {}
    if direction is None:
        payee_acc = str(_pick(rur, "payeeAccount"))
        direction = "in" if payee_acc and own_account.endswith(payee_acc[-20:]) else "out"
    side = "payer" if direction == "in" else "payee"
    num, ddate = str(_pick(x, "number", "documentNumber")), str(_pick(x, "documentDate"))[:10]
    other_acc = str(_pick(rur, f"{side}Account"))
    ref = str(_pick(x, "operationId", "uuid")) or (f"№ {num} от {ddate}" + (f", сч. …{other_acc[-6:]}" if other_acc else ""))
    return Txn(booked, direction, abs(amount), str(_pick(rur, f"{side}Name", default=_pick(x, "counterpartyName"))), str(_pick(rur, f"{side}Inn")),
               str(_pick(x, "paymentPurpose", "purpose")), ref[:128], str(_pick(x, "amount.currencyName", "currency")))


class AlfaApiProvider(Provider):
    code = "alfa_api"

    def ready(self) -> tuple[bool, str]:
        return False, "адаптер Альфа-Банка — следующий этап (DirectBank / Alfa API)"


def provider(code: str) -> Provider:
    return {"sber_api": SberApiProvider, "alfa_api": AlfaApiProvider, "demo": DemoProvider}.get(code, Provider)()


# ------------------------------------------------------------------ загрузка

def _account_number(db: Session, account: FinanceAccount) -> str:
    from .imports import _account_number as num
    return num(db, account)


def _system_user(db: Session, conn: BankConnection):
    """Автор пакета — кто подключил банк (его права не расширяются: пакет только предпросмотр)."""
    from types import SimpleNamespace
    return SimpleNamespace(id=conn.created_by)


def clean_rows(db: Session, b: FinanceImportBatch) -> list[int]:
    """D-268: номера «исправных» строк пакета — их можно провести без человека (см. режим auto в шапке модуля)."""
    from . import contract_refs as crf
    from . import counterparties as cps
    idx = cps.index(db, (r.get("counterparty_inn") or "" for r in b.rows))
    out = []
    for r in b.rows:
        if r.get("status") != "valid" or r.get("direction") not in ("in", "out") or not r.get("counterparty_inn"):
            continue
        m = cps.pick(idx.get(r["counterparty_inn"]), r["direction"])
        if not m or m.get("archived") or m.get("pending"):
            continue
        if r.get("contract_ref") and (crf.match(db, r["counterparty_inn"], r["contract_ref"]) or {}).get("status") != "found":
            continue
        out.append(r["n"])
    return out


def load_day(db: Session, conn: BankConnection, day: date) -> Optional[FinanceImportBatch]:
    """Выписка за день → (auto: исправные строки проведены отдельным пакетом) → предпросмотр остального.
    Открытый предпросмотр этого же дня заменяется; пакет без новых строк не сохраняется. Пакет автопроведения — в conn.last_auto."""
    conn.last_auto, conn.unchanged = None, False
    from . import imports as imp
    account = db.get(FinanceAccount, conn.account_id)
    if account is None or account.status != "active":
        raise BankNotReady("Счёт в архиве")
    rows = provider(conn.provider).fetch(conn, _account_number(db, account), day)
    dedup.lock_account(db, account.id)   # сверка и автопроведение — под одной блокировкой
    before: set[str] = set()
    for old in db.scalars(select(FinanceImportBatch).where(FinanceImportBatch.account_id == account.id, FinanceImportBatch.status == "preview")).all():
        m = old.mapping or {}
        if m.get("connection_id") == conn.id and m.get("day") == day.isoformat():
            before.add(old.file_sha256)
            db.delete(old)
    db.flush()
    if not rows:
        return None
    raw = [{"n": i, "booked_on": t.booked_on.isoformat(), "direction": t.direction, "amount": t.amount, "counterparty": t.counterparty[:255],
            "counterparty_inn": t.counterparty_inn, "purpose": t.purpose, "external_ref": t.external_ref, "currency": t.currency, "errors": []}
           for i, t in enumerate(rows, start=1)]
    seen: set[str] = set()
    for r in raw:   # одинаковые строки из API: повтор при постраничной выдаче или две операции — сам не решаем
        sig = json.dumps([str(v) for k, v in r.items() if k != "n"], ensure_ascii=False)
        if sig in seen:
            r["suspect"] = "строка повторяется в ответе банка — проверьте, одна это операция или две"
        seen.add(sig)
    sha = hashlib.sha256(json.dumps([{k: str(v) for k, v in r.items()} for r in raw], ensure_ascii=False, sort_keys=True).encode()).hexdigest()
    meta = {"format": PROVIDERS.get(conn.provider, conn.provider), "header_row": None, "columns": {}, "headers": [], "source": "bank_api",
            "connection_id": conn.id, "day": day.isoformat()}
    title = f"Выписка {day:%d.%m.%Y} ({PROVIDERS.get(conn.provider, conn.provider)})"
    b = imp.build_batch(db, _system_user(db, conn), account, title, sha, raw, meta)
    if conn.mode == "auto" and b.rows_valid:
        ok = set(clean_rows(db, b))
        if ok:
            db.delete(b)
            db.flush()
            part = [r for r in raw if r["n"] in ok]
            a = imp.build_batch(db, _system_user(db, conn), account, title + " — проведено автоматически", hashlib.sha256((sha + ":auto").encode()).hexdigest(),
                                part, {**meta, "auto": True, "warnings": []}, statuses={n: ("valid", "") for n in ok})
            part_sha = hashlib.sha256(f"{sha}:{sorted(ok)}".encode()).hexdigest()   # та же выписка, но набор исправных строк мог вырасти
            imp.confirm(db, _system_user(db, conn), a, None, f"bank-auto:{conn.id}:{day.isoformat()}:{part_sha[:24]}", checked=True)
            conn.last_auto = a
            b = imp.build_batch(db, _system_user(db, conn), account, title, sha, raw, meta)   # проведённые теперь — дубли
    if not (b.rows_valid or b.rows_errors or imp.rows_review(b)):
        db.delete(b)   # всё уже проведено — пакет не нужен; ошибки и возможные дубли остаются на виду (D-344)
        db.flush()
        return None
    conn.unchanged = b.file_sha256 in before   # тот же ответ банка, что и час назад, — без повторного уведомления
    return b


def _notify(db: Session, account: FinanceAccount, b: Optional[FinanceImportBatch], day: date, auto: Optional[FinanceImportBatch] = None) -> None:
    from ...models import User
    from ..deal_service import notify
    posted = (auto.result or {}).get("created", 0) if auto is not None else 0
    if b is None and not posted:
        return
    head = f"Выписка из банка за {day:%d.%m.%Y} по счёту «{account.title}»: "
    if b is None:
        text, link = head + f"проведено автоматически {posted}", "/finance?tab=liquidity&import=" + auto.id
    else:
        from .imports import rows_review
        n = b.rows_valid + rows_review(b)
        parts = ([f"проведено автоматически {posted}"] if posted else []) + ([f"на проверку {n}" if posted else f"новых операций {n}"] if n else []) \
            + ([f"с ошибками {b.rows_errors}"] if b.rows_errors else [])
        text = head + ", ".join(parts) + (" — проверьте и проведите" if n else " — проверьте")
        link = "/finance?tab=liquidity&import=" + b.id
    users = [u for u in db.scalars(select(User).where(User.is_active.is_(True))).all() if {"fd", "accountant"} & set(u.roles or [])]
    for u in users:
        notify(db, None, u.id, "finance", None, text, link=link)


def sync(db: Session, conn: BankConnection, now: Optional[datetime] = None, force_today: bool = False) -> dict:
    """Один проход по подключению: вчера (если не загружено полностью) и сегодня (в рабочие часы или по кнопке)."""
    from ...core.clock import MSK
    now = now or datetime.now(MSK)
    today = now.date() if now.tzinfo else msk_today()
    days: list[date] = []
    if now.time() >= time(6, 0) and (conn.loaded_through is None or conn.loaded_through < today - timedelta(days=1)):
        days.append(today - timedelta(days=1))
    if force_today or time(8, 0) <= now.time() <= time(20, 0):
        days.append(today)
    conn.last_sync_at = datetime.now(timezone.utc)
    made: list[FinanceImportBatch] = []
    posted: list[FinanceImportBatch] = []
    try:
        account = db.get(FinanceAccount, conn.account_id)
        for day in days:
            with db.begin_nested():   # сбой дня откатывает только его, сессия остаётся рабочей для других счетов
                b = load_day(db, conn, day)
            auto = getattr(conn, "last_auto", None)
            if auto is not None:
                posted.append(auto)
                conn.last_batch_id = auto.id
            if b is not None:
                made.append(b)
                conn.last_batch_id = b.id
            _notify(db, account, None if getattr(conn, "unchanged", False) else b, day, auto)
            if day < today:
                conn.loaded_through = day
        conn.last_ok_at, conn.last_error = datetime.now(timezone.utc), ""
    except BankNotReady as e:
        conn.last_error = str(e)[:500]
    except Exception as e:   # noqa: BLE001 — один счёт не роняет остальные
        log.exception("bank sync %s failed", conn.id)
        conn.last_error = f"Сбой загрузки: {str(e)[:300]}"
        made, posted = [b for b in made if b in db], [a for a in posted if a in db]
    return {"days": [d.isoformat() for d in days], "batches": [b.id for b in made], "error": conn.last_error,
            "auto_batches": [a.id for a in posted], "auto_posted": sum((a.result or {}).get("created", 0) for a in posted)}


def run_all(db: Session) -> int:
    """Задание по расписанию: все включённые подключения."""
    n = 0
    for conn in db.scalars(select(BankConnection).where(BankConnection.enabled.is_(True))).all():
        sync(db, conn)
        n += 1
    return n


def dto(db: Session, conn: Optional[BankConnection], account: FinanceAccount) -> dict:
    p = provider(conn.provider) if conn else None
    ok, why = p.ready() if p else (False, "")
    return {"account_id": account.id, "account_title": account.title, "connected": bool(conn),
            **({"id": conn.id, "provider": conn.provider, "provider_title": PROVIDERS.get(conn.provider, conn.provider), "enabled": conn.enabled, "mode": conn.mode,
                "provider_ready": ok, "provider_note": why, "authorized": bool(conn.token_blob) or not getattr(p, "needs_oauth", False),
                "needs_oauth": getattr(p, "needs_oauth", False), "loaded_through": conn.loaded_through.isoformat() if conn.loaded_through else None,
                "last_sync_at": conn.last_sync_at.isoformat() if conn.last_sync_at else None, "last_ok_at": conn.last_ok_at.isoformat() if conn.last_ok_at else None,
                "last_error": conn.last_error, "last_batch_id": conn.last_batch_id} if conn else {})}
