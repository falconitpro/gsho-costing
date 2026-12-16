"""Bounded, job-local recovery. Never serialize input, model values or group keys."""

import json
import re
from collections import Counter, defaultdict, deque
from dataclasses import dataclass, field
from time import monotonic

from ..adapters.llm import LLMBadAnswer, LLMProviderError, LLMNotConfigured


class DuplicateKey(ValueError):
    pass


def strict_json(text):
    def unique(pairs):
        result = dict(pairs)
        if len(result) != len(pairs):
            raise DuplicateKey()
        return result

    text = (text or "").strip()
    fence = re.fullmatch(r"```(?:json)?\s*(.*?)\s*```", text, re.S)
    try:
        return json.loads(fence[1] if fence else text, object_pairs_hook=unique)
    except DuplicateKey:
        raise
    except (ValueError, RecursionError):
        raise LLMBadAnswer("JSON_INVALID") from None


@dataclass
class Checked:
    count: int | None = None
    good: dict = field(default_factory=dict)
    bad: dict = field(default_factory=dict)
    violations: Counter = field(default_factory=Counter)
    unsafe: bool = False

    def reject(self, reason, index=None):
        self.violations[reason] += 1
        if index is not None:
            self.bad[index] = reason
        return self

    def invalid(self, reason):
        self.unsafe = True
        return self.reject(reason)


def integer(x, size):
    return type(x) is int and 0 <= x < size


def tagged_choices(raw, tags, size):
    """Only the current request's opaque tags can bind answers to groups."""
    out = Checked()
    if (
        not isinstance(raw, dict)
        or set(raw) != {"choices"}
        or not isinstance(raw["choices"], list)
    ):
        return out.invalid("ENVELOPE_INVALID")
    answers = raw["choices"]
    out.count = len(answers)
    seen = defaultdict(list)
    for row in answers:
        if (
            not isinstance(row, list)
            or not row
            or not isinstance(row[0], str)
            or row[0] not in tags
        ):
            out.reject("INDEX_INVALID")
        else:
            seen[row[0]].append(row)
    if not seen:
        return out.invalid("ALIGNMENT_UNSAFE")
    for i, tag in enumerate(tags):
        matches = seen[tag]
        if not matches:
            out.reject("INDEX_MISSING", i)
        elif len(matches) != 1:
            out.reject("INDEX_DUPLICATE", i)
        elif len(matches[0]) != 2:
            out.reject("ROW_SHAPE", i)
        elif type(matches[0][1]) is not int:
            out.reject("VALUE_TYPE", i)
        elif not integer(matches[0][1], size):
            out.reject("CHOICE_RANGE", i)
        else:
            out.good[i] = matches[0][1]
    return out


def validate(raw, batch, stage):
    out = Checked()
    name = "rows" if stage == "codes" else "choices"
    if (
        not isinstance(raw, dict)
        or set(raw) != {name}
        or not isinstance(raw[name], list)
    ):
        return out.invalid("ENVELOPE_INVALID")
    rows = raw[name]
    n = len(batch)
    out.count = len(rows)
    if stage != "codes":
        from .tech_semantics import TIPS

        if len(rows) != n:
            return out.invalid("LENGTH_MISMATCH")
        for i, value in enumerate(rows):
            if type(value) is not int:
                out.reject("VALUE_TYPE", i)
            elif not integer(value, len(TIPS)):
                out.reject("CHOICE_RANGE", i)
            else:
                out.good[i] = value
        return out

    from .tech_pilot import CHECKS, COMMERCIAL

    seen = defaultdict(list)
    for row in rows:
        if not isinstance(row, list) or not row:
            out.reject("ROW_SHAPE")
        elif type(row[0]) is not int:
            out.reject("INDEX_INVALID")
        else:
            seen[row[0]].append(row)
            if not integer(row[0], n):
                out.reject("INDEX_INVALID")
    if (
        (n in seen and 0 not in seen)
        or (-1 in seen and n - 1 not in seen)
        or (n and len(seen) == n and min(seen) != 0 and max(seen) - min(seen) == n - 1)
    ):
        return out.invalid("ALIGNMENT_UNSAFE")
    for i, flags in enumerate(batch):
        matches = seen[i]
        if not matches:
            out.reject("INDEX_MISSING", i)
        elif len(matches) > 1:
            out.reject("INDEX_DUPLICATE", i)
        elif len(matches[0]) != 4:
            out.reject("ROW_SHAPE", i)
        elif any(type(v) is not int for v in matches[0]):
            out.reject("VALUE_TYPE", i)
        else:
            _, q, c, t = matches[0]
            if q not in flags[-1]:
                out.reject("QUESTION_FORBIDDEN", i)
            elif not integer(c, len(COMMERCIAL)):
                out.reject("COMMERCIAL_RANGE", i)
            elif not integer(t, len(CHECKS)):
                out.reject("CHECK_RANGE", i)
            else:
                out.good[i] = [q, c, t]
    return out


def timed(model, timeout):
    from .tech_choices import Traced

    if isinstance(model, Traced):
        model.timeout = timeout
    return model


def split(keys, many):
    if len(keys) == 1 or not many:
        return [keys]
    mid = (len(keys) + 1) // 2
    return [keys[:mid], keys[mid:]]


class Recovery:
    def __init__(self, enabled=False, clock=monotonic):
        self.clock = clock
        self.enabled = enabled
        self.extra = 0
        self.remaining = 90.0
        self.stopped = None
        self.sequence = 0
        self.depth = 0
        self.reserve_used = False
        self.checkpoint = None
        self.report = dict(version=1, stages={}, events=[], omitted=0)

    def limit(self):
        if self.extra >= 8:
            return "LIMIT_REACHED"
        if self.remaining <= 0:
            return "DEADLINE"
        return None

    def run(self, stage, pending, cached, invoke, cap=None):
        width = 40 if stage == "codes" else 32
        stats = dict(
            eligible=len(pending) + cached,
            cached=cached,
            primaryCalls=0,
            extraCalls=0,
            recovered=0,
            violations=Counter(),
        )
        self.report["stages"][stage] = stats
        planned = list(pending)[:cap]
        final = dict.fromkeys(list(pending)[len(planned) :], "STAGE_CAP")
        first = {}
        accepted = {}
        attempted = set()
        queue = deque(
            (planned[i : i + width], None, 0) for i in range(0, len(planned), width)
        )
        while queue:
            keys, parent, depth = queue.popleft()
            reason = self.stopped or (self.limit() if depth else None)
            if reason:
                final.update(dict.fromkeys(keys, reason))
                continue
            self.sequence += 1
            seq = self.sequence
            data = [pending[k] for k in keys]
            self.depth = depth
            self.reserve_used = False
            start = self.clock()
            try:
                raw = invoke(data, self.remaining if depth else None)
                result = raw if isinstance(raw, Checked) else validate(raw, data, stage)
            except DuplicateKey:
                result = Checked().invalid("ENVELOPE_INVALID")
            except LLMBadAnswer:
                result = Checked().invalid("JSON_INVALID")
            except LLMNotConfigured:
                self.stopped = "PROVIDER_BLOCKED"
                result = Checked().invalid(self.stopped)
            except (LLMProviderError, TimeoutError, ConnectionError):
                self.stopped = "TRANSPORT_ERROR"
                result = Checked().invalid(self.stopped)
            elapsed = max(0, self.clock() - start)
            if self.stopped != "PROVIDER_BLOCKED":
                attempted.update(keys)
                stats["extraCalls" if depth else "primaryCalls"] += 1
                if self.reserve_used:
                    stats["reserveCalls"] = stats.get("reserveCalls", 0) + 1
                if depth:
                    self.extra += 1
                    self.remaining -= elapsed
            stats["violations"].update(result.violations)
            missing = []
            for i, k in enumerate(keys):
                if i in result.good:
                    accepted[k] = result.good[i]
                    stats["recovered"] += int(bool(depth))
                    continue
                missing.append(k)
                reason = result.bad.get(i) or next(reversed(result.violations))
                first.setdefault(k, reason)
                final[k] = reason
            for i in result.good:
                final.pop(keys[i], None)
            if self.checkpoint and result.good:
                self.checkpoint(stage, {keys[i]: v for i, v in result.good.items()})
            if len(self.report["events"]) < 100:
                self.report["events"].append(
                    dict(
                        stage=stage,
                        reserve=self.reserve_used,
                        batch=seq,
                        parent=parent,
                        depth=depth,
                        attempt=depth + 1,
                        expected=len(keys),
                        actual=result.count,
                        accepted=len(result.good),
                        rejected=len(missing),
                        violations=dict(result.violations),
                        indices=[i for i, k in enumerate(keys) if k in missing][:40],
                        ms=int(elapsed * 1000),
                        status=self.stopped
                        or (
                            "rejected"
                            if not result.good
                            else "partial"
                            if missing
                            else "ok"
                        ),
                    )
                )
            else:
                self.report["omitted"] += 1
            if missing and self.enabled and not self.stopped:
                if depth >= 2:
                    final.update(dict.fromkeys(missing, "RETRY_EXHAUSTED"))
                else:
                    for part in split(
                        missing, depth or result.unsafe or len(missing) * 2 >= len(keys)
                    ):
                        queue.append((part, seq, depth + 1))
        stats.update(
            fresh=len(accepted),
            unresolved=len(attempted) - len(accepted),
            notAttempted=len(pending) - len(attempted),
            finalReasons=Counter(final.values()),
            initialReasons=Counter(first.get(k, v) for k, v in final.items()),
            # Ordinals only, never a technical key, hash or source cell.
            gaps=[
                dict(ordinal=i, initial=first.get(k, final[k]), reason=final[k])
                for i, k in enumerate(pending)
                if k in final
            ],
        )
        return accepted
