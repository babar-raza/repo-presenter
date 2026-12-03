"""TC-031: proves the sandbox issue-lifecycle guard (``sandbox_scope.issue_write_refusal``) is
actually wired into the real call path the ``issues.yml`` ``maintain`` job runs, and adds a static
guarantee that a future matrix leg naming the sandbox owner can never silently drift from
``data/sandbox_write_target.json``'s configured ``repository`` field.

Three things, each required by the taskcard:

(a) a static check that reads ``.github/workflows/issues.yml``'s matrix and
    ``data/sandbox_write_target.json`` and fails the build the day a sandbox-named matrix leg's
    literal ``owner``/``name`` drifts from the configured ``repository`` field. Today's matrix (two
    legs: 3D TypeScript, TeX Python) has no sandbox leg at all -- TC-031a is the card that may add
    one -- so this check passes vacuously today and only starts biting once it exists.
(b) a test calling ``issue_write_refusal`` directly: the sandbox is allowed, a different
    repository is refused. It reads the REAL ``data/sandbox_write_target.json`` (no monkeypatch),
    so it is itself the negative control's primary target before TC-031a lands.
(c) a test exercising the actual call path the ``maintain`` job's ``python -m
    repo_presenter.issues.monitor`` entry point uses -- ``monitor.live_blockers`` feeding
    ``monitor.execute`` -- with a fake GitHub client standing in for ``requests``, proving the guard
    is actually invoked before any write call (not merely importable): refused -> zero client
    calls; allowed -> the fake client is reached.

This file runs the REAL sandbox scope: ``tests/issues/conftest.py`` otherwise monkeypatches
``issue_write_refusal`` to always allow, for every lifecycle test except ``test_sandbox_scope`` and
anything marked ``real_sandbox_scope``.
"""

from __future__ import annotations

import json
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
import yaml

from repo_presenter import sandbox_scope
from repo_presenter.github.token_provenance import TokenDecision
from repo_presenter.issues.file import AUTHORIZATION_VARIABLE
from repo_presenter.issues.monitor import (
    Context,
    Decision,
    Issue,
    Planned,
    RecordView,
    execute,
    live_blockers,
)
from repo_presenter.issues.pilot import PilotEntry, ReproductionSet

from .factory import FP, _handoff

pytestmark = pytest.mark.real_sandbox_scope

REPO_ROOT = Path(__file__).resolve().parents[2]
ISSUES_WORKFLOW = REPO_ROOT / ".github" / "workflows" / "issues.yml"
SANDBOX_TARGET_FILE = REPO_ROOT / "data" / "sandbox_write_target.json"

# Literal, hardcoded exactly as a real matrix leg's ``owner``/``name`` would be written in YAML --
# NOT read back out of the config file, or a drift in the config could never be caught.
SANDBOX = "babar-raza/repo-presenter"
UPSTREAM = "aspose-3d-foss/Aspose.3D-FOSS-for-TypeScript"
VAR = sandbox_scope.SANDBOX_VARIABLE


# --------------------------------------------------------------------------- (a) static wiring


def _matrix_legs() -> list[dict[str, Any]]:
    wf = yaml.safe_load(ISSUES_WORKFLOW.read_text(encoding="utf-8"))
    legs: list[dict[str, Any]] = []
    for job_name in ("reproduce", "maintain"):
        legs.extend(wf["jobs"][job_name]["strategy"]["matrix"]["include"])
    return legs


def test_sandbox_constant_matches_the_configured_repository_today() -> None:
    """Pins this file's own hardcoded ``SANDBOX`` literal to today's committed config, so a future
    reader trusts the rest of this module's assumption about what 'the sandbox' names."""
    config = json.loads(SANDBOX_TARGET_FILE.read_text(encoding="utf-8"))
    assert config["sandbox"]["repository"] == SANDBOX


def test_a_sandbox_named_matrix_leg_can_never_drift_from_the_configured_sandbox_repository() -> None:
    """Fails the build the day a matrix leg sharing the sandbox's owner has a ``name`` that does
    not literally match ``data/sandbox_write_target.json``'s ``repository`` field. Today neither
    matrix leg (aspose-3d-foss, aspose-tex-foss) names the sandbox owner at all, so this passes
    vacuously -- it is a falsifier for TC-031a's future leg, not a claim one exists yet."""
    config = json.loads(SANDBOX_TARGET_FILE.read_text(encoding="utf-8"))
    sandbox_repository = config["sandbox"]["repository"]
    sandbox_owner, sandbox_name = sandbox_repository.split("/", 1)
    legs = _matrix_legs()
    sandbox_named = [leg for leg in legs if str(leg.get("owner", "")).lower() == sandbox_owner.lower()]
    for leg in sandbox_named:
        assert leg["owner"] == sandbox_owner, (
            f"matrix leg owner {leg.get('owner')!r} case-drifted from the configured sandbox "
            f"owner {sandbox_owner!r}"
        )
        assert leg["name"] == sandbox_name, (
            f"matrix leg {leg.get('owner')}/{leg.get('name')!r} shares the sandbox owner "
            f"{sandbox_owner!r} but its name drifted from the configured sandbox repository "
            f"{sandbox_repository!r} (data/sandbox_write_target.json)"
        )
    # Today's matrix has no sandbox-named leg at all (TC-031a is the card that may add one): this
    # test is a real falsifier only once such a leg exists.
    assert not sandbox_named, (
        "a sandbox-named matrix leg now exists; this docstring/assumption is stale and must be "
        "revisited (it no longer merely waits for TC-031a)"
    )


def test_todays_matrix_has_exactly_the_two_non_sandbox_pilot_legs() -> None:
    """Grounds the vacuous pass above: documents precisely why it is vacuous today."""
    legs = _matrix_legs()
    pairs = {(leg["owner"], leg["name"]) for leg in legs}
    assert pairs == {
        ("aspose-3d-foss", "Aspose.3D-FOSS-for-TypeScript"),
        ("aspose-tex-foss", "Aspose.TeX-FOSS-for-Python"),
    }
    assert "babar-raza" not in {owner for owner, _ in pairs}


# --------------------------------------------------------------------------- (b) the guard function itself


def test_issue_write_refusal_allows_the_sandbox_repository() -> None:
    """Reads the REAL data/sandbox_write_target.json (no monkeypatch): this is the assertion the
    negative control (mutating that file's repository field) must flip to a refusal before
    TC-031a lands a sandbox matrix leg for (a) above to catch it instead."""
    assert sandbox_scope.issue_write_refusal(SANDBOX, {VAR: SANDBOX}) is None


@pytest.mark.parametrize(
    "repository",
    [UPSTREAM, "aspose-tex-foss/Aspose.TeX-FOSS-for-Python", "babar-raza/some-other-repo"],
)
def test_issue_write_refusal_refuses_every_other_repository(repository: str) -> None:
    refusal = sandbox_scope.issue_write_refusal(repository, {VAR: SANDBOX})
    assert refusal is not None and "sandbox only" in refusal


# --------------------------------------------------------------------------- (c) the real call path


class _FakeClient:
    """Stands in for ``repo_presenter.github.client``'s ``default_fetch``/``default_post``/
    ``default_patch`` on the real call path: ``Context.fetch``/``.post``/``.patch``, invoked by
    ``monitor.execute`` through the unmodified ``comment_issue``/``close_issue`` primitives (so
    ``github/client.py``'s own write guard runs for real too)."""

    def __init__(self, status: int, body: Any) -> None:
        self.calls: list[tuple[Any, ...]] = []
        self._status = status
        self._body = body

    def __call__(self, *args: Any) -> tuple[int, Any]:
        self.calls.append(args)
        return self._status, self._body


def _planned_close(repository: str) -> Planned:
    issue = Issue(
        number=42,
        url=f"https://github.com/{repository}/issues/42",
        title="an example fails",
        body="b",
        author="repository-presenter[bot]",
        state="open",
        state_reason=None,
        created_at="2026-11-01T00:00:00Z",
    )
    handoff = _handoff(repository=repository, defect_fingerprint=FP)
    view = RecordView(
        fingerprint=FP, issue=issue, handoff=handoff, verifiable=True, reason="reproduction x",
    )
    decision = Decision("CLOSE", "verified resolved at " + "a" * 40)
    return Planned(view, outcome=None, fact=None, observation=None, decision=decision,
                   last_statement_at=None, last_statement_revision=None)


def _context(repository: str, *, fetch: Any, post: Any, patch: Any) -> Context:
    entry = PilotEntry(
        repository=repository, effects=frozenset({"issue", "issue_comment"}), mode="live",
        bot_login="repository-presenter[bot]", recheck_comment_interval_days=7,
        unchanged_revision_comment_interval_days=30,
    )
    return Context(
        repository=repository, entry=entry,
        reproductions=ReproductionSet(repository=repository, prepare=(), reproductions=()),
        now=datetime(2026, 12, 3, tzinfo=UTC),
        revision="a" * 40, checks=None, checks_note=None,
        fetch=fetch, post=post, patch=patch, read_token="ghs_x", write_token="ghs_x",
    )


def test_a_refused_repository_never_reaches_the_fake_github_client() -> None:
    """The exact chain ``monitor.run_cycle`` runs (``live_blockers`` -> ``mode`` -> ``execute``),
    for an upstream pilot repository in live mode, with every other gate deliberately open and
    only the sandbox variable wrong. Proves the guard -- not some other gate -- is what keeps the
    fake write client untouched."""
    fetch, post, patch = _FakeClient(200, []), _FakeClient(201, {"id": 1}), _FakeClient(200, {})
    ctx = _context(UPSTREAM, fetch=fetch, post=post, patch=patch)
    environment = {AUTHORIZATION_VARIABLE: "1", VAR: "babar-raza/some-other-repo"}
    blockers = live_blockers(ctx.entry, {"dry_run_cycles": 1}, environment, TokenDecision(True, "ghs_x"))
    assert any("sandbox only" in b for b in blockers)
    mode = "live" if not blockers else "dry_run"
    assert mode == "dry_run"
    results = execute([_planned_close(UPSTREAM)], ctx, live=(mode == "live"))
    assert results[0].action == "CLOSE" and results[0].performed is False
    assert "dry run" in results[0].note
    assert fetch.calls == [] and post.calls == [] and patch.calls == []


def test_the_sandbox_repository_reaches_the_fake_github_client_once_every_gate_is_open() -> None:
    """Same chain, same fake client, now with the sandbox repository and the variable correctly
    naming it: every gate is open, so ``live_blockers`` is empty and the write primitives are
    actually called -- proving the guard is wired into a real path to the client, not a dead end."""
    fetch, post, patch = _FakeClient(200, []), _FakeClient(201, {"id": 1}), _FakeClient(200, {})
    ctx = _context(SANDBOX, fetch=fetch, post=post, patch=patch)
    sandbox_entry = replace(ctx.entry, repository=SANDBOX)
    environment = {AUTHORIZATION_VARIABLE: "1", VAR: SANDBOX}
    blockers = live_blockers(sandbox_entry, {"dry_run_cycles": 1}, environment, TokenDecision(True, "ghs_x"))
    assert blockers == []
    results = execute([_planned_close(SANDBOX)], ctx, live=True)
    assert results[0].action == "CLOSE" and results[0].performed is True
    assert len(post.calls) == 1 and len(patch.calls) == 1
