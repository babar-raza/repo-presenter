"""TC-030: the R46 frozen-code trust-proof's fixed cohort/mode manifest generator.

No network, no real ``.github/**`` dispatch -- this proves the selection and serialization
machinery only, fed synthetic :class:`CellInput` records and a disposable repo-root fixture for
the workflow-file hashing."""

from __future__ import annotations

import json
from pathlib import Path

from scripts.r46_proof_manifest import (
    MODE_FRESH,
    MODE_REPLAYED,
    CellInput,
    build_manifest,
    cells_from_registry,
    hash_workflow_files,
    load_manifest,
    select_fresh,
    serialize_manifest,
)


def _cell(
    repository: str,
    *,
    platform: str = "python",
    accepted: bool = True,
    failure_classes: tuple[str, ...] = (),
) -> CellInput:
    return CellInput(
        repository=repository,
        lane="R",
        platform=platform,
        accepted=accepted,
        known_failure_classes=failure_classes,
        pinned_upstream_revision="a" * 40,
    )


class TestSelectFresh:
    def test_every_not_yet_accepted_cell_is_always_fresh(self) -> None:
        cells = [
            _cell("org/accepted-one", accepted=True),
            _cell("org/accepted-two", accepted=True),
            _cell("org/not-yet-accepted", accepted=False),
        ]

        selected = select_fresh(cells, control_count=0)

        assert ("org/not-yet-accepted", "R") in selected
        assert "not_yet_accepted" in selected[("org/not-yet-accepted", "R")]

    def test_mandatory_rules_carry_no_numeric_cap(self) -> None:
        """Ten not-yet-accepted cells must ALL be FRESH -- no truncation to a top-N."""
        cells = [_cell(f"org/cell-{i}", accepted=False) for i in range(10)]

        selected = select_fresh(cells, control_count=0)

        assert len(selected) == 10

    def test_every_cell_with_a_known_failure_class_is_fresh(self) -> None:
        cells = [
            _cell("org/clean", accepted=True),
            _cell("org/flaky", accepted=True, failure_classes=("timeout",)),
        ]

        selected = select_fresh(cells, control_count=0)

        assert ("org/flaky", "R") in selected
        assert ("org/clean", "R") not in selected

    def test_at_least_one_cell_per_distinct_platform(self) -> None:
        cells = [
            _cell("org/py-one", platform="python", accepted=True),
            _cell("org/py-two", platform="python", accepted=True),
            _cell("org/go-one", platform="go", accepted=True),
        ]

        selected = select_fresh(cells, control_count=0)

        selected_platforms = {
            next(c.platform for c in cells if c.key == key) for key in selected
        }
        assert selected_platforms == {"python", "go"}

    def test_platform_coverage_reuses_an_already_selected_cell_when_one_exists(self) -> None:
        cells = [
            _cell("org/py-not-accepted", platform="python", accepted=False),
            _cell("org/py-accepted", platform="python", accepted=True),
        ]

        selected = select_fresh(cells, control_count=0)

        # The platform is covered by the mandatory not-yet-accepted cell; the accepted cell need
        # not also be added just to cover "python" again.
        assert ("org/py-not-accepted", "R") in selected
        assert ("org/py-accepted", "R") not in selected

    def test_positive_controls_are_small_and_deterministic(self) -> None:
        cells = [_cell(f"org/clean-{i}", accepted=True) for i in range(5)]

        first = select_fresh(cells, control_count=2)
        second = select_fresh(list(reversed(cells)), control_count=2)

        fresh_count = sum(1 for reasons in first.values() if "positive_control" in reasons)
        assert fresh_count == 2
        assert first == second  # order-independent and deterministic

    def test_replayed_is_every_cell_not_selected_fresh(self) -> None:
        cells = [
            _cell("org/not-yet-accepted", accepted=False),
            _cell("org/clean-one", accepted=True),
            _cell("org/clean-two", accepted=True),
        ]

        selected = select_fresh(cells, control_count=0)
        replayed = [c for c in cells if c.key not in selected]

        assert {c.repository for c in replayed} == {"org/clean-one", "org/clean-two"}


class TestBuildManifest:
    def test_manifest_cells_carry_the_recorded_mode(self, tmp_path: Path) -> None:
        cells = [
            _cell("org/not-yet-accepted", accepted=False),
            _cell("org/clean", accepted=True),
        ]
        workflows = tmp_path / ".github" / "workflows"
        workflows.mkdir(parents=True)
        (workflows / "present.yml").write_text("on: push\n", encoding="utf-8")
        (workflows / "recertify.yml").write_text("on: schedule\n", encoding="utf-8")

        manifest = build_manifest(cells, code_sha="f" * 40, repo_root=tmp_path, control_count=0)

        by_repo = {c["repository"]: c for c in manifest["cells"]}
        assert by_repo["org/not-yet-accepted"]["mode"] == MODE_FRESH
        assert by_repo["org/clean"]["mode"] == MODE_REPLAYED
        assert manifest["code_sha"] == "f" * 40
        assert set(manifest["workflow_file_hashes"]) == {
            ".github/workflows/present.yml",
            ".github/workflows/recertify.yml",
        }

    def test_missing_workflow_file_is_recorded_not_skipped(self, tmp_path: Path) -> None:
        manifest = build_manifest([], code_sha="f" * 40, repo_root=tmp_path)

        assert manifest["workflow_file_hashes"][".github/workflows/present.yml"] == "MISSING"


class TestHashWorkflowFiles:
    def test_hash_changes_with_content(self, tmp_path: Path) -> None:
        workflows = tmp_path / ".github" / "workflows"
        workflows.mkdir(parents=True)
        path = workflows / "present.yml"
        path.write_text("on: push\n", encoding="utf-8")
        first = hash_workflow_files(tmp_path, [Path(".github/workflows/present.yml")])
        path.write_text("on: pull_request\n", encoding="utf-8")
        second = hash_workflow_files(tmp_path, [Path(".github/workflows/present.yml")])

        assert first != second


class TestSerializeAndLoadManifest:
    def test_round_trips_byte_identically_for_identical_inputs(self, tmp_path: Path) -> None:
        cells = [_cell("org/one", accepted=False), _cell("org/two", accepted=True)]
        manifest_a = build_manifest(cells, code_sha="a" * 40, repo_root=tmp_path, control_count=0)
        manifest_b = build_manifest(
            list(reversed(cells)), code_sha="a" * 40, repo_root=tmp_path, control_count=0
        )

        path_a = serialize_manifest(manifest_a, tmp_path / "a.json")
        path_b = serialize_manifest(manifest_b, tmp_path / "b.json")

        assert path_a.read_bytes() == path_b.read_bytes()
        assert load_manifest(path_a) == manifest_a

    def test_loaded_manifest_matches_the_built_one(self, tmp_path: Path) -> None:
        cells = [_cell("org/one", accepted=True)]
        manifest = build_manifest(cells, code_sha="b" * 40, repo_root=tmp_path, control_count=0)
        path = serialize_manifest(manifest, tmp_path / "manifest.json")

        loaded = json.loads(path.read_text(encoding="utf-8"))

        assert loaded == manifest


class TestCellsFromRegistry:
    def test_reads_active_cells_and_their_platform(self, tmp_path: Path) -> None:
        registry_path = tmp_path / "registry.json"
        registry_path.write_text(
            json.dumps(
                {
                    "schema_version": 1,
                    "entries": [
                        {
                            "repository": "org/active-one",
                            "family": "one",
                            "platform": "python",
                            "ecosystem": "python",
                            "mode": "dry_run",
                            "active": True,
                            "policy_profile": "fixture",
                            "provider_identity": {
                                "provider": "github",
                                "repository_id": 1,
                                "node_id": "R_1",
                            },
                        },
                        {
                            "repository": "org/inactive",
                            "family": "two",
                            "platform": "go",
                            "ecosystem": "go",
                            "mode": "dry_run",
                            "active": False,
                            "policy_profile": "fixture",
                            "provider_identity": {
                                "provider": "github",
                                "repository_id": 2,
                                "node_id": "R_2",
                            },
                        },
                    ],
                }
            ),
            encoding="utf-8",
        )

        cells = cells_from_registry(
            registry_path, accepted_repositories=["org/active-one"]
        )

        assert len(cells) == 1
        assert cells[0].repository == "org/active-one"
        assert cells[0].platform == "python"
        assert cells[0].accepted is True
