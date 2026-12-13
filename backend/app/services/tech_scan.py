"""Локальное распознавание в отдельном процессе; без сетевой модели."""
import json
import os
import subprocess
import sys
from pathlib import Path


def straighten(image):
    from PIL import Image, ImageDraw
    sample = image.copy()
    sample.thumbnail((850, 1100))
    def density(im, axis):
        return list(im.resize((1, im.height) if not axis else (im.width, 1), Image.Resampling.BOX).get_flattened_data())
    def score(angle):
        profile = density(sample.rotate(angle, fillcolor=255), 0)
        return sum((255 - x) ** 3 for x in profile)
    tilt = max(range(-20, 21), key=lambda x: score(x / 10)) / 10
    if abs(tilt) < 2:
        image = image.rotate(tilt, expand=True, fillcolor=255, resample=Image.Resampling.BILINEAR)
    draw = ImageDraw.Draw(image)
    for axis in (0, 1):
        for index, value in enumerate(density(image, axis)):
            if value < 168:
                draw.line((index, 0, index, image.height) if axis else (0, index, image.width, index),
                          fill=255, width=3)
    return image


def recognize(page):
    from PIL import Image
    import pymupdf
    pix = page.get_pixmap(dpi=210, colorspace=pymupdf.csGRAY, alpha=False)
    image = straighten(Image.frombytes("L", (pix.width, pix.height), pix.samples))
    trained = os.getenv("TESSDATA_PREFIX") or next(
        (str(p.parent) for p in Path("/usr/share/tesseract-ocr").glob("*/tessdata/rus.traineddata")), "")
    languages = "rus+eng+chi_sim" if (Path(trained) / "chi_sim.traineddata").exists() else "rus+eng"
    return subprocess.run(["tesseract", "stdin", "stdout", "-l", languages, "--psm", "6"],
                          input=pgm(image),
                          capture_output=True, check=True, timeout=12).stdout.decode().strip()


def pgm(image):
    return f"P5\n{image.width} {image.height}\n255\n".encode() + image.tobytes()


def extract(path):
    import pymupdf
    pages = []
    with pymupdf.open(path) as pdf:
        if pdf.needs_pass:
            raise ValueError("encrypted")
        for page in pdf:
            if page.number >= 15:
                pages.append([16, "", False, "Лимит 15 страниц. Загрузите продолжение отдельно"])
                break
            try:
                text = page.get_text(sort=True).strip()
                scan = len(text) < 40
                if scan:
                    if page.rect.width * page.rect.height > 2500000:
                        raise ValueError("large page")
                    trained = os.getenv("TESSDATA_PREFIX") or next(
                        (str(p.parent) for p in Path("/usr/share/tesseract-ocr").glob("*/tessdata/rus.traineddata")), "")
                    if not trained or not (Path(trained) / "rus.traineddata").exists():
                        raise ValueError("missing language")
                    text = recognize(page)
                error = "Мало текста, сверьте страницу" if len(text) < 40 else ""
                if len(text) > 30000:
                    error = "Страница слишком велика, разделите файл"
                    text = ""
                pages.append([page.number + 1, text, scan, error])
            except Exception:
                pages.append([page.number + 1, "", True, "Не удалось прочитать страницу локально"])
    return pages


def local_file(path, name):
    try:
        result = subprocess.run([sys.executable, "-m", "app.services.tech_scan", path],
                                capture_output=True, timeout=45, check=True, env={**os.environ, "OMP_THREAD_LIMIT": "1"})
        pages = json.loads(result.stdout)
    except (ValueError, OSError, subprocess.SubprocessError):
        return [], [dict(file=name, reason="Локальное чтение не завершено. Разделите файл или проверьте формат")]
    lines, errors = [], []
    for page, text, scan, error in pages:
        if error:
            errors.append(dict(file=name, page=page, reason=error))
        # OCR возвращает фрагменты для проверки, а не готовые требования.
        if scan:
            for n in range(0, len(text), 3500):
                fragment = text[n:n + 3500]
                lines.append(dict(key="", name=f"Страница {page} · фрагмент {n // 3500 + 1}",
                                  value=fragment, quote=fragment, file=f"{name} · стр. {page} · OCR",
                                  ocr=True, internal=False))
        else:
            lines.extend((f"{name} · стр. {page} · {i}", x) for i, x in enumerate(text.splitlines(), 1))
    return lines, errors


if __name__ == "__main__":
    print(json.dumps(extract(sys.argv[1]), ensure_ascii=False))
