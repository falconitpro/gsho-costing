"""WeCom (企业微信): уведомления сотрудникам, переписка с заводами, получение файлов."""
from __future__ import annotations

import logging
from abc import ABC, abstractmethod
from dataclasses import dataclass, field

log = logging.getLogger("messenger")


@dataclass
class ChatMessage:
    external_id: str
    chat_id: str
    sender: str
    text: str
    at: str
    files: list[tuple[str, str]] = field(default_factory=list)   # (имя, media_id)


class MessengerAdapter(ABC):
    @abstractmethod
    def notify(self, user_ids: list[str], text: str) -> None: ...

    def send_card(self, user_id: str, title: str, description: str, url: str) -> None:
        """Карточка со ссылкой «Открыть в CRM» (этап C). По умолчанию — обычный текст."""
        self.notify([user_id], f"{title}\n{description}\n{url}".strip())

    def userid_by_mobile(self, mobile: str) -> str | None:
        return None

    @abstractmethod
    def send_to_external(self, external_contact_id: str, text: str, deal_no: str) -> str: ...

    @abstractmethod
    def fetch_messages(self, since_cursor: str) -> tuple[list[ChatMessage], str]: ...

    @abstractmethod
    def download_media(self, media_id: str, local_path: str) -> str: ...


class ConsoleMessenger(MessengerAdapter):
    sent: list[tuple[list[str], str]] = []
    cards: list[dict] = []
    fail: str = ""        # тесты: имитация ошибки WeCom

    def send_card(self, user_id: str, title: str, description: str, url: str) -> None:
        if ConsoleMessenger.fail:
            raise RuntimeError(ConsoleMessenger.fail)
        log.info("WECOM CARD → %s: %s / %s", user_id, title, url)
        ConsoleMessenger.cards.append({"to": user_id, "title": title, "description": description, "url": url})

    def notify(self, user_ids: list[str], text: str) -> None:
        log.info("WECOM → %s: %s", user_ids, text)
        self.sent.append((user_ids, text))

    def send_to_external(self, external_contact_id: str, text: str, deal_no: str) -> str:
        log.info("WECOM EXT → %s [%s]: %s", external_contact_id, deal_no, text)
        return "console-msg"

    def fetch_messages(self, since_cursor: str) -> tuple[list[ChatMessage], str]:
        return [], since_cursor

    def download_media(self, media_id: str, local_path: str) -> str:
        return local_path


class WeComMessenger(MessengerAdapter):
    """Корпоративное приложение WeCom (юрлицо в КНР есть — регистрация напрямую).

    API: gettoken(corpid, corpsecret); message/send (уведомления агенту); externalcontact — чат с внешними
    контактами заводов от корпоративного аккаунта; msgaudit / media/get — получение файлов из чата.
    """

    def __init__(self, s):
        self.s = s
        self.base = "https://qyapi.weixin.qq.com/cgi-bin"

    _tok: dict = {}   # кэш токена на процесс: {corp_id+agent: (token, истекает)}

    def _token(self, force: bool = False) -> str:   # pragma: no cover
        import time
        import httpx
        key = f"{self.s.wecom_corp_id}:{self.s.wecom_agent_id}"
        cached = WeComMessenger._tok.get(key)
        if cached and not force and cached[1] > time.time():
            return cached[0]
        r = httpx.get(f"{self.base}/gettoken", params={"corpid": self.s.wecom_corp_id, "corpsecret": self.s.wecom_secret}, timeout=20)
        r.raise_for_status()
        d = r.json()
        if d.get("errcode"):
            raise RuntimeError(f"WeCom {d.get('errcode')}: {d.get('errmsg', '')}"[:300])
        WeComMessenger._tok[key] = (d["access_token"], time.time() + int(d.get("expires_in", 7200)) - 300)
        return d["access_token"]

    def _post(self, path: str, body: dict) -> dict:   # pragma: no cover
        import httpx
        for attempt in (0, 1):
            r = httpx.post(f"{self.base}/{path}", params={"access_token": self._token(force=bool(attempt))}, json=body, timeout=20)
            r.raise_for_status()
            d = r.json()
            if d.get("errcode") in (40014, 42001) and not attempt:   # токен устарел — один повтор с новым
                continue
            if d.get("errcode"):
                raise RuntimeError(f"WeCom {d.get('errcode')}: {d.get('errmsg', '')}"[:300])
            return d
        return {}

    def notify(self, user_ids: list[str], text: str) -> None:   # pragma: no cover
        self._post("message/send", {"touser": "|".join(user_ids), "msgtype": "text", "agentid": int(self.s.wecom_agent_id), "text": {"content": text}})

    def send_card(self, user_id: str, title: str, description: str, url: str) -> None:   # pragma: no cover
        if not url:
            return self.notify([user_id], f"{title}\n{description}")
        self._post("message/send", {"touser": user_id, "msgtype": "textcard", "agentid": int(self.s.wecom_agent_id),
                                    "textcard": {"title": title[:128], "description": description[:512], "url": url, "btntxt": "Открыть"}})

    def userid_by_mobile(self, mobile: str) -> str | None:   # pragma: no cover
        try:
            return self._post("user/getuserid", {"mobile": mobile}).get("userid") or None
        except RuntimeError as e:
            if "46004" in str(e):   # такого номера в WeCom нет
                return None
            raise

    def send_to_external(self, external_contact_id: str, text: str, deal_no: str) -> str: ...

    @abstractmethod
    def fetch_messages(self, since_cursor: str) -> tuple[list[ChatMessage], str]: ...

    @abstractmethod
    def download_media(self, media_id: str, local_path: str) -> str: ...


class ConsoleMessenger(MessengerAdapter):
    sent: list[tuple[list[str], str]] = []
    cards: list[dict] = []
    fail: str = ""        # тесты: имитация ошибки WeCom

    def send_card(self, user_id: str, title: str, description: str, url: str) -> None:
        if ConsoleMessenger.fail:
            raise RuntimeError(ConsoleMessenger.fail)
        log.info("WECOM CARD → %s: %s / %s", user_id, title, url)
        ConsoleMessenger.cards.append({"to": user_id, "title": title, "description": description, "url": url})

    def notify(self, user_ids: list[str], text: str) -> None:
        log.info("WECOM → %s: %s", user_ids, text)
        self.sent.append((user_ids, text))

    def send_to_external(self, external_contact_id: str, text: str, deal_no: str) -> str:
        log.info("WECOM EXT → %s [%s]: %s", external_contact_id, deal_no, text)
        return "console-msg"

    def fetch_messages(self, since_cursor: str) -> tuple[list[ChatMessage], str]:
        return [], since_cursor

    def download_media(self, media_id: str, local_path: str) -> str:
        return local_path


class WeComMessenger(MessengerAdapter):
    """Корпоративное приложение WeCom (юрлицо в КНР есть — регистрация напрямую).

    API: gettoken(corpid, corpsecret); message/send (уведомления агенту); externalcontact — чат с внешними
    контактами заводов от корпоративного аккаунта; msgaudit / media/get — получение файлов из чата.
    """

    def __init__(self, s):
        self.s = s
        self.base = "https://qyapi.weixin.qq.com/cgi-bin"

    def _token(self) -> str:   # pragma: no cover
        import httpx
        r = httpx.get(f"{self.base}/gettoken", params={"corpid": self.s.wecom_corp_id, "corpsecret": self.s.wecom_secret}, timeout=20)
        r.raise_for_status()
        return r.json()["access_token"]

    def notify(self, user_ids: list[str], text: str) -> None:   # pragma: no cover
        import httpx
        httpx.post(f"{self.base}/message/send", params={"access_token": self._token()}, json={
            "touser": "|".join(user_ids), "msgtype": "text", "agentid": int(self.s.wecom_agent_id), "text": {"content": text}}, timeout=20)

    def send_to_external(self, external_contact_id: str, text: str, deal_no: str) -> str:   # pragma: no cover
        raise NotImplementedError("Очередь 2: чат с заводами (externalcontact)")

    def fetch_messages(self, since_cursor: str) -> tuple[list[ChatMessage], str]:   # pragma: no cover
        raise NotImplementedError("Очередь 2")

    def download_media(self, media_id: str, local_path: str) -> str:   # pragma: no cover
        raise NotImplementedError("Очередь 2")
