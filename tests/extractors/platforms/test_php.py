"""The PHP plugin (TC-044, R29's sanctioned exception to the R27 architecture freeze) supplies
what is PHP's own and leaves nothing for a shared module to register - `known_ecosystems()`
discovers it purely because `php.py` sits beside the other ecosystem modules and exposes `PLUGIN`
(see `php.py`'s own module docstring for why it reads PHP's own surface rather than calling the
shared tree-sitter extractor no grammar is pinned for)."""

from __future__ import annotations

from pathlib import Path

import pytest

from repo_presenter.core.ecosystems import spec_for
from repo_presenter.core.errors import ConfigError
from repo_presenter.core.examples import ExampleCandidate
from repo_presenter.extractors.platforms import php
from repo_presenter.extractors.platforms.registry import known_ecosystems, plugin_for

COMPOSER_JSON = """{
    "name": "aspose-widget-foss/aspose.widget-foss-for-php",
    "type": "library",
    "require": {
        "php": ">=7.4",
        "ext-mbstring": "*",
        "psr/log": "^1.0"
    },
    "require-dev": {
        "phpunit/phpunit": "^9.0"
    },
    "autoload": {
        "psr-4": {
            "Aspose\\\\Widget\\\\": "src/"
        }
    },
    "autoload-dev": {
        "psr-4": {
            "Aspose\\\\Widget\\\\Tests\\\\": "tests/"
        }
    }
}
"""

WIDGET_PHP = """<?php

namespace Aspose\\Widget;

/**
 * A widget the product publishes.
 */
class Widget
{
    /**
     * Saves the widget to a file.
     */
    public function save(string $path): bool
    {
        return true;
    }

    private function internalHelper(): void
    {
    }

    public static function create(): Widget
    {
        return new Widget();
    }
}
"""

TEST_PHP = """<?php

namespace Aspose\\Widget\\Tests;

use PHPUnit\\Framework\\TestCase;
use Aspose\\Widget\\Widget;

class WidgetTest extends TestCase
{
    public function testCreate(): void
    {
        $this->assertNotNull(Widget::create());
    }
}
"""


def _package(root: Path) -> None:
    (root / "composer.json").write_text(COMPOSER_JSON, encoding="utf-8", newline="\n")
    source = root / "src"
    source.mkdir(parents=True)
    (source / "Widget.php").write_text(WIDGET_PHP, encoding="utf-8", newline="\n")
    tests = root / "tests"
    tests.mkdir(parents=True)
    (tests / "WidgetTest.php").write_text(TEST_PHP, encoding="utf-8", newline="\n")


# --- Auto-discovery (TC-044's central claim: no registration line anywhere but this file) -----


def test_php_is_discovered_by_module_name_and_registers_its_spec() -> None:
    """R29: adding PHP is adding this module beside the others. `known_ecosystems()` is a pure
    auto-discovery registry (its own docstring: "adding an ecosystem is adding its file: this
    module never lists plugins and never grows a registration line") - this asserts the property
    that discovery actually holds for `php`, never a roster this test or any other maintains."""
    assert "php" in known_ecosystems()
    assert known_ecosystems() == tuple(sorted(known_ecosystems()))
    assert plugin_for("php") is php.PLUGIN
    assert plugin_for("php") is plugin_for("php")  # resolved once, then cached
    assert spec_for("php") is php.PHP
    assert spec_for("php").registry == "Packagist"
    assert spec_for("php").floor_fact_id == "package:php_version"
    assert php.PLUGIN.manifest_globs == ("composer.json",)
    assert php.PLUGIN.source_suffixes == frozenset({".php"})


def test_unknown_ecosystem_still_fails_closed() -> None:
    """Discovering `php` changes nothing about an ecosystem that genuinely has no plugin."""
    with pytest.raises(ConfigError, match="no platform plugin registered for ecosystem 'cobol'"):
        plugin_for("cobol")


# --- detect_manifest: composer.json, never a dependency's own copy under vendor/ ---------------


def test_detect_manifest_finds_composer_json(tmp_path: Path) -> None:
    _package(tmp_path)
    assert php.PLUGIN.detect_manifest(tmp_path) == tmp_path / "composer.json"


def test_detect_manifest_ignores_a_dependencys_own_manifest_under_vendor(tmp_path: Path) -> None:
    _package(tmp_path)
    dependency = tmp_path / "vendor" / "some" / "package"
    dependency.mkdir(parents=True)
    (dependency / "composer.json").write_text('{"name": "some/package"}', encoding="utf-8")
    assert php.PLUGIN.detect_manifest(tmp_path) == tmp_path / "composer.json"


def test_detect_manifest_is_none_without_one(tmp_path: Path) -> None:
    assert php.PLUGIN.detect_manifest(tmp_path) is None


# --- manifest_facts: real composer.json JSON, not a stub ---------------------------------------


def test_manifest_facts_read_composer_json(tmp_path: Path) -> None:
    _package(tmp_path)
    manifest = tmp_path / "composer.json"
    facts = {fact.id: fact for fact in php.PLUGIN.manifest_facts(tmp_path, manifest, [])}
    assert facts["package:name"].value == "aspose-widget-foss/aspose.widget-foss-for-php"
    assert facts["install_command:composer"].value == (
        "composer require aspose-widget-foss/aspose.widget-foss-for-php"
    )
    assert facts["package:php_version"].value == "7.4"
    assert facts["dependency:psr-log"].value == "psr/log ^1.0"
    assert facts["dependency:development.phpunit-phpunit"].value == "phpunit/phpunit ^9.0"
    # The extension requirement and the `php` constraint are the runtime floor, not a dependency.
    assert "dependency:ext-mbstring" not in facts
    assert "dependency:php" not in facts


# --- surface_facts: the one check this card exists for ------------------------------------------


def test_surface_facts_extracts_real_classes_and_public_methods(tmp_path: Path) -> None:
    """A namespace-qualified class and its public methods are read from real PHP syntax (not a
    stub that always returns empty); a private method and the PHPUnit test fixture under
    `tests/` (outside the manifest's own `autoload.psr-4` source root) are both excluded."""
    _package(tmp_path)
    facts = {fact.id: fact for fact in php.PLUGIN.surface_facts(tmp_path, [])}

    widget = facts["public_symbol:aspose-widget-widget"]
    assert widget.value == "Aspose\\Widget\\Widget"
    assert widget.attributes["symbol_kind"] == "class"
    assert "widget the product publishes" in widget.attributes.get("docstring", "").lower()

    save = facts["public_symbol:aspose-widget-widget-save"]
    assert save.value == "Aspose\\Widget\\Widget::save"
    assert save.attributes["symbol_kind"] == "method"
    assert "save" in save.attributes["signature"]
    assert "$path" in save.attributes["signature"]

    create = facts["public_symbol:aspose-widget-widget-create"]
    assert create.value == "Aspose\\Widget\\Widget::create"
    assert create.attributes["symbol_kind"] == "method"

    # Negative control: a `private` method is not public API.
    assert not any(fact.value.endswith("::internalHelper") for fact in facts.values())
    # Negative control: the PHPUnit fixture under tests/ (not in `autoload.psr-4`) is not surface.
    assert not any("WidgetTest" in fact.value for fact in facts.values())
    assert not any("Tests" in fact.value for fact in facts.values())


def test_surface_facts_falls_back_to_the_whole_tree_without_a_manifest(tmp_path: Path) -> None:
    """No `composer.json` to name a `psr-4` source root is not "nothing to read" - exactly as
    `java.py`'s own `source_root` falls back to the repository root when the manifest names
    none, this plugin's `source_roots` does the same, so a real class is still found."""
    (tmp_path / "loose.php").write_text("<?php\nclass Loose {}\n", encoding="utf-8")
    facts = {fact.id: fact for fact in php.PLUGIN.surface_facts(tmp_path, [])}
    assert facts["public_symbol:loose"].value == "Loose"


# --- verify_examples: real behaviour, never a crash, honest when the toolchain is absent --------


def test_verify_examples_reports_one_receipt_per_candidate(tmp_path: Path) -> None:
    _package(tmp_path)
    candidate = ExampleCandidate(
        ordinal=1,
        language="php",
        code="use Aspose\\Widget\\Widget;\n\n$widget = Widget::create();\n",
        source_path="README.md",
        start_line=1,
        end_line=3,
        unit_id="u1",
    )
    receipts = php.PLUGIN.verify_examples(tmp_path, [], [candidate], tmp_path / "workspace")
    assert len(receipts) == 1
    assert receipts[0].outcome in ("NOT_VERIFIED", "FAILED", "EXECUTED")


def test_verify_examples_is_empty_for_no_candidates(tmp_path: Path) -> None:
    _package(tmp_path)
    assert php.PLUGIN.verify_examples(tmp_path, [], [], tmp_path / "workspace") == []


# --- format_claims / format_declarations: present, honest, never a crash -----------------------


def test_format_claims_is_the_declared_not_yet_built_empty_sequence() -> None:
    assert list(php.PLUGIN.format_claims("echo 1;\n")) == []


def test_format_declarations_reads_named_and_bare_methods(tmp_path: Path) -> None:
    _package(tmp_path)
    exporter = tmp_path / "src" / "Exporter.php"
    exporter.write_text(
        "<?php\n\nnamespace Aspose\\Widget;\n\nclass Exporter\n{\n"
        "    public function exportToCsv(string $path): void {}\n\n"
        "    /**\n     * Saves the document as a .xlsx file.\n     */\n"
        "    public function save(string $path): void {}\n}\n",
        encoding="utf-8",
        newline="\n",
    )
    declarations = php.PLUGIN.format_declarations(
        tmp_path, ["src/Widget.php", "src/Exporter.php"]
    )
    by_extension = {(d.extension, d.kind, d.direction) for d in declarations}
    assert (".csv", "registration", "output") in by_extension
    assert (".xlsx", "registration", "output") in by_extension
