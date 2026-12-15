"""Read-only dimensions of a technical row. Never persist inferred approvals."""


def axes(row, comparison, offer, contract):
    a = row.get("answer") or {}
    d = row.get("decision") or {}
    value = a.get("value") or ""
    excluded = row.get("internal") or row.get("blocked")
    if a.get("confirmation") == "Нет / 否":
        fact = "denied"
    elif not value:
        fact = "missing"
    else:
        fact = "confirmed" if a.get("confirmed") else "draft"

    reason = ""
    if excluded:
        result = "excluded"
    elif fact in ("missing", "denied"):
        result = "unavailable"
    elif row.get("derived") and row["key"].startswith("site."):
        from .tech_engineering import site_status

        result = {"match": "match", "diff": "mismatch"}.get(
            site_status(row, value), "unknown"
        )
    elif not row.get("requirement"):
        result = "no_requirement"
    else:
        result = (comparison or {}).get("result", "unknown")
        reason = (comparison or {}).get("reason", "")

    kind = d.get("kind")
    # A local retrofit or director value is not a factory response.
    proposed = d.get("final") if kind in ("director", "local") else value
    if offer and not d.get("final"):
        from .tech_composite import concise
        proposed = concise(row) or proposed
    return {
        "factory": {"status": fact, "value": value, "origin": a.get("origin")},
        "compliance": {
            "result": result,
            "reason": reason,
            "preliminary": fact == "draft" and not excluded,
        },
        "resolution": {
            "kind": kind or "pending",
            "by": d.get("by"),
            "authority": d.get("authority"),
            "offer": offer,
            "contract": contract,
            "value": proposed if offer else None,
        },
    }
