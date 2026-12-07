"""D-308: входящий приёмник писем не объявляет AUTH (LOGIN/PLAIN) и не принимает команду AUTH."""
from __future__ import annotations

import os
import smtplib
import socket
import tempfile

os.environ.setdefault("APP_ENV", "dev")
os.environ.setdefault("AUTH_PROVIDER", "dev")
os.environ.setdefault("STORAGE_PROVIDER", "local")
os.environ.setdefault("STORAGE_LOCAL_ROOT", tempfile.mkdtemp())

from app import mx  # noqa: E402


def _port() -> int:
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


def test_mx_has_no_auth_mechanisms():
    assert set(mx.SERVER_KWARGS["auth_exclude_mechanism"]) == {"LOGIN", "PLAIN"}
    port = _port()
    # auth_require_tls=False — как после STARTTLS: обычный SMTP в этот момент объявил бы AUTH
    kw = {**mx.SERVER_KWARGS, "auth_require_tls": False}
    ctl = mx.MxController(mx.Handler(), hostname="127.0.0.1", port=port, decode_data=False, server_kwargs=kw)
    ctl.start()
    try:
        with smtplib.SMTP("127.0.0.1", port, timeout=10) as c:
            code, msg = c.ehlo()
            assert code == 250 and b"AUTH" not in msg.upper()
            assert not c.has_extn("auth")
            code, _ = c.docmd("AUTH", "PLAIN AGFAYg==")
            assert code == 502
    finally:
        ctl.stop()
