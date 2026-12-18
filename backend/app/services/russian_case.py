"""Дательный падеж для блока адресата письма («кому»): должность и ФИО.

Правила покрывают типовые деловые должности и русские фамилии, имена, отчества. Результат — подсказка:
в форме письма поля «Кому» редактируемые, человек проверяет падеж перед регистрацией.
"""
from __future__ import annotations

import re

_ADJ_M = re.compile(r"(?i)(ый|ой)$")
_ADJ_SOFT = re.compile(r"(?i)(ий)$")
_ADJ_F = re.compile(r"(?i)(ая)$")
_ADJ_F_SOFT = re.compile(r"(?i)(яя)$")


def _keep_case(src: str, dst: str) -> str:
    return dst.upper() if src.isupper() and len(src) > 1 else dst


def _adjective(word: str) -> str | None:
    """Прилагательное или причастие мужского/женского рода → дательный; None — не прилагательное."""
    w = word.lower()
    if _ADJ_M.search(w):
        return word[:-2] + _keep_case(word[-2:], "ому")
    if _ADJ_SOFT.search(w) and len(w) > 3:
        stem = w[:-2]
        # «главный» → ый; «управляющий», «ведущий», «старший» → ему; «технический» (к/г/х) → ому
        return word[:-2] + _keep_case(word[-2:], "ому" if stem[-1] in "кгх" else "ему")
    if _ADJ_F.search(w) and len(w) > 3:
        return word[:-2] + _keep_case(word[-2:], "ой")
    if _ADJ_F_SOFT.search(w) and len(w) > 3:
        return word[:-2] + _keep_case(word[-2:], "ей")
    return None


def _noun(word: str) -> str:
    """Существительное мужского рода (должности) → дательный."""
    w = word.lower()
    if w.endswith("ь"):
        return word[:-1] + "ю"
    if w.endswith("й"):
        return word[:-1] + "ю"
    if w.endswith(("а", "я")):
        return word[:-1] + "е"
    if w[-1:] in "бвгджзклмнпрстфхцчшщ":
        return word + "у"
    return word


def position_dative(position: str) -> str:
    """«Генеральный директор» → «Генеральному директору»; «начальник отдела снабжения» → «Начальнику отдела снабжения».
    Склоняются начальные прилагательные и первое существительное; остальное (родительный падеж, «по …») — без изменений."""
    text = " ".join((position or "").split())
    if not text:
        return ""
    words = text.split(" ")
    first = words[0].lower().strip(",.")
    if re.search(r"(ому|ему|ой|ей|у|ю)$", first) and not _ADJ_M.search(first):   # уже «кому»
        return text[:1].upper() + text[1:]
    out: list[str] = []
    i = 0
    while i < len(words):
        w = words[i]
        core = re.match(r"^([А-Яа-яЁё-]+)(.*)$", w)
        if not core:
            break
        base, tail = core.group(1), core.group(2)
        adj = _adjective(base) if "-" not in base else None
        if adj is not None:
            out.append(adj + tail)
            i += 1
            continue
        if "-" in base:   # «инженер-конструктор» → «инженеру-конструктору»
            out.append("-".join(_noun(p) for p in base.split("-")) + tail)
        else:
            out.append(_noun(base) + tail)
        i += 1
        break
    res = " ".join(out + words[i:])
    return res[:1].upper() + res[1:]


_INITIALS = re.compile(r"^(?:[А-ЯЁ]\.\s?){1,2}$")
_WORD = re.compile(r"^[А-ЯЁ][а-яё]+(?:-[А-ЯЁ][а-яё]+)?$")


def _female_by_surname(s: str) -> bool | None:
    w = s.lower()
    if w.endswith(("ова", "ева", "ёва", "ина", "ына", "ская", "цкая", "ая")):
        return True
    if w.endswith(("ов", "ев", "ёв", "ин", "ын", "ский", "цкий", "ой", "ый", "ий")):
        return False
    return None


def _surname(s: str, female: bool) -> str:
    w = s.lower()
    if re.search(r"(ово|аго|яго|ых|их|ко|енко|о|е|и|у|ю|ы|э)$", w):   # несклоняемые
        return s
    if female:
        if w.endswith(("ова", "ева", "ёва", "ина", "ына")):
            return s[:-1] + "ой"
        if w.endswith("ая"):
            return s[:-2] + "ой"
        if w.endswith("я"):
            return s[:-1] + "е"
        if w.endswith("а"):
            return s[:-1] + "е"
        return s   # «Шевчук», «Гоголь» у женщин не склоняются
    if w.endswith(("ский", "цкий")):
        return s[:-2] + "ому"
    if w.endswith(("ой", "ый")):
        return s[:-2] + "ому"
    if w.endswith("ий"):
        return s[:-2] + "ему"
    if w.endswith(("ь", "й")):
        return s[:-1] + "ю"
    if w.endswith("а"):
        return s[:-1] + "е"
    if w.endswith("я"):
        return s[:-1] + "е"
    if w[-1:] in "бвгджзклмнпрстфхцчшщ":
        return s + "у"
    return s


def name_dative(name: str) -> str:
    """ФИО → «кому» в форме «Фамилия И.О.»: «Петров Сергей Викторович» → «Петрову С.В.», «С.В. Петрова» → «Петровой С.В.»,
    «Иванов И.И.» → «Иванову И.И.». Незнакомую запись возвращает без изменений."""
    text = " ".join((name or "").replace(".", ". ").split()).replace(". ", ".").strip()
    if not text:
        return ""
    parts = re.findall(r"[А-ЯЁ]\.|[А-ЯЁа-яё-]+", text)
    initials = "".join(p for p in parts if _INITIALS.match(p))
    words = [p for p in parts if not _INITIALS.match(p)]
    if not words or not all(_WORD.match(w) for w in words) or len(words) > 3:
        return " ".join((name or "").split())
    if len(words) == 1:   # «Петров И.И.» / «И.И. Петров»
        surname, first, patr = words[0], "", ""
    elif len(words) == 2:   # «Петров Сергей»
        surname, first, patr = words[0], words[1], ""
    else:
        surname, first, patr = words
    if re.search(r"(?i)(ову|еву|ину|ыну|ому|ему|овой|евой|иной)$", surname):   # уже «кому»
        dat_surname = surname
    else:
        female = None
        if patr:
            female = patr.lower().endswith(("вна", "чна", "шна"))
        if female is None:
            female = _female_by_surname(surname)
        if female is None and first:
            female = first.lower().endswith(("а", "я")) and first.lower() not in ("никита", "илья", "фома", "кузьма", "лука", "савва")
        dat_surname = _surname(surname, bool(female))
    if first:
        initials = first[0] + "." + (patr[0] + "." if patr else "")
    return f"{dat_surname} {initials}".strip()

