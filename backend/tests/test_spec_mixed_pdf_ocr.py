"""PDF: первая страница — текст, вторая — скан. Скан распознаётся и не теряется."""
import pymupdf
from PIL import Image

from app.services import deal_spec as ds


class _R:
    def __init__(self, t):
        self.text = t


class _LLM:
    calls = 0

    def vision(self, prompt, imgs):
        _LLM.calls += 1
        assert len(imgs) == 1 and imgs[0][0] == "image/jpeg"
        return _R("1.1. Глубина бурения шпура за один заход не менее 4,0 м.")


def _pdf(path, scan=True):
    doc = pymupdf.open()
    p = doc.new_page()
    p.insert_text((40, 60), "Technical specification for a drill rig, requirements on page 2. " * 4, fontsize=6)
    if scan:
        img = path.parent / "s.png"
        Image.new("L", (600, 800), 250).save(img)
        doc.new_page().insert_image(pymupdf.Rect(0, 0, 595, 842), filename=str(img))
    doc.save(path)


def test_scan_page_is_ocr_and_kept_in_order(tmp_path, monkeypatch):
    from app.services import ai_gateway
    monkeypatch.setattr(ai_gateway, "llm_for", lambda db, uid, task: _LLM())
    f = tmp_path / "tz.pdf"
    _pdf(f)
    assert ds.scan_pages(str(f)) == [1]
    text, pages = ds.read_text(None, None, str(f))
    assert pages == 1 and _LLM.calls == 1
    assert text.index("Technical specification") < text.index("[Страница 2, распознано со скана]") < text.index("не менее 4,0 м")


def test_text_only_pdf_does_not_call_ocr(tmp_path, monkeypatch):
    from app.services import ai_gateway
    monkeypatch.setattr(ai_gateway, "llm_for", lambda *a: (_ for _ in ()).throw(AssertionError("OCR не нужен")))
    f = tmp_path / "tz.pdf"
    _pdf(f, scan=False)
    text, pages = ds.read_text(None, None, str(f))
    assert pages == 0 and "Technical specification" in text
