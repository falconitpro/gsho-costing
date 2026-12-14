import shutil
import subprocess

from docx import Document
import pytest

from app.services import deal_spec, tech_sources, legal_source, legacy_word


def test_damaged_and_missing_converter(tmp_path, monkeypatch):
    file = tmp_path / "запрос.DOC"
    assert deal_spec.is_spec(file.name) and legal_source.is_source(file.name)
    file.write_bytes(b"invalid")
    lines, errors = tech_sources.office(file, file.name, True)
    assert not lines and "паролем" in errors[0]["reason"]
    with pytest.raises(ValueError, match="DOC"):
        deal_spec.read_text(None, None, str(file))
    file.write_bytes(bytes.fromhex("d0cf11e0a1b11ae1"))
    monkeypatch.setattr(shutil, "which", lambda _: None)
    assert "LibreOffice" in tech_sources.office(file, file.name, False)[1][0]["reason"]


def test_protected_or_unreadable(tmp_path, monkeypatch):
    file = tmp_path / "locked.doc"
    file.write_bytes(bytes.fromhex("d0cf11e0a1b11ae1"))
    monkeypatch.setattr(shutil, "which", lambda _: "/usr/bin/soffice")
    # Writer may exit successfully without output when a password is required.
    monkeypatch.setattr(subprocess, "run", lambda *args, **kwargs: None)
    with pytest.raises(legacy_word.WordError, match="паролем"):
        legacy_word.convert(file)
    assert not (tmp_path / "locked.docx").exists()


def test_flattened_table(monkeypatch):
    doc = Document()
    doc.add_paragraph("ПараметрЕд.ТЗОтвет заводаШиринамм23002250")
    monkeypatch.setattr(legacy_word, "document", lambda _: doc)
    for customer in (True, False):
        lines, errors = tech_sources.office("input.doc", "input.doc", customer)
        assert not lines and "столбцы" in errors[0]["reason"]


@pytest.mark.skipif(
    not shutil.which("soffice"),
    reason="LibreOffice Writer нужен для интеграционного теста DOC",
)
def test_real_word97_roundtrip(tmp_path):
    doc = Document()
    doc.add_paragraph("Погрузочная машина. Требуется одна единица оборудования.")
    table = doc.add_table(rows=2, cols=4)
    table.style = "Table Grid"
    doc.add_paragraph("Конец технических требований.")
    for row, values in zip(
        table.rows,
        [["Параметр", "Ед.", "ТЗ", "Ответ завода"], ["Ширина", "мм", "2300", "2250"]],
    ):
        for cell, value in zip(row.cells, values):
            cell.text = value
    doc.save(tmp_path / "test.docx")
    subprocess.run(
        [
            "soffice",
            "-env:UserInstallation=" + (tmp_path / "lo").as_uri(),
            "--headless",
            "--convert-to",
            "doc:MS Word 97",
            "test.docx",
        ],
        cwd=tmp_path,
        check=True,
        timeout=35,
    )
    original = (tmp_path / "test.doc").rename(tmp_path / "Исходный документ.DOC")
    data = original.read_bytes()
    assert data[:8] == bytes.fromhex("d0cf11e0a1b11ae1")
    for customer, target, other in [(True, "2300", "2250"), (False, "2250", "2300")]:
        lines, errors = tech_sources.office(original, original.name, customer)
        assert not errors and "Погрузочная" in lines[0][1]
        cells = [(source, value) for source, value in lines if "табл. 1" in source]
        assert len(cells) == 1 and original.name in cells[0][0]
        assert target + " мм" in cells[0][1] and all(other not in v for _, v in lines)
    text, pages = deal_spec.read_text(None, None, str(original))
    assert not pages and "2300" in text and "2250" in text
    dest = tmp_path / "copy.docx"
    assert legal_source.to_docx(str(original), str(dest))["method"] == "word"
    assert Document(dest).tables[0].cell(1, 3).text == "2250"
    assert original.read_bytes() == data
