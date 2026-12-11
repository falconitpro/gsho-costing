"""Сменные адаптеры интеграций (раздел 13 ТЗ).

Прикладной код работает только через интерфейсы ниже; конкретный поставщик выбирается настройками:
  STORAGE_PROVIDER   = local | sharepoint | yandex_disk | s3
  MAIL_PROVIDER      = console | outlook | yandex_smtp
  MESSENGER_PROVIDER = console | wecom
  TRANSLATOR_PROVIDER= console | yandex   (задача 4; ключ — YANDEX_TRANSLATE_API_KEY, каталог — YANDEX_FOLDER_ID)
  COMPANY_REGISTRY_PROVIDER = none | dadata   (реквизиты клиента по ИНН; ключ — DADATA_API_KEY)
  AUTH_PROVIDER      = dev | entra | yandex | keycloak   (см. core/auth.py)
"""
from __future__ import annotations

from ..core.config import Settings, get_settings
from .fx_source import CbrFxSource
from .mail import ConsoleMail, FailoverMail, MailAdapter, OutlookGraphMail, SharedBoxGuard, YandexSmtpMail
from .messenger import ConsoleMessenger, MessengerAdapter, WeComMessenger
from .storage import LocalStorage, S3Storage, SharePointStorage, StorageAdapter, YandexDiskStorage
from .company_registry import CompanyRegistry, make_registry
from .translator import TranslatorAdapter, make_translator


def storage(s: Settings | None = None) -> StorageAdapter:
    s = s or get_settings()
    return {
        "local": lambda: LocalStorage(s.storage_local_root),
        "sharepoint": lambda: SharePointStorage(s),
        "yandex_disk": lambda: YandexDiskStorage(s),
        "s3": lambda: S3Storage(s),
    }[s.storage_provider]()


def shared_box_allowed(actor_id: str) -> bool:
    """D-324: разрешение сотрудника отправлять письма из sales@/supply@ (флажок в карточке, ставит администратор)."""
    from ..db import SessionLocal
    from ..models import User
    with SessionLocal() as db:
        u = db.get(User, actor_id)
        return bool(u and u.is_active and u.shared_mail_send)


def record_outgoing(msg, meta: dict) -> None:
    """D-325: письмо из sales@/supply@ ушло — запоминаем internetMessageId и цепочку, чтобы ответ лёг в ту же сделку."""
    from ..services.mail_inbound import record_outgoing as rec
    rec(msg, meta)


def graph(s: Settings | None = None) -> OutlookGraphMail | None:
    """D-325: Microsoft Graph для входящих — только при MAIL_PROVIDER=outlook."""
    s = s or get_settings()
    return OutlookGraphMail(s) if s.mail_provider == "outlook" else None


def mail(s: Settings | None = None) -> MailAdapter:
    s = s or get_settings()
    if s.mail_provider == "outlook":   # D-324: письма из sales@/supply@ — только с разрешения администратора
        inner = FailoverMail(OutlookGraphMail(s), YandexSmtpMail(s)) if s.smtp_user and s.smtp_password else OutlookGraphMail(s)   # D-323
        return SharedBoxGuard(inner, shared_box_allowed,
                              lambda box: {"sales": s.mail_sales_from, "supply": s.mail_supply_from}.get(box) or f"{box}@", record_outgoing)
    return {"console": ConsoleMail, "outlook": lambda: OutlookGraphMail(s), "yandex_smtp": lambda: YandexSmtpMail(s), "smtp": lambda: YandexSmtpMail(s)}[s.mail_provider]()


def messenger(s: Settings | None = None) -> MessengerAdapter:
    s = s or get_settings()
    return {"console": ConsoleMessenger, "wecom": lambda: WeComMessenger(s)}[s.messenger_provider]()


def fx_source(s: Settings | None = None) -> CbrFxSource:
    s = s or get_settings()
    return CbrFxSource(s.cbr_daily_url, s.cbr_dynamic_url)


def translator(s: Settings | None = None) -> TranslatorAdapter:
    s = s or get_settings()
    return make_translator(s.translator_provider, s.yandex_translate_api_key, s.yandex_folder_id)


def company_registry(s: Settings | None = None) -> CompanyRegistry:
    s = s or get_settings()
    return make_registry(s.company_registry_provider, s.dadata_api_key)


# ------------------------------------------------------------------ каналы компании группы (D-151)

def _profile_settings(kind: str, profile: str) -> "Settings | None":
    """Копия настроек с SMTP/WeCom профиля компании: MAIL_PROFILE_<P>_SMTP_HOST|PORT|USER|PASSWORD|FROM,
    WECOM_PROFILE_<P>_CORP_ID|AGENT_ID|SECRET. Нет пользователя/секрета — профиль не настроен (None)."""
    import dataclasses
    import os
    s = get_settings()
    p = (profile or "").strip().upper().replace("-", "_")
    if not p:
        return None
    env = lambda k: os.environ.get(f"{kind}_PROFILE_{p}_{k}", "")   # noqa: E731
    if kind == "MAIL":
        if not env("SMTP_USER") or not env("SMTP_PASSWORD"):
            return None
        return dataclasses.replace(s, smtp_host=env("SMTP_HOST") or s.smtp_host, smtp_port=int(env("SMTP_PORT") or s.smtp_port), smtp_user=env("SMTP_USER"),
                                   smtp_password=env("SMTP_PASSWORD"), smtp_from=env("SMTP_FROM") or env("SMTP_USER"))
    if not env("CORP_ID") or not env("SECRET"):
        return None
    return dataclasses.replace(s, wecom_corp_id=env("CORP_ID"), wecom_agent_id=env("AGENT_ID"), wecom_secret=env("SECRET"))


def live(kind: str) -> bool:
    """D-151 (аудит п. 4.3): канал реально отправляет. Консоль на стенде имитирует отправку (для сквозных проверок);
    в рабочем режиме консоль = «не подключено», и экран должен сказать «не отправлено», а не показывать номер «отправки»."""
    s = get_settings()
    provider = s.mail_provider if kind == "mail" else s.messenger_provider
    return provider != "console" or s.env not in ("prod", "production")


def mail_for(profile: str) -> MailAdapter | None:
    """Почта от имени компании группы. На стенде без реальной почты (MAIL_PROVIDER=console) — консоль, как и общая почта.
    В рабочем режиме чужой ящик не подставляется: профиль не настроен → None, запрос не уходит, файл можно скачать."""
    s = get_settings()
    if s.mail_provider == "console":
        return ConsoleMail() if live("mail") else None
    ps = _profile_settings("MAIL", profile)
    return YandexSmtpMail(ps) if ps else None


def messenger_for(profile: str) -> MessengerAdapter | None:
    s = get_settings()
    if s.messenger_provider == "console":
        return ConsoleMessenger() if live("wecom") else None
    ps = _profile_settings("WECOM", profile)
    return WeComMessenger(ps) if ps else None
