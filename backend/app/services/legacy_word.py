"""Локальное чтение бинарных документов Word 97–2003 без изменения оригинала."""

from io import BytesIO
from pathlib import Path
import os
import shutil
import subprocess
import tempfile
import threading
from zipfile import ZipFile, BadZipFile

from .file_scanner import zip_guard

_slots = threading.BoundedSemaphore(2)
_message = (
    "DOC не прочитан. Проверьте формат Word 97–2003, целостность и защиту паролем."
)


class WordError(ValueError):
    pass


def convert(path):
    src = Path(path)
    if src.stat().st_size > 32 * 1024 * 1024:
        raise WordError("DOC больше 32 МБ. Разделите документ.")
    with src.open("rb") as stream:
        if stream.read(8) != bytes.fromhex("d0cf11e0a1b11ae1"):
            raise WordError(_message)
    exe = shutil.which("soffice") or shutil.which("libreoffice")
    if not exe:
        raise WordError("На сервере недоступно чтение DOC. Нужен LibreOffice Writer.")
    if not _slots.acquire(timeout=10):
        raise WordError("Обработчик DOC занят. Повторите через минуту.")
    try:
        with tempfile.TemporaryDirectory(prefix="word-") as root:
            tmp = Path(root)
            profile = tmp / "profile"
            user = profile / "user"
            user.mkdir(parents=True)
            (user / "registrymodifications.xcu").write_text(
                '<oor:items xmlns:oor="http://openoffice.org/2001/registry">'
                '<item oor:path="/org.openoffice.Office.Common/Security/Scripting">'
                '<prop oor:name="MacroSecurityLevel" oor:op="fuse"><value>3</value></prop>'
                '<prop oor:name="DisableMacrosExecution" oor:op="fuse"><value>true</value></prop>'
                "</item></oor:items>",
                encoding="utf-8",
            )
            shutil.copyfile(src, tmp / "source.doc")
            subprocess.run(
                [
                    exe,
                    "-env:UserInstallation=" + profile.as_uri(),
                    "--headless",
                    "--nologo",
                    "--norestore",
                    "--nodefault",
                    "--infilter=MS Word 97",
                    "--convert-to",
                    "docx:Office Open XML Text",
                    "--outdir",
                    root,
                    "source.doc",
                ],
                cwd=root,
                timeout=35,
                check=True,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                env={
                    "HOME": root,
                    "TMPDIR": root,
                    "LANG": "C.UTF-8",
                    "PATH": os.defpath,
                },
            )
            out = tmp / "source.docx"
            if not out.is_file() or out.stat().st_size > 40 * 1024 * 1024:
                raise WordError(_message)
            data = out.read_bytes()
            if zip_guard(BytesIO(data), out.name):
                raise WordError(
                    "Результат чтения DOC слишком велик. Разделите документ."
                )
            with ZipFile(BytesIO(data)) as z:
                if "word/document.xml" not in z.namelist():
                    raise WordError(_message)
            return data
    except subprocess.TimeoutExpired as exc:
        raise WordError("Истекло время чтения DOC. Разделите документ.") from exc
    except (OSError, subprocess.SubprocessError, BadZipFile) as exc:
        raise WordError(_message) from exc
    finally:
        _slots.release()


def document(path):
    from docx import Document

    return Document(BytesIO(convert(path)))
