"""Local character n-gram retrieval. No model weights or customer data leave this process."""

import math
import re
from collections import Counter, defaultdict

from . import technical_case as tc
from .tech_intake import eligible, learnable
from .tech_evidence import incompatible as mismatch


def incompatible(left, right):
    if mismatch(left, right):
        return True
    a, b = tc.norm(left), tc.norm(right)
    for term in (
        r"\bтип\b",
        r"\bмодель\b",
        r"производител|изготовител",
        r"гружен|с грузом",
        r"порожн|без груза",
        r"генератор",
        r"преобразоват|dc/dc",
        r"время заряда",
        r"длительн",
        r"пиков",
        r"напряжен",
        r"кпд",
        r"передн",
        r"задн",
        r"входн",
        r"выходн",
    ):
        if bool(re.search(term, a)) != bool(re.search(term, b)):
            return True
    return re.findall(r"\d+", a) != re.findall(r"\d+", b)


def tokens(text):
    text = re.sub(
        r"[^a-zа-я0-9一-鿿]+", " ", tc.norm(text[:250]).lower().replace("ё", "е")
    ).strip()
    return {
        w[i : i + 3]
        for token in text.split()
        if len(token) > 1
        for w in [" " + token + " "]
        for i in range(len(w) - 2)
    }


class Index:
    def __init__(self, documents):
        self.postings = defaultdict(list)
        self.features = {k: tokens(text) for k, text in documents.items()}
        for k, terms in self.features.items():
            for t in terms:
                self.postings[t].append(k)
        self.weights = {
            t: (1 + math.log((1 + len(documents)) / (1 + len(v)))) ** 2
            for t, v in self.postings.items()
        }
        self.length = {
            k: sum(self.weights[t] for t in terms) for k, terms in self.features.items()
        }

    def rank(self, title):
        terms = tokens(title)
        scores = Counter()
        for term in sorted(terms):
            for k in self.postings.get(term, ()):
                scores[k] += self.weights[term]
        length = sum(self.weights.get(t, 5) for t in terms)
        return sorted(
            (
                (round(v / math.sqrt(self.length[k] * length), 4), k)
                for k, v in scores.items()
            ),
            reverse=True,
        )


def alias_id(profile, label):
    return tc.digest([profile, tc.norm(label)])


def proposals(items, rows, profile, memory):
    targets = {
        k: r
        for k, r in rows.items()
        if eligible(k, r)
        and not r.get("decision")
        and not r.get("answer")
        and not r.get("derived")
    }
    model = Index({k: r["name"] for k, r in targets.items()})
    for x in items:
        name = x.get("name") or ""
        if (
            x.get("key")
            or x.get("internal")
            or x.get("suggestions")
            or x.get("ocr")
            or len(name) < 5
            or tc.office_only(name)
            or tc.profiles.supplier_only(name)
        ):
            continue
        if re.search(
            "выработ|условие строки|тоннел|клеть|стволу|пандус|габариты груза",
            name,
            re.I,
        ):
            continue
        key = memory.get(alias_id(profile, name))
        known = key in targets and learnable(key, targets[key], name)
        ranked = [(1, key)] if known else model.rank(name)
        choices = [
            {
                "key": k,
                "reason": "Проверенный словарь профиля"
                if known
                else "Локальный поиск · сходство названий, проверьте узел",
            }
            for score, k in ranked[:2]
            if score >= 0.64 and not incompatible(name, targets[k]["name"])
        ]
        if choices:
            x["suggestions"] = choices


def cross_links(rows):
    docs = {
        k: r
        for k, r in rows.items()
        if eligible(k, r)
        and (r.get("answer") or {}).get("value")
        and r["answer"].get("file")
        and not r.get("dependency_review")
    }
    model = Index({k: r["name"] for k, r in docs.items()})
    links = {}
    for k, r in rows.items():
        if not eligible(k, r) or r.get("answer") or r.get("decision"):
            continue
        options = [
            (v, j)
            for v, j in model.rank(r["name"])
            if v >= 0.68
            and not incompatible(r["name"], docs[j]["name"])
            and (not r.get("unit") or r.get("unit") == docs[j].get("unit"))
            and (
                r.get("section") == docs[j].get("section")
                or len(tokens(r["name"])) >= 15
            )
        ]
        if options and (len(options) == 1 or options[0][0] - options[1][0] > 0.1):
            other = docs[options[0][1]]
            links[k] = {
                "name": other["name"],
                "source": other["answer"]["file"],
                "value": other["answer"]["value"],
            }
    return links


def archive_search(db, p, s, items):
    """Search clean technical originals of this position only. Return leads, not facts."""
    from pathlib import Path
    from tempfile import TemporaryDirectory
    from hashlib import sha256
    from sqlalchemy import select
    from ..models import Attachment
    from .. import adapters
    from . import tech_sources, tech_reply
    from .file_scanner import zip_guard
    from .tech_scan import local_file

    files = db.scalars(
        select(Attachment)
        .where(
            Attachment.deal_id == p.deal_id,
            Attachment.entity == "position",
            Attachment.entity_id == p.id,
            Attachment.category == "tech_incoming",
        )
        .order_by(Attachment.uploaded_at.desc())
        .limit(101)
    ).all()
    if not files:
        return []
    docs = {}
    seen = set()
    skipped = 0
    warnings = []
    prefix = f"{s['recipient_name']} · {s['model']} · v"
    for f in files:
        if f.sha256 in seen:
            continue
        if (
            not f.comment
            or not f.comment.startswith(prefix)
            or f.scan_status != "clean"
            or not 0 < f.size <= 8000000
            or len(seen) >= 10
            or len(docs) >= 4000
        ):
            skipped += 1
            continue
        seen.add(f.sha256)
        try:
            with TemporaryDirectory() as folder:
                name = f.file_name
                ext = Path(name).suffix.lower()
                if ext not in {
                    ".doc",
                    ".docx",
                    ".xlsx",
                    ".xlsm",
                    ".xls",
                    ".csv",
                    ".eml",
                    ".txt",
                    ".pdf",
                    ".jpg",
                    ".jpeg",
                    ".png",
                    ".tif",
                    ".tiff",
                    ".webp",
                }:
                    skipped += 1
                    continue
                path = Path(folder) / ("source" + ext)
                adapters.storage().download(f.storage_path, str(path))
                if (
                    path.stat().st_size != f.size
                    or sha256(path.read_bytes()).hexdigest() != f.sha256
                ):
                    skipped += 1
                    continue
                if ext in {".xlsx", ".xlsm", ".docx"}:
                    with path.open("rb") as handle:
                        if zip_guard(handle, name):
                            skipped += 1
                            continue
                scans = []
                if ext in {".pdf", ".jpg", ".jpeg", ".png", ".tif", ".tiff", ".webp"}:
                    parts, errors = local_file(str(path), name)
                    lines = [x for x in parts if not isinstance(x, dict)]
                    if len(parts) != len(lines):
                        from .tech_review import scan_lines

                        for part in parts:
                            if isinstance(part, dict) and len(scans) < 300:
                                scans.extend(
                                    scan_lines(part, s["rows"])[: 300 - len(scans)]
                                )
                        errors = [
                            *errors,
                            dict(
                                file=name,
                                reason="Есть сканы: проверьте в разборе загрузки",
                            ),
                        ]
                else:
                    lines, errors = tech_sources.office(str(path), name, False, {})
                for issue in errors[:12]:
                    if isinstance(issue, dict):
                        warnings.append(
                            str(issue.get("file") or name)
                            + " · "
                            + str(issue.get("reason") or "Проверьте фрагмент")[:250]
                        )
                if len(errors) > 12 or len(lines) > 1500:
                    warnings.append(
                        "Превышен предел разбора или списка предупреждений: " + name
                    )
                clean, _ = tech_sources.prepare(lines[:1500], reply=True)
                parsed = tc.classify(clean, s["rows"])
                parsed.extend(scans)
                if tech_reply.checks(parsed, s["rows"], s["model"], s["profile"]).get(
                    "warning"
                ):
                    skipped += 1
                    continue
                for x in parsed:
                    if len(docs) >= 4000:
                        break
                    if (
                        not x.get("name")
                        or not x.get("value")
                        or x.get("internal")
                        or tc.office_only(x["name"])
                        or tc.profiles.supplier_only(x["name"])
                    ):
                        continue
                    docs[len(docs)] = dict(
                        name=x["name"][:180], value=x["value"][:300], source=x["file"]
                    )
        except Exception:  # noqa: BLE001 - do not expose storage details
            skipped += 1
    index = Index({k: d["name"] for k, d in docs.items()})
    hits = 0
    for item in items:
        if (
            item["kind"] not in ("missing", "partial", "conflict", "word")
            or len(tokens(item["name"])) < 6
        ):
            continue
        picks = [
            docs[k]
            for score, k in index.rank(item["name"])[:5]
            if score >= 0.72
            and docs[k]["source"] != item["source"]
            and not incompatible(item["name"], docs[k]["name"])
        ]
        if picks:
            item["leads"] = picks[:3]
            hits += 1
    return [
        f"Архив позиции: найдено строк с подсказками: {hits}. Пропущено файлов: {skipped}. Ограничение поиска: 10 файлов, 4000 фрагментов."
    ] + warnings
