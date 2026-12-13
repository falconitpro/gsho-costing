"""Read-only shortlist. Historical equipment is never a current factory response."""

from decimal import Decimal, InvalidOperation

from . import technical_case as tc
from .tech_consistency import checks
from .tech_preflight import issues


def shortlist(s, history, factories):
    rows = s["rows"]
    excluded = set(checks(rows)) | set(issues(rows))
    required = {
        k: r
        for k, r in rows.items()
        if r.get("requirement")
        and not r.get("internal")
        and not k.startswith("id.")
        and k != "common.model"
    }
    candidates = []
    seen = set()
    for old, number, date in history:
        fid = old["recipient"]
        maker = old["manufacturer"]
        model = old["model"].strip()
        identity = (fid, maker, tc.norm(model))
        if (
            not model
            or identity in seen
            or fid not in factories
            or maker not in factories
        ):
            continue
        source = old["rows"]

        def confirmed(k, v, source=source):
            a = source.get(k, {}).get("answer") or {}
            return bool(
                a.get("confirmed") and v and tc.norm(a.get("value", "")) == tc.norm(v)
            )

        if not confirmed("common.model", model) or not confirmed(
            "id.maker", old["site_base"]["maker"]
        ):
            continue
        seen.add(identity)
        dubious = checks(source, True)
        matches = []
        deviations = []
        critical = uncertain = 0
        for key, row in required.items():
            prior = source.get(key, {})
            a = prior.get("answer") or {}
            state = "unknown"
            if (
                not key.startswith(("custom.", "position.", "site."))
                and key not in excluded
                and key not in dubious
                and not row.get("blocked")
                and not prior.get("internal")
                and not prior.get("blocked")
                and prior.get("unit") == row.get("unit")
                and a.get("confirmed")
                and a.get("evidence")
                and prior.get("decision", {}).get("kind")
                not in {"reject", "local", "alternative"}
            ):
                state = tc.status(dict(row, answer=a))
            if state in {"match", "diff"}:
                (matches if state == "match" else deviations).append(
                    {
                        "name": row["name"],
                        "value": a["value"],
                        "requirement": row["requirement"],
                        "unit": row["unit"],
                    }
                )
            if row.get("critical") and state != "match":
                critical += int(state == "diff")
                uncertain += int(state != "diff")
        if matches or deviations:
            candidates.append(
                {
                    "id": fid,
                    "maker": maker,
                    "name": factories[fid],
                    "manufacturer": factories[maker],
                    "model": model,
                    "number": number,
                    "date": date,
                    "matches": matches,
                    "deviations": deviations,
                    "critical": critical,
                    "uncertain": uncertain,
                    "unknown": len(required) - len(matches) - len(deviations),
                }
            )
    candidates.sort(
        key=lambda x: (
            bool(x["critical"]),
            x["uncertain"],
            -len(x["matches"]),
            len(x["deviations"]),
        )
    )
    return {"required": len(required), "candidates": candidates[:6]}


def positive(raw):
    try:
        n = Decimal(str(raw))
        return n if n.is_finite() and 0 < n < 10**15 else None
    except (InvalidOperation, ValueError):
        return None


def compare_bids(bids, qty):
    """Price/lead time deltas are relative to the primary, not a composite score."""
    base = bids[0]
    for bid in bids:
        summary = {}
        bid["delta"] = summary
        if bid is base:
            continue
        a, b = base.get("price"), bid.get("price")
        if a and b:
            if (
                all(a.get(k) and a[k] == b.get(k) for k in ("currency", "basis"))
                and positive(a["amount"])
                and positive(b["amount"])
            ):
                summary["cost"] = float(
                    (positive(b["amount"]) - positive(a["amount"])) * qty
                )
            else:
                summary["incomparable"] = True
        ta, tb = base["term"], bid["term"]
        unit = ta.get("unit")
        if (
            unit in ("calendar_days", "weeks", "working_days")
            and unit == tb.get("unit")
            and positive(ta.get("value"))
            and positive(tb.get("value"))
        ):
            summary["time"] = float(positive(tb["value"]) - positive(ta["value"]))
            summary["unit"] = {
                "calendar_days": "кал. дн.",
                "working_days": "раб. дн.",
                "weeks": "нед.",
            }[unit]
        summary["matched"] = bid["stats"]["matched"] - base["stats"]["matched"]
    for bid in bids:
        bid.pop("term")
    return bids
