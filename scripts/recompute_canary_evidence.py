"""TC-032: retroactive recompute -- re-open every existing acceptance-record branch's own matched
sealed bundle's ``manifest.json`` under the FIXED canary-binding logic (``run_acceptance_writer.
case_canaries`` / ``acceptance.record.acceptance_binding``) and report the REAL measured split.

This card's own purpose names the concrete, confirmed cross-contamination risk in the register:
aspose-pdf-foss/Aspose.PDF-FOSS-for-Cpp appears in M9 batches at a DIFFERENT revision than its real
Lane L production cell. The fix (``run_acceptance_writer.case_canaries``) only changes what a
NEWLY-written record carries; this script re-derives what EVERY ALREADY-WRITTEN record across every
``acceptance-record/*`` branch on the remote would have carried under that same fixed logic, so the
real effect of the fix on the existing corpus is measured, not assumed.

This card does NOT assert the externally-reported "905/427" figures -- they could not be
reproduced from any script or dataset in this repository this round. Every record gets exactly one
of three outcomes, never silently skipped:

* ``RECOVERED`` -- the matched bundle is readable and its manifest carries a real ``canaries``
  value (whatever ``acceptance_binding`` says about it is reported alongside, never asserted).
* ``NOT_RUN`` -- the matched bundle is readable but its manifest has no ``canaries`` key at all
  (sealed before the mechanism existed).
* ``UNREADABLE`` -- no bundle for this (repository, lane, revision) can be read at all (no seal,
  an unreadable manifest, or a manifest that is not valid JSON).

R10-safe by construction: this script only READS the remote's existing bundle and record refs and
WRITES (optionally) its own report file; it never edits or re-publishes an acceptance-records file.

    python -m scripts.recompute_canary_evidence [--remote origin] [--out PATH]
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import sys
from collections import Counter
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "src"))

from repo_presenter.acceptance.record import (  # noqa: E402
    CANDIDATE_DIGEST_FIELD,
    acceptance_binding,
    candidate_sha256,
)

SCHEMA = "acceptance-records/1"
REPORT_SCHEMA = "canary-evidence-recompute/1"
RECORD_BRANCH_PREFIX = "acceptance-record/"

OUTCOME_RECOVERED = "RECOVERED"
OUTCOME_NOT_RUN = "NOT_RUN"
OUTCOME_UNREADABLE = "UNREADABLE"
OUTCOMES = (OUTCOME_RECOVERED, OUTCOME_NOT_RUN, OUTCOME_UNREADABLE)

#: (branch, file name, bytes) for every acceptance-records file on a bot record branch; and
#: {(repository, lane): [seal, ...]} for every seal on every bundle ref -- the same two real
#: sources ``ops/checks/portfolio_delivery_count`` and ``repo_presenter.recertify`` already read.
RecordFetcher = Callable[[], list[tuple[str, str, bytes]]]
HistoryFetcher = Callable[[], Mapping[tuple[str, str], Sequence[Any]]]


def records_from_files(files: Sequence[tuple[str, str, bytes]]) -> list[dict[str, Any]]:
    """Every record (any role -- this is a measurement, not a re-judgment of ``audit_passed``) from
    every real (non-dry-run) ``acceptance-records/1`` document on the branches, tagged with the
    branch and file it came from. A malformed document or record contributes nothing for ITSELF;
    it never aborts reading the rest (R36: classify failures, never park on one bad file)."""
    out: list[dict[str, Any]] = []
    for branch, name, blob in files:
        try:
            document = json.loads(blob)
        except ValueError:
            continue
        if not isinstance(document, dict) or document.get("schema") != SCHEMA or document.get("dry_run") is not False:
            continue
        for record in document.get("records", []):
            if isinstance(record, dict):
                out.append({**record, "_branch": branch, "_file": name})
    return out


def _seal_digest(seal: Any) -> str | None:
    readme = getattr(seal, "readme", None)
    return None if readme is None else candidate_sha256(bytes(readme))


def recompute_one(record: Mapping[str, Any], history: Mapping[tuple[str, str], Sequence[Any]]) -> dict[str, Any]:
    """The real, freshly-measured canary outcome for one EXISTING acceptance record's matched
    bundle, under today's bundle refs -- never the value the record itself already carries (that
    value is exactly the gap this card fixes going forward; this script measures the retroactive
    effect, it does not trust the old field)."""
    repository = str(record.get("repository") or "")
    lane = str(record.get("lane") or "")
    revision = str(record.get("revision") or "")
    case_id = str(record.get("case_id") or record.get("candidate_id") or "")
    base = {
        "repository": repository, "lane": lane, "revision": revision, "case_id": case_id,
        "branch": record.get("_branch", ""), "file": record.get("_file", ""),
    }
    seals = [
        s for s in history.get((repository, lane), ())
        if getattr(s, "revision", None) == revision
        and not getattr(s, "error", "")
        and getattr(s, "bundle", None) is not None
    ]
    if not seals:
        return {**base, "outcome": OUTCOME_UNREADABLE,
                "reason": "no readable sealed bundle at this (repository, lane, revision)"}
    seal = seals[-1]
    bundle = Path(seal.bundle)
    try:
        manifest = json.loads((bundle / "manifest.json").read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        return {**base, "outcome": OUTCOME_UNREADABLE, "reason": f"{type(exc).__name__}: {exc}"}
    if not isinstance(manifest, dict):
        return {**base, "outcome": OUTCOME_UNREADABLE, "reason": "manifest.json is not a JSON object"}
    record_digest = record.get(CANDIDATE_DIGEST_FIELD)
    seal_digest = _seal_digest(seal)
    binding = acceptance_binding(record_digest, seal_digest) if seal_digest is not None else "revision_only"
    raw = manifest.get("canaries")
    if not isinstance(raw, dict) or not raw:
        return {**base, "outcome": OUTCOME_NOT_RUN, "canary_binding": binding,
                "reason": "the matched seal's manifest.json carries no canaries field "
                          "(sealed before the mechanism existed)"}
    return {
        **base, "outcome": OUTCOME_RECOVERED,
        "canaries": {str(k): bool(v) for k, v in raw.items()}, "canary_binding": binding,
    }


def recompute_all(
    records: Sequence[Mapping[str, Any]], history: Mapping[tuple[str, str], Sequence[Any]]
) -> dict[str, Any]:
    """The real measured split across every record given -- never an assumed one; every record
    gets exactly one row, counted exactly once."""
    rows = [recompute_one(record, history) for record in records]
    counts = Counter(row["outcome"] for row in rows)
    return {
        "schema": REPORT_SCHEMA,
        "total_records": len(rows),
        "counts": {outcome: counts.get(outcome, 0) for outcome in OUTCOMES},
        "rows": rows,
    }


def _default_fetch_records(remote: str) -> list[tuple[str, str, bytes]]:
    """``ops/checks/portfolio_delivery_count.fetch_record_files``, loaded the same dynamic way
    ``propose.acceptance_evidence`` already loads that module (``ops/**`` is not an importable
    package)."""
    path = REPO_ROOT / "ops" / "checks" / "portfolio_delivery_count.py"
    spec = importlib.util.spec_from_file_location("_recompute_portfolio_delivery_count", path)
    if spec is None or spec.loader is None:
        raise ImportError(f"cannot load {path}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.fetch_record_files(remote)


def _default_fetch_history(remote: str) -> Mapping[tuple[str, str], Sequence[Any]]:
    import tempfile

    from repo_presenter.core.state.bundle_store import seal_history

    scratch = Path(tempfile.mkdtemp(prefix="recompute-canary-evidence-"))
    return seal_history(remote=remote, scratch=scratch)


def main(
    argv: Sequence[str] | None = None,
    *,
    fetch_records: RecordFetcher | None = None,
    fetch_history: HistoryFetcher | None = None,
) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--remote", default="origin")
    parser.add_argument("--out", type=Path, default=None, help="write the JSON report here (also printed)")
    args = parser.parse_args(argv)

    files = (fetch_records or (lambda: _default_fetch_records(args.remote)))()
    records = records_from_files(files)
    history = (fetch_history or (lambda: _default_fetch_history(args.remote)))()
    report = recompute_all(records, history)
    text = json.dumps(report, indent=2, sort_keys=True)
    if args.out is not None:
        args.out.write_text(text, encoding="utf-8")
    print(text)
    print(
        f"recompute: {report['total_records']} records across every acceptance-record branch -- "
        + ", ".join(f"{outcome}={report['counts'][outcome]}" for outcome in OUTCOMES),
        file=sys.stderr,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
