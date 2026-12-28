"""Реквизиты организации по ИНН из внешнего источника (ЕГРЮЛ/ЕГРИП).

COMPANY_REGISTRY_PROVIDER = auto | dadata | fns | none   (по умолчанию auto)
  auto   — D-265: DaData, если задан DADATA_API_KEY; иначе и при сбое DaData — открытый сервис ФНС egrul.nalog.ru.
  dadata — DaData «Организация по ИНН» (findById/party): данные ФНС, бесплатно до 10 000 запросов в сутки, нужен API-ключ
           (DADATA_API_KEY, личный кабинет dadata.ru). Отвечает с серверов в РФ.
  fns    — открытый сервис ФНС «Сведения из ЕГРЮЛ/ЕГРИП» (egrul.nalog.ru): без ключа; наименование, ИНН, КПП, ОГРН, руководитель,
           дата регистрации и прекращения деятельности. Адреса и ОКВЭД сервис в поиске не отдаёт. При частых запросах ФНС может
           попросить капчу — тогда понятная ошибка «повторите позже».
  none   — источник не подключён: реквизиты вводятся вручную.
Адаптер сменный: при переходе на Контур.Фокус, СПАРК или API ФНС достаточно добавить класс с тем же методом find_by_inn.
"""
from __future__ import annotations

import logging
from dataclasses import asdict, dataclass, field
from typing import Optional

log = logging.getLogger("gsho.registry")


@dataclass
class CompanyInfo:
    inn: str
    name: str = ""                 # краткое с ОПФ: ООО «Рудник Северный»
    full_name: str = ""            # полное наименование
    kpp: str = ""
    ogrn: str = ""
    address: str = ""
    director: str = ""             # должность и ФИО руководителя
    status: str = ""               # ACTIVE | LIQUIDATING | LIQUIDATED | BANKRUPT | REORGANIZING
    okved: str = ""
    registered_on: Optional[str] = None
    kind: str = ""                 # LEGAL | INDIVIDUAL
    source: str = ""
    raw: dict = field(default_factory=dict)

    def as_dict(self) -> dict:
        return asdict(self)


class RegistryNotConfigured(RuntimeError):
    pass


class CompanyRegistry:
    name = "none"

    def find_by_inn(self, inn: str) -> list[CompanyInfo]:
        raise RegistryNotConfigured("Источник реквизитов не подключён: задайте COMPANY_REGISTRY_PROVIDER=dadata и DADATA_API_KEY")


class DaDataRegistry(CompanyRegistry):
    name = "dadata"
    URL = "https://suggestions.dadata.ru/suggestions/api/4_1/rs/findById/party"

    def __init__(self, api_key: str, timeout: float = 6.0):
        if not api_key:
            raise RegistryNotConfigured("Не задан DADATA_API_KEY")
        self.api_key, self.timeout = api_key, timeout

    def find_by_inn(self, inn: str) -> list[CompanyInfo]:
        import httpx
        r = httpx.post(self.URL, json={"query": inn, "count": 20}, timeout=self.timeout,   # головная + филиалы
                       headers={"Authorization": f"Token {self.api_key}", "Content-Type": "application/json", "Accept": "application/json"})
        if r.status_code in (401, 403):
            raise RegistryUnavailable("DaData отклонила ключ (DADATA_API_KEY неверный или заблокирован)")
        if r.status_code == 429:
            raise RegistryUnavailable("DaData: превышен суточный лимит запросов")
        r.raise_for_status()
        return [parse_dadata(s) for s in (r.json().get("suggestions") or [])]


def parse_dadata(s: dict) -> CompanyInfo:
    d = s.get("data") or {}
    name = d.get("name") or {}
    mgmt = d.get("management") or {}
    state = d.get("state") or {}
    addr = d.get("address") or {}
    reg = state.get("registration_date")
    from datetime import datetime, timezone
    reg_on = datetime.fromtimestamp(reg / 1000, tz=timezone.utc).date().isoformat() if isinstance(reg, (int, float)) else None
    director = ", ".join(x for x in (mgmt.get("post") or "", mgmt.get("name") or "") if x) if mgmt else ""
    if not director and d.get("type") == "INDIVIDUAL":
        fio = d.get("fio") or {}
        director = " ".join(x for x in (fio.get("surname"), fio.get("name"), fio.get("patronymic")) if x)
    return CompanyInfo(
        inn=d.get("inn") or "", name=name.get("short_with_opf") or s.get("value") or "", full_name=name.get("full_with_opf") or "",
        kpp=d.get("kpp") or "", ogrn=d.get("ogrn") or "", address=(addr.get("unrestricted_value") or addr.get("value") or ""),
        director=director, status=state.get("status") or "", okved=d.get("okved") or "", registered_on=reg_on, kind=d.get("type") or "",
        source="dadata", raw={k: d.get(k) for k in ("inn", "kpp", "ogrn", "okved", "type", "branch_type", "opf")},
    )


class RegistryUnavailable(RuntimeError):
    """Источник ответил ошибкой или недоступен — текст для пользователя."""


class FnsEgrulRegistry(CompanyRegistry):
    """Открытый сервис ФНС egrul.nalog.ru: запрос → токен → результат (иногда «подождите» — повторяем)."""
    name = "fns"
    BASE = "https://egrul.nalog.ru"

    _down_until = 0.0   # сервис ФНС не ответил — 5 минут не обращаемся (быстрый отказ вместо ожидания)

    def __init__(self, timeout: float = 6.0, client=None):
        self.timeout, self._client = timeout, client

    def _http(self):
        import httpx
        return self._client or httpx.Client(timeout=self.timeout, headers={"User-Agent": "Mozilla/5.0 (CRM BERGHAUS)", "Accept": "application/json"})

    def find_by_inn(self, inn: str) -> list[CompanyInfo]:
        import time
        if self._client is None and time.monotonic() < FnsEgrulRegistry._down_until:
            raise RegistryUnavailable("Сервис ФНС недавно не ответил — повторите через несколько минут или заполните вручную")
        try:
            return self._find(inn)
        except Exception:
            if self._client is None:
                FnsEgrulRegistry._down_until = time.monotonic() + 300
            raise

    def _find(self, inn: str) -> list[CompanyInfo]:
        import time
        c = self._http()
        try:
            r = c.post(f"{self.BASE}/", data={"query": inn, "vyp3CaptchaToken": "", "page": "", "region": "", "PreventChromeAutocomplete": ""})
            r.raise_for_status()
            j = r.json()
            if j.get("captchaRequired"):
                raise RegistryUnavailable("Сервис ФНС просит подтверждение (капчу) — повторите через несколько минут")
            token = j.get("t")
            if not token:
                raise RegistryUnavailable("Сервис ФНС не принял запрос — повторите позже")
            for _ in range(5):   # не дольше ~3 с ожидания результата
                rr = c.get(f"{self.BASE}/search-result/{token}", params={"r": int(time.time() * 1000)})
                rr.raise_for_status()
                data = rr.json()
                if data.get("status") == "wait":
                    time.sleep(0.5)
                    continue
                return [parse_fns(x) for x in (data.get("rows") or []) if (x.get("i") or "") == inn] or [parse_fns(x) for x in (data.get("rows") or [])][:1]
            raise RegistryUnavailable("Сервис ФНС долго отвечает — повторите позже")
        finally:
            if self._client is None:
                c.close()


def parse_fns(x: dict) -> CompanyInfo:
    """Строка ответа egrul.nalog.ru: n — полное наименование, c — краткое, i — ИНН, p — КПП, o — ОГРН, g — руководитель,
    r — дата регистрации, e — дата прекращения, k — ul/fl, a — адрес (если есть)."""
    from datetime import datetime
    def iso(v):
        try:
            return datetime.strptime(str(v), "%d.%m.%Y").date().isoformat()
        except (TypeError, ValueError):
            return None
    full, short = (x.get("n") or "").strip(), (x.get("c") or "").strip()
    ended = iso(x.get("e"))
    kind = "INDIVIDUAL" if x.get("k") == "fl" else "LEGAL"
    return CompanyInfo(inn=x.get("i") or "", name=short or full, full_name=full, kpp=x.get("p") or "", ogrn=x.get("o") or "",
                       address=(x.get("a") or "").strip(), director=(x.get("g") or "").strip(), status="LIQUIDATED" if ended else "ACTIVE",
                       registered_on=iso(x.get("r")), kind=kind, source="fns",
                       raw={"inn": x.get("i"), "kpp": x.get("p"), "ogrn": x.get("o"), "type": kind, "ended_on": ended})


class ChainRegistry(CompanyRegistry):
    """Первый источник, который ответил; DaData без ключа или со сбоем — следующий (ФНС)."""

    def __init__(self, items: list[CompanyRegistry]):
        self.items = items
        self.name = "+".join(x.name for x in items)

    def find_by_inn(self, inn: str) -> list[CompanyInfo]:
        errors = []
        for reg in self.items:
            try:
                found = reg.find_by_inn(inn)
                self.name = reg.name
                if found or reg is self.items[-1]:
                    return found
            except RegistryNotConfigured as e:
                errors.append(str(e))
            except Exception as e:   # noqa: BLE001 — следующий источник
                log.warning("registry %s failed: %s", reg.name, e)
                errors.append(f"{reg.name}: {e}")
        raise RegistryUnavailable("Источники реквизитов не ответили: " + "; ".join(errors))


def make_registry(provider: str, dadata_key: str = "") -> CompanyRegistry:
    if provider == "dadata":
        return DaDataRegistry(dadata_key)
    if provider == "fns":
        return FnsEgrulRegistry()
    if provider in ("auto", ""):
        return ChainRegistry(([DaDataRegistry(dadata_key)] if dadata_key else []) + [FnsEgrulRegistry()])
    return CompanyRegistry()


def inn_valid(inn: str) -> bool:
    """Контрольные цифры ИНН (10 знаков — организация, 12 — ИП/физлицо)."""
    if not inn.isdigit() or len(inn) not in (10, 12) or not inn.strip("0"):   # D-346: банк ставит нули физлицу без ИНН
        return False
    d = [int(c) for c in inn]
    def ctrl(coefs: list[int], digits: list[int]) -> int:
        return sum(c * x for c, x in zip(coefs, digits)) % 11 % 10
    if len(inn) == 10:
        return ctrl([2, 4, 10, 3, 5, 9, 4, 6, 8], d) == d[9]
    return (ctrl([7, 2, 4, 10, 3, 5, 9, 4, 6, 8], d) == d[10]
            and ctrl([3, 7, 2, 4, 10, 3, 5, 9, 4, 6, 8], d) == d[11])
