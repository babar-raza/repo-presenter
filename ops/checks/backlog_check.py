#!/usr/bin/env python
"""Owner ruling R40 (docs/R40_BACKLOG.md): the backlog's integrity is checked, not trusted.

Every item in project/backlog.yaml has an id, a title, a source (never an invented requirement), a type, a priority, a
status, an implementation path and acceptance criteria; ids are unique; `done` requires non-empty evidence; every
`depends_on` names an existing item.

Silently dropped work is the failure this guards against (owner, 2026-11-13: "how to best track it"), so it also checks:
  * every task card the release-gate dashboard does not show ACCEPTED/SUPERSEDED is named by a backlog item;
  * every docs/DECISION_LOG.md entry dated on or after DECISION_LOG_RULE_FROM carries a "Backlog:" line (BL ids, or
    "none") — a follow-up written only in prose is how work was dropped;
  * staleness (report, never a CI failure): items whose `updated` date is older than their status allows
    (active 3 days, blocked 7 days — R24 re-check, open 14 days) are listed; `--strict` fails on them (the hosted
    tick prints the report).

Phase 0 extension (plan sec 3.2-3.4b, v6.5): the `done`-closure reverification bar (previously `feedback`/`defect`
only) now also covers `task`/`gap` — the two types this project's own A-N/B-N and taskcard-backed backlog items
actually use. A `done` item citing "reverified: TC-NNN" is bound to the real `ops/gatecli.py validate` rebuild
(never a bare substring match) — the cited card must be in that run's *current* effectively-accepted set, not
merely claim `accepted: true` in its own receipt (sec 3.4a: this reuses `ops/gateverify.py`'s real transitive
fixed-point computation directly, rather than re-deriving a weaker parallel check). The dependency graph is
checked for self-references and cycles, and the "next eligible" report excludes any item whose own `depends_on`
targets are not all `done`/`ACCEPTED` (sec 3.4b) rather than mixing blocked items into the eligible list. A
`last_spot_audit_at` top-level date forces a periodic owner spot-check the same way `stale()` already forces a
staleness report: `--strict` fails when more than SPOT_AUDIT_MAX_DAYS days, or more than SPOT_AUDIT_MAX_DONE new
`done` transitions, have passed since that date with no new spot-audit recorded.

This remains, deliberately, a check that something happened (a citation resolves, a card is accepted, an audit
date was bumped) — never a check that it was done honestly. That irreducible limit (sec 3.1) is why the owner's
own periodic spot-audit is the real backstop, not a replacement for one.

Exit 1 with every problem listed; exit 0 with a status summary.
"""
from __future__ import annotations

import datetime as dt
import importlib.util
import re
import subprocess
import sys
from collections import Counter
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]
BACKLOG = ROOT / "project" / "backlog.yaml"
STATE = ROOT / "project" / "state.yaml"
DECISION_LOG = ROOT / "docs" / "DECISION_LOG.md"
GATECLI = ROOT / "ops" / "gatecli.py"
DECISION_LOG_RULE_FROM = dt.date(2026, 11, 14)
STALE_AFTER_DAYS = {"active": 3, "blocked": 7, "open": 14}
SEED_DATE = dt.date(2026, 11, 13)  # items without `updated` were last verified by the 2026-11-13 reconciliation
STATUSES = {"open", "active", "blocked", "deferred", "done"}
TYPES = {"requirement", "task", "defect", "feedback", "gap", "debt", "blocked"}
PRIORITIES = {"P0", "P1", "P2", "P3"}
REQUIRED = ("id", "title", "type", "source", "priority", "status", "implementation_path", "acceptance")
REVERIFY_TYPES = ("feedback", "defect", "task", "gap")  # widened, v6.5 Phase 0: these are the two
# types the project's own A-N/B-N and taskcard-backed items actually use, previously left out
LEGACY_REVERIFY_TYPES = ("feedback", "defect")  # already hard-enforced before this round; unchanged
WIDENED_REVERIFY_TYPES = ("task", "gap")  # newly covered, v6.5 Phase 0 -- grandfathered, below
PHASE0_LANDING_DATE = dt.date(2026, 12, 3)  # sec 3.4a's historical-migration cutoff: the widened
# bar is a hard FAIL only for a `done` transition on/after this date; a pre-existing `task`/`gap`
# item closed before Phase 0 landed is reported NEEDS_REVERIFICATION (soft), never reopened en masse.
SPOT_AUDIT_MAX_DAYS = 10
SPOT_AUDIT_MAX_DONE = 15
_TASKCARD_ID = re.compile(r"\bTC-\d+[a-z]?\b")
_REVERIFIED = re.compile(r"reverified", re.I)


def problems(doc: dict) -> list[str]:
    found: list[str] = []
    items = doc.get("items") or []
    ids = [str(i.get("id")) for i in items]
    for dup, n in Counter(ids).items():
        if n > 1:
            found.append(f"duplicate id {dup}")
    known = set(ids)
    for item in items:
        iid = item.get("id", "?")
        for key in REQUIRED:
            if not str(item.get(key) or "").strip():
                found.append(f"{iid}: missing {key}")
        if item.get("status") not in STATUSES:
            found.append(f"{iid}: status {item.get('status')!r} not in {sorted(STATUSES)}")
        if item.get("type") not in TYPES:
            found.append(f"{iid}: type {item.get('type')!r} not in {sorted(TYPES)}")
        if item.get("priority") not in PRIORITIES:
            found.append(f"{iid}: priority {item.get('priority')!r} not in {sorted(PRIORITIES)}")
        if item.get("status") == "done" and not item.get("evidence"):
            found.append(f"{iid}: done without evidence (R40 req 7)")
        if (item.get("status") == "done" and item.get("type") in LEGACY_REVERIFY_TYPES
                and not any(_REVERIFIED.search(str(e)) for e in item.get("evidence") or [])):
            found.append(f"{iid}: a {item.get('type')} item is done only with portfolio-wide re-verification evidence "
                         "('reverified: <run id>, lane R x/y, lane L x/y', or 'reverified: TC-NNN') (R41)")
        elif (item.get("status") == "done" and item.get("type") in WIDENED_REVERIFY_TYPES
                and not any(_REVERIFIED.search(str(e)) for e in item.get("evidence") or [])):
            updated = _safe_date(item.get("updated"))
            if updated is not None and updated >= PHASE0_LANDING_DATE:
                found.append(f"{iid}: a {item.get('type')} item is done only with portfolio-wide re-verification "
                             "evidence ('reverified: <run id>, lane R x/y, lane L x/y', or 'reverified: TC-NNN') "
                             "(R41, sec 3.4a widened bar)")
            # else: a pre-existing done item closed before Phase 0 landed -- grandfathered (sec 3.4a);
            # surfaced as a soft NEEDS_REVERIFICATION finding by needs_reverification_migration() instead.
        for dep in item.get("depends_on") or []:
            if dep not in known:
                found.append(f"{iid}: depends_on unknown item {dep}")
            elif dep == iid:
                found.append(f"{iid}: depends_on itself")
    found.extend(_dependency_cycles(items))
    return found


def _dependency_cycles(items: list[dict]) -> list[str]:
    """DFS cycle detection over `depends_on` (sec 3.4b) — the exists-check above already confirms
    every edge resolves to a real id; this additionally confirms the graph those edges form has no
    cycle. Reports each cycle once, by its lowest-id member, never once per node on the cycle."""
    edges = {str(i.get("id")): list(i.get("depends_on") or []) for i in items}
    found: list[str] = []
    seen_cycle_members: set[str] = set()
    WHITE, GRAY, BLACK = 0, 1, 2
    color = {cid: WHITE for cid in edges}

    def visit(cid: str, path: list[str]) -> None:
        color[cid] = GRAY
        path.append(cid)
        for dep in edges.get(cid, []):
            if dep not in color:
                continue  # unknown-id case already reported by the caller
            if color[dep] == GRAY:
                cycle = path[path.index(dep):] + [dep]
                if not seen_cycle_members.intersection(cycle):
                    found.append(f"dependency cycle: {' -> '.join(cycle)}")
                    seen_cycle_members.update(cycle)
            elif color[dep] == WHITE:
                visit(dep, path)
        path.pop()
        color[cid] = BLACK

    for cid in sorted(edges):
        if color[cid] == WHITE:
            visit(cid, [])
    return found


def _accepted_card_ids() -> set[str] | None:
    """The real, current effectively-accepted taskcard set, from `ops/gatecli.py validate`'s own
    stdout (sec 3.4a) — reusing ops/gateverify.py's transitive fixed-point computation directly,
    the same one every taskcard review already trusts, never a second, weaker receipt read. `None`
    means the real check could not run (e.g. no Python/PyYAML in this environment) and the caller
    must report that as UNVERIFIED rather than silently passing or failing."""
    if not GATECLI.exists():
        return None
    try:
        proc = subprocess.run(
            [sys.executable, str(GATECLI), "validate"],
            cwd=ROOT, capture_output=True, text=True, timeout=120,
        )
    except Exception:  # noqa: BLE001 -- an unreadable gate is not a pass
        return None
    accepted: set[str] = set()
    for line in (proc.stdout or "").splitlines():
        line = line.strip()
        if line.startswith("validate:") or not line:
            continue
        # cmd_validate prints "  {id}: {status}" (optionally "... (blocker: ...)") per row
        m = re.match(r"^([A-Za-z0-9_-]+):\s*(\S+)", line)
        if m and m.group(2) == "ACCEPTED":
            accepted.add(m.group(1))
    return accepted


def reverification_binding(items: list[dict], accepted_ids: set[str] | None) -> list[str]:
    """A `done` item's "reverified: TC-NNN" claim is checked against the real, current
    `gatecli.py validate` rebuild, not taken on the backlog item's own word (sec 3.4a). A card the
    rebuild does not currently list ACCEPTED (STALE_RECEIPT, INCOHERENT_RECEIPT,
    AWAITING_PREREQUISITE, SUPERSEDED, ...) fails this exactly like a missing receipt would."""
    found: list[str] = []
    cited_cards: dict[str, list[str]] = {}
    for item in items:
        if item.get("status") != "done" or item.get("type") not in REVERIFY_TYPES:
            continue
        for e in item.get("evidence") or []:
            if not _REVERIFIED.search(str(e)):
                continue
            for cid in _TASKCARD_ID.findall(str(e)):
                cited_cards.setdefault(cid, []).append(str(item.get("id")))
    if not cited_cards:
        return found
    if accepted_ids is None:
        return [f"UNVERIFIED: could not run `ops/gatecli.py validate` to bind {sorted(cited_cards)} "
                "to real card state -- re-run once the gate is reachable"]
    for cid, backlog_ids in cited_cards.items():
        if cid not in accepted_ids:
            for bid in backlog_ids:
                found.append(f"{bid}: cites 'reverified: {cid}', but gatecli.py validate does not "
                             f"currently list {cid} as ACCEPTED (R41/sec 3.4a)")
    return found


def propagate_needs_reverification(items: list[dict], invalid_ids: set[str]) -> list[str]:
    """If a `done` item's own reverification binding just failed, every OTHER `done` item that
    `depends_on` it, transitively, no longer stands on sound ground either (sec 3.4b) -- the same
    forward propagation `ops/gateverify.compute_rows` already does for formal cards, applied here to
    the routine-tier graph. Reporting only: this never rewrites `status` in backlog.yaml itself, the
    same restraint this whole script already applies everywhere else (it checks, it does not fix)."""
    if not invalid_ids:
        return []
    by_id = {str(i.get("id")): i for i in items}
    depends_on = {cid: list(i.get("depends_on") or []) for cid, i in by_id.items()}
    tainted = set(invalid_ids)
    changed = True
    while changed:
        changed = False
        for cid, deps in depends_on.items():
            if cid in tainted:
                continue
            if by_id[cid].get("status") == "done" and any(d in tainted for d in deps):
                tainted.add(cid)
                changed = True
    newly = tainted - invalid_ids
    return [f"{cid}: done, but depends_on a transitively-invalid item ({sorted(set(depends_on[cid]) & tainted)}) "
            "-- NEEDS_REVERIFICATION, not reopened automatically (sec 3.4b)" for cid in sorted(newly)]


def spot_audit_due(doc: dict, today: dt.date) -> list[str]:
    """Forces a periodic owner spot-check to occur (sec 3.4), the structural twin of `stale()`:
    never claims the audit was rigorous, only that one is overdue. `last_spot_audit_at` is a
    top-level backlog.yaml key (not per-item), seeded once; done_since counts `done` items whose
    `updated` is on or after that date, a proxy for "how much has closed since the last spot-check"."""
    raw = doc.get("last_spot_audit_at")
    if not raw:
        return ["last_spot_audit_at is not set in project/backlog.yaml -- seed it once (sec 3.4)"]
    try:
        last = dt.date.fromisoformat(str(raw))
    except ValueError:
        return [f"last_spot_audit_at {raw!r} is not a date"]
    found = []
    age = (today - last).days
    if age > SPOT_AUDIT_MAX_DAYS:
        found.append(f"spot-audit overdue: last_spot_audit_at {last} is {age} days ago (> {SPOT_AUDIT_MAX_DAYS})")
    done_since = sum(
        1 for i in doc.get("items") or []
        if i.get("status") == "done" and _safe_date(i.get("updated")) and _safe_date(i.get("updated")) >= last
    )
    if done_since > SPOT_AUDIT_MAX_DONE:
        found.append(f"spot-audit overdue: {done_since} items closed since last_spot_audit_at {last} "
                     f"(> {SPOT_AUDIT_MAX_DONE})")
    return found


def needs_reverification_migration(items: list[dict]) -> list[str]:
    """Report-only (sec 3.4a historical migration): a pre-existing `done` task/gap item (closed
    before PHASE0_LANDING_DATE) that lacks 'reverified' evidence is flagged for a human to pick up
    on next touch, never silently reopened en masse on the day this bar widened."""
    found = []
    for item in items:
        if (item.get("status") == "done" and item.get("type") in WIDENED_REVERIFY_TYPES
                and not any(_REVERIFIED.search(str(e)) for e in item.get("evidence") or [])):
            updated = _safe_date(item.get("updated"))
            if updated is None or updated < PHASE0_LANDING_DATE:
                found.append(f"{item.get('id')}: pre-existing done {item.get('type')} item without "
                             "'reverified' evidence -- NEEDS_REVERIFICATION on next touch (sec 3.4a)")
    return found


def _safe_date(raw) -> dt.date | None:
    try:
        return dt.date.fromisoformat(str(raw)) if raw else None
    except ValueError:
        return None


def _text(item: dict) -> str:
    return " ".join(str(v) for v in item.values())


def untracked_cards(doc: dict, state: dict) -> list[str]:
    """Task cards not ACCEPTED/SUPERSEDED on the dashboard that no backlog item names."""
    cards = ((state or {}).get("release_gate_dashboard") or {}).get("cards") or []
    open_cards = [c["id"] for c in cards if c.get("status") not in ("ACCEPTED", "SUPERSEDED")]
    corpus = " ".join(_text(i) for i in doc.get("items") or [])
    return [f"task card {cid} is {next(c['status'] for c in cards if c['id'] == cid)} but no backlog item names it"
            for cid in open_cards if not re.search(rf"\b{re.escape(cid)}\b", corpus)]


_ENTRY = re.compile(r"^## (\d{4}-\d{2}-\d{2})\b.*$", re.M)


def untracked_decisions(log: str) -> list[str]:
    """Decision-log entries on/after the rule date without a "Backlog:" line."""
    found = []
    heads = list(_ENTRY.finditer(log))
    for n, head in enumerate(heads):
        day = dt.date.fromisoformat(head.group(1))
        if day < DECISION_LOG_RULE_FROM:
            continue
        body = log[head.end(): heads[n + 1].start() if n + 1 < len(heads) else len(log)]
        if not re.search(r"^\s*\**Backlog:?\**:?\s*\S", body, re.M):
            found.append(f"decision-log entry '{head.group(0)[3:80]}' has no 'Backlog:' line (BL ids or 'none')")
    return found


def stale(doc: dict, today: dt.date) -> list[str]:
    found = []
    for item in doc.get("items") or []:
        limit = STALE_AFTER_DAYS.get(item.get("status"))
        if limit is None:
            continue
        raw = item.get("updated")
        try:
            day = dt.date.fromisoformat(str(raw)) if raw else SEED_DATE
        except ValueError:
            found.append(f"{item.get('id')}: updated {raw!r} is not a date")
            continue
        if (today - day).days > limit:
            found.append(f"{item.get('id')} [{item.get('priority')}] {item.get('status')} since {day} (> {limit} days): {str(item.get('title'))[:80]}")
    return found


_SHA = re.compile(r"\b[0-9a-f]{7,40}\b")


def unlanded_done(doc: dict, is_ancestor) -> list[str]:
    """A `done` item that cites a commit not in this history claims work that never landed (the 2026-11-13
    reconciliation found four "done" branches that existed only locally)."""
    found = []
    for item in doc.get("items") or []:
        if item.get("status") != "done":
            continue
        for sha in _SHA.findall(" ".join(str(e) for e in item.get("evidence") or [])):
            if not any(ch.isalpha() for ch in sha) or not any(ch.isdigit() for ch in sha):
                continue  # a plain number or word, not a commit id
            verdict = is_ancestor(sha)
            if verdict is False:
                found.append(f"{item.get('id')}: done, but cited commit {sha} is not in this history (not landed)")
    return found


def _git_is_ancestor(sha: str):
    import subprocess  # noqa: PLC0415

    known = subprocess.run(["git", "cat-file", "-e", f"{sha}^{{commit}}"], cwd=ROOT, capture_output=True)
    if known.returncode != 0:
        return None  # unknown object here (e.g. another repository's commit): not judged
    return subprocess.run(["git", "merge-base", "--is-ancestor", sha, "HEAD"], cwd=ROOT, capture_output=True).returncode == 0


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    strict, report = "--strict" in argv, "--report" in argv
    doc = yaml.safe_load(BACKLOG.read_text(encoding="utf-8")) or {}
    items = doc.get("items") or []
    state = yaml.safe_load(STATE.read_text(encoding="utf-8")) if STATE.exists() else {}
    found = problems(doc) + untracked_cards(doc, state) + unlanded_done(doc, _git_is_ancestor)
    if DECISION_LOG.exists():
        found += untracked_decisions(DECISION_LOG.read_text(encoding="utf-8"))

    accepted_ids = _accepted_card_ids()
    binding_problems = reverification_binding(items, accepted_ids)
    found += binding_problems
    invalid_ids = {p.split(":", 1)[0] for p in binding_problems if ":" in p and not p.startswith("UNVERIFIED")}
    found += propagate_needs_reverification(items, invalid_ids)

    old = stale(doc, dt.date.today())
    spot_audit = spot_audit_due(doc, dt.date.today())
    needs_migration = needs_reverification_migration(items)
    if strict:
        found += [f"stale: {s}" for s in old]
        found += [f"spot-audit: {s}" for s in spot_audit]
    if found:
        print("FAIL:\n  " + "\n  ".join(found))
        return 1
    counts = Counter(i["status"] for i in items)
    print("OK: " + ", ".join(f"{k}={counts[k]}" for k in sorted(counts)))
    if report or old:
        print(f"stale ({len(old)}):" + ("".join(f"\n  {s}" for s in old) if old else " none"))
    if report or spot_audit:
        print(f"spot-audit ({len(spot_audit)}):" + ("".join(f"\n  {s}" for s in spot_audit) if spot_audit else " none"))
    if report or needs_migration:
        print(f"needs-reverification ({len(needs_migration)}):" + (
            "".join(f"\n  {s}" for s in needs_migration) if needs_migration else " none"))
    if report:
        done_or_accepted = {i["id"] for i in items if i.get("status") == "done"} | (accepted_ids or set())
        elig = [i for i in items if i.get("status") in ("open", "active")]
        nxt, blocked_on = [], []
        for i in elig:
            unmet = [d for d in (i.get("depends_on") or []) if d not in done_or_accepted]
            (blocked_on if unmet else nxt).append((i, unmet))
        nxt.sort(key=lambda t: (t[0].get("priority", "P9"), t[0].get("status") != "active", t[0].get("id")))
        print("next eligible:" + "".join(
            f"\n  {i['id']} [{i['priority']}] {i['status']}: {str(i['title'])[:90]}" for i, _ in nxt[:8]))
        if blocked_on:
            print("blocked on an unmet dependency (sec 3.4b -- excluded from 'next eligible' above):" + "".join(
                f"\n  {i['id']} [{i['priority']}]: blocked on {unmet}" for i, unmet in blocked_on[:8]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
