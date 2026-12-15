"""Bounded local previews. OCR digits are search hints, not dimensions."""

import base64
import io
import os
import re
import subprocess
import time
import zipfile
from pathlib import Path


def inspect(path, name, remaining):
    from PIL import Image

    from .tech_scan import pgm

    result, errors = [], []
    until = time.monotonic() + 16
    try:
        with zipfile.ZipFile(path) as z:
            media = [i for i in z.infolist() if i.filename.startswith("xl/media/")]
            for entry in media:
                label = name + " · " + Path(entry.filename).name
                if len(result) >= remaining or time.monotonic() > until:
                    errors.append(
                        {
                            "file": name,
                            "reason": "Остались непросмотренные вложения. Откройте оригинал.",
                        }
                    )
                    break
                try:
                    if entry.file_size > 6_000_000:
                        raise ValueError()
                    im = Image.open(io.BytesIO(z.read(entry)), formats=["PNG", "JPEG"])
                    if im.width * im.height > 10_000_000:
                        raise ValueError()
                    if max(im.size) < 300:
                        errors.append(
                            {
                                "file": label,
                                "reason": "Малое изображение, проверьте оригинал",
                            }
                        )
                        continue
                    im.thumbnail((2200, 2200))
                    rgb = Image.new("RGB", im.size, "white")
                    rgba = im.convert("RGBA")
                    rgb.paste(rgba, mask=rgba.getchannel("A"))
                    buf = io.BytesIO()
                    rgb.save(buf, "JPEG", quality=87)
                    nums = []
                    gray = rgb.convert("L")
                    for angle, scale in ((0, 1), (270, 1), (90, 1), (270, 2), (90, 2)):
                        if time.monotonic() > until:
                            break
                        try:
                            view = gray.rotate(angle, expand=True, fillcolor=255)
                            if scale > 1 and view.width * view.height <= 2_500_000:
                                view = view.resize(
                                    (view.width * scale, view.height * scale),
                                    Image.Resampling.LANCZOS,
                                )
                            text = subprocess.run(
                                [
                                    "tesseract",
                                    "stdin",
                                    "stdout",
                                    "--psm",
                                    "11",
                                    "-l",
                                    "eng",
                                ],
                                input=pgm(view),
                                capture_output=True,
                                env={**os.environ, "OMP_THREAD_LIMIT": "1"},
                                check=True,
                                timeout=4,
                            ).stdout.decode()
                            nums.extend(re.findall(r"(?<![\d.,])\d{3,5}(?!\d)", text))
                        except (OSError, subprocess.SubprocessError):
                            break
                    value = " · ".join(dict.fromkeys(nums))[:1200]
                    result.append(
                        {
                            "file": label + " · OCR",
                            "name": "Вложение Excel · проверьте вид, выносные линии и единицы",
                            "image": base64.b64encode(buf.getvalue()).decode(),
                            "value": value,
                            "quote": value,
                            "ocr": True,
                            "internal": False,
                            "key": "",
                            "drawing": True,
                        }
                    )
                    if not value:
                        errors.append(
                            {
                                "file": label,
                                "reason": "Размеры не распознаны. Проверьте изображение вручную.",
                            }
                        )
                except (OSError, ValueError, Image.DecompressionBombError):
                    errors.append(
                        {
                            "file": label,
                            "reason": "Откройте непрочитанное вложение в оригинале",
                        }
                    )
    except (OSError, ValueError, zipfile.BadZipFile, RuntimeError, KeyError):
        errors.append({"file": name, "reason": "Не удалось проверить вложения Excel"})
    return result, errors


def hints(scans, items, rows):
    for scan in scans:
        if not scan.get("drawing"):
            continue
        values = set(map(int, re.findall(r"\d+", scan["value"])))
        notes = []
        for row in rows.values():
            if row.get("internal") or row.get("blocked"):
                continue
            name = row["name"].lower()
            if not (
                "поднятым кузовом" in name or "просвет" in name or "шарнир" in name
            ):
                continue
            target = re.search(r"(\d{3,5})\s*мм", row.get("requirement", ""))
            if not target:
                continue
            n = int(target[1])
            near = sorted(v for v in values if abs(n - v) <= n * 0.04)
            if not near:
                continue
            note = (
                f"{row['name']}: ТЗ {n} мм; близкие числа на изображении: "
                + ", ".join(map(str, near))
            )
            for x in items:
                if (
                    x.get("key") == row["key"]
                    and x["file"].split(" · ")[0] == scan["file"].split(" · ")[0]
                ):
                    note += "; таблица: " + x["value"][:100]
                    x["note"] = (
                        (x.get("note") or "")
                        + " Сверить точку измерения по схеме: "
                        + ", ".join(map(str, near))
                        + ". Не подтверждено."
                    ).strip()
            notes.append(note)
        scan["checks"] = notes
