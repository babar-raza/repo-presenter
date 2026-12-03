"""TC-032: the retroactive recompute script (scripts/recompute_canary_evidence.py) -- pure logic
over injected record files and seal history, no network, no key, no "905/427" assertion (the
card's own instruction: those figures could not be reproduced and are never asserted here)."""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path
from types import SimpleNamespace

from repo_presenter.acceptance.record import CONTENT_BOUND, DIGEST_MISMATCH, candidate_sha256

ROOT = Path(__file__).resolve().parents[2]
_SPEC = importlib.util.spec_from_file_location(
    "recompute_canary_evidence", ROOT / "scripts" / "recompute_canary_evidence.py"
)
recompute = importlib.util.module_from_spec(_SPEC)
sys.modules[_SPEC.name] = recompute
_SPEC.loader.exec_module(recompute)

REPO = "aspose-pdf-foss/Aspose.PDF-FOSS-for-Cpp"
REVISION = "a" * 40


def _doc(*records: dict) -> bytes:
    return json.dumps({"schema": recompute.SCHEMA, "dry_run": False, "records": list(records)}).encode()


def _raw(case_id: str = "c0", **over) -> dict:
    base = {"case_id": case_id, "repository": REPO, "lane": "L", "revision": REVISION, "role": "clean_control"}
    return {**base, **over}


def _seal(readme: bytes | None, bundle: Path | None, revision: str = REVISION, error: str = "") -> SimpleNamespace:
    return SimpleNamespace(revision=revision, readme=readme, bundle=bundle, error=error)


def _bundle(tmp_path: Path, name: str, *, canaries=None, with_canaries_key: bool = True) -> Path:
    bundle = tmp_path / name
    bundle.mkdir()
    manifest = {"schema_version": 2, "lane": "L", "repository": REPO, "revision": REVISION}
    if with_canaries_key:
        manifest["canaries"] = canaries if canaries is not None else {}
    (bundle / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    return bundle


# --- records_from_files: every real record, tagged, malformed files never abort the rest --------


def test_records_from_files_keeps_every_record_from_a_real_document():
    files = [("acceptance-record/run-1", "acceptance-records-1.json", _doc(_raw("c0"), _raw("c1")))]
    records = recompute.records_from_files(files)
    assert [r["case_id"] for r in records] == ["c0", "c1"]
    assert all(r["_branch"] == "acceptance-record/run-1" for r in records)


def test_records_from_files_skips_dry_run_and_wrong_schema_documents():
    dry_run = json.dumps({"schema": recompute.SCHEMA, "dry_run": True, "records": [_raw()]}).encode()
    wrong_schema = json.dumps({"schema": "other/1", "dry_run": False, "records": [_raw()]}).encode()
    files = [("b", "f1.json", dry_run), ("b", "f2.json", wrong_schema)]
    assert recompute.records_from_files(files) == []


def test_records_from_files_never_aborts_on_one_malformed_file():
    files = [
        ("b", "broken.json", b"not json at all {{{"),
        ("b", "good.json", _doc(_raw("c0"))),
    ]
    records = recompute.records_from_files(files)
    assert [r["case_id"] for r in records] == ["c0"]


# --- recompute_one: exactly one of RECOVERED / NOT_RUN / UNREADABLE, never silently skipped ------


def test_a_readable_bundle_with_a_real_canaries_value_is_recovered(tmp_path):
    readme = b"# Widget\n"
    bundle = _bundle(tmp_path, "b0", canaries={"duplicate_paragraph": True})
    history = {(REPO, "L"): [_seal(readme, bundle)]}
    row = recompute.recompute_one(_raw(candidate_sha256=candidate_sha256(readme)), history)
    assert row["outcome"] == recompute.OUTCOME_RECOVERED
    assert row["canaries"] == {"duplicate_paragraph": True}
    assert row["canary_binding"] == CONTENT_BOUND


def test_a_readable_bundle_predating_the_mechanism_is_not_run(tmp_path):
    bundle = _bundle(tmp_path, "b0", with_canaries_key=False)
    history = {(REPO, "L"): [_seal(b"# Widget\n", bundle)]}
    row = recompute.recompute_one(_raw(), history)
    assert row["outcome"] == recompute.OUTCOME_NOT_RUN


def test_no_matching_seal_at_all_is_unreadable_never_skipped():
    row = recompute.recompute_one(_raw(), history={})
    assert row["outcome"] == recompute.OUTCOME_UNREADABLE


def test_a_seal_with_an_error_or_no_bundle_is_unreadable():
    history = {(REPO, "L"): [_seal(None, None, error="BUNDLE: not materialized")]}
    row = recompute.recompute_one(_raw(), history)
    assert row["outcome"] == recompute.OUTCOME_UNREADABLE


def test_an_unreadable_manifest_json_is_unreadable(tmp_path):
    bundle = tmp_path / "broken"
    bundle.mkdir()
    (bundle / "manifest.json").write_text("not json {{{", encoding="utf-8")
    history = {(REPO, "L"): [_seal(b"# Widget\n", bundle)]}
    row = recompute.recompute_one(_raw(), history)
    assert row["outcome"] == recompute.OUTCOME_UNREADABLE


def test_a_matched_seal_of_other_bytes_is_reported_digest_mismatch_but_still_measured(tmp_path):
    """The cross-revision contamination case: the matched seal is readable and HAS a real
    canaries value, but it is not the bytes the original record was attested against -- reported,
    never silently trusted as if it matched."""
    bundle = _bundle(tmp_path, "b0", canaries={"duplicate_paragraph": True})
    other_readme = b"# A totally different sealed README\n"
    history = {(REPO, "L"): [_seal(other_readme, bundle)]}
    row = recompute.recompute_one(_raw(candidate_sha256=candidate_sha256(b"# Widget\n")), history)
    assert row["outcome"] == recompute.OUTCOME_RECOVERED
    assert row["canary_binding"] == DIGEST_MISMATCH


# --- recompute_all: the real measured split, every record counted exactly once ------------------


def test_recompute_all_counts_every_outcome_and_never_drops_a_record(tmp_path):
    recovered_bundle = _bundle(tmp_path, "recovered", canaries={"duplicate_paragraph": True})
    not_run_bundle = _bundle(tmp_path, "not_run", with_canaries_key=False)
    history = {
        (REPO, "L"): [_seal(b"# Widget\n", recovered_bundle)],
        ("other/repo", "L"): [_seal(b"# Other\n", not_run_bundle, revision="b" * 40)],
    }
    records = [
        _raw("c0"),
        _raw("c1", repository="other/repo", revision="b" * 40),
        _raw("c2", repository="nowhere/repo", revision="z" * 40),
    ]
    report = recompute.recompute_all(records, history)
    assert report["total_records"] == 3
    assert report["counts"] == {"RECOVERED": 1, "NOT_RUN": 1, "UNREADABLE": 1}
    assert len(report["rows"]) == 3
    assert report["schema"] == recompute.REPORT_SCHEMA


def test_recompute_all_never_asserts_the_unreproduced_external_figures(tmp_path):
    """TC-032's own instruction: the externally-reported "905/427" split could not be reproduced
    from any script or dataset in this repository, so nothing here may assert it -- only measure
    and report whatever the injected fixtures actually give."""
    bundle = _bundle(tmp_path, "b0", canaries={"duplicate_paragraph": True})
    history = {(REPO, "L"): [_seal(b"# Widget\n", bundle)]}
    report = recompute.recompute_all([_raw()], history)
    assert report["total_records"] == 1
    assert 905 not in report["counts"].values() and 427 not in report["counts"].values()


# --- main(): the CLI wires the two fetchers, writes the report, never requires network ----------


def test_main_writes_the_real_report_using_injected_fetchers_only(tmp_path):
    bundle = _bundle(tmp_path, "b0", canaries={"duplicate_paragraph": True})
    files = [("acceptance-record/run-1", "acceptance-records-1.json", _doc(_raw("c0")))]
    history = {(REPO, "L"): [_seal(b"# Widget\n", bundle)]}
    out = tmp_path / "report.json"
    code = recompute.main(
        ["--out", str(out)], fetch_records=lambda: files, fetch_history=lambda: history,
    )
    assert code == 0
    report = json.loads(out.read_text(encoding="utf-8"))
    assert report["total_records"] == 1
    assert report["rows"][0]["outcome"] == recompute.OUTCOME_RECOVERED


def test_main_never_calls_the_default_network_fetchers_when_injected(tmp_path, monkeypatch):
    def boom(*_a, **_k):
        raise AssertionError("main() reached a real network fetcher despite injection")

    monkeypatch.setattr(recompute, "_default_fetch_records", boom)
    monkeypatch.setattr(recompute, "_default_fetch_history", boom)
    code = recompute.main(
        ["--out", str(tmp_path / "out.json")], fetch_records=lambda: [], fetch_history=lambda: {},
    )
    assert code == 0
