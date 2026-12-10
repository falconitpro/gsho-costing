"""WeCom (企业微信), этап C: адрес приёма сообщений приложения и привязка сотрудников.

/api/wecom/callback — единственный маршрут без входа в CRM. WeCom проверяет его при сохранении «接收消息» (без этого
не даёт добавить IP сервера в «企业可信IP»). Запрос подписан Token приложения и зашифрован EncodingAESKey; ответ —
расшифрованная строка. Входящие сообщения сотрудников CRM не обрабатывает — отвечает «success».
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import struct

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import PlainTextResponse
from sqlalchemy.orm import Session

from ..core.auth import CurrentUser, get_current_user
from ..core.config import get_settings
from ..core.roles import Role
from ..db import get_db

router = APIRouter(prefix="/api/wecom", tags=["wecom"])


def signature(token: str, timestamp: str, nonce: str, encrypted: str) -> str:
    return hashlib.sha1("".join(sorted([token, timestamp, nonce, encrypted])).encode()).hexdigest()


def decrypt(aes_key: str, encrypted: str, corp_id: str) -> str:
    """AES-256-CBC, ключ — EncodingAESKey (43 символа Base64), IV — первые 16 байт ключа; PKCS#7 с блоком 32.
    Открытый текст: 16 байт случайных + длина (4 байта, big-endian) + сообщение + CorpID."""
    from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
    key = base64.b64decode(aes_key + "=")
    if len(key) != 32:
        raise ValueError("EncodingAESKey: нужен ключ из 43 символов")
    dec = Cipher(algorithms.AES(key), modes.CBC(key[:16])).decryptor()
    raw = dec.update(base64.b64decode(encrypted)) + dec.finalize()
    pad = raw[-1]
    if not 1 <= pad <= 32:
        raise ValueError("неверное дополнение")
    raw = raw[:-pad]
    n = struct.unpack(">I", raw[16:20])[0]
    msg, rid = raw[20:20 + n], raw[20 + n:]
    if corp_id and rid.decode() != corp_id:
        raise ValueError("CorpID не совпадает")
    return msg.decode()


def encrypt(aes_key: str, msg: str, corp_id: str, random16: bytes = b"0123456789abcdef") -> str:
    """Обратное к decrypt — для тестов."""
    from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
    key = base64.b64decode(aes_key + "=")
    body = random16 + struct.pack(">I", len(msg.encode())) + msg.encode() + corp_id.encode()
    pad = 32 - len(body) % 32
    body += bytes([pad]) * pad
    enc = Cipher(algorithms.AES(key), modes.CBC(key[:16])).encryptor()
    return base64.b64encode(enc.update(body) + enc.finalize()).decode()


def _check(msg_signature: str, timestamp: str, nonce: str, encrypted: str) -> None:
    s = get_settings()
    if not (s.wecom_token and s.wecom_aes_key):
        raise HTTPException(404, "WeCom не настроен")
    if not hmac.compare_digest(signature(s.wecom_token, timestamp, nonce, encrypted), msg_signature or ""):
        raise HTTPException(403, "Подпись не совпадает")


@router.get("/callback", response_class=PlainTextResponse)
def callback_verify(msg_signature: str = "", timestamp: str = "", nonce: str = "", echostr: str = ""):
    _check(msg_signature, timestamp, nonce, echostr)
    s = get_settings()
    try:
        return PlainTextResponse(decrypt(s.wecom_aes_key, echostr, s.wecom_corp_id))
    except Exception:
        raise HTTPException(400, "Не удалось расшифровать")


@router.post("/callback", response_class=PlainTextResponse)
async def callback_message(request: Request, msg_signature: str = "", timestamp: str = "", nonce: str = ""):
    import re
    body = (await request.body())[:65536].decode(errors="ignore")
    m = re.search(r"<Encrypt><!\[CDATA\[(.*?)\]\]></Encrypt>", body)
    _check(msg_signature, timestamp, nonce, m.group(1) if m else "")
    return PlainTextResponse("success")


@router.post("/match-users")
def match_users(db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """ГД и администратор: заполнить WeCom ID по мобильному из карточки сотрудника."""
    if not user.has(Role.GD, Role.ADMIN):
        raise HTTPException(403, "Только генеральный директор или администратор")
    from ..services import wechat
    r = wechat.match_by_mobile(db)
    db.commit()
    return r
