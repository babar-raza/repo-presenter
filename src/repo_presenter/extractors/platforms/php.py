"""The PHP platform plugin: identity from ``composer.json``, surface from static PHP declarations.

R29's sanctioned exception to the R27 architecture freeze: "a PHP extractor is needed... the one
sanctioned exception to the freeze: add a PHP platform plugin in the existing plugin pattern,
nothing broader." Nothing elsewhere in the facts stage changes - ``platforms/registry.py``'s
``known_ecosystems()`` discovers this module purely because it sits beside the other ecosystem
modules and exposes ``PLUGIN``; adding PHP is adding this file and its two companions, never a
registration line.

No tree-sitter grammar is pinned for PHP (``core/grammars.py::GRAMMARS`` lists cpp/csharp/go/
java/python/rust/typescript only, confirmed), so unlike Java or .NET this plugin never calls the
shared ``extractors/surface/extractor.py`` engine. It reads PHP's own surface with its own text
reader instead: a ``namespace`` declaration opens the symbol prefix every class, interface, trait
and enum beneath it carries; a top-level class-like declaration is public by PHP's own language
rule (PHP has no "private class"); a method is public when it carries no ``private``/``protected``
modifier, since PHP's own default visibility for an unmarked method is public. Likewise
``manifest_facts`` never calls the vendored ``extractors/surface/manifest.py`` reader - it is keyed
by platform name internally (Python's ``requires_python``, .NET's ``min_framework``, ...) and
knows nothing of ``composer.json`` - so this module parses Composer's manifest directly as the
JSON it is, including its own ``autoload.psr-4`` declaration, which is the one place a Composer
package states which directory is the published surface and which (``tests/``, ``samples/``) is
not.

``verify_examples`` (``php_examples.py``) runs each README example with ``php -l`` and, only when
the snippet itself names the product's own namespace, loads it against the product's own
autoloader; a machine without a ``php`` binary on PATH answers NOT_VERIFIED, never CONTRADICTED -
"we could not check" is not "we checked and it is false". ``format_declarations``
(``php_format_declarations.py``) reads the product's own named export/import methods and bare
load/save dispatch, following the same named-method idiom ``go_format_declarations.py`` reads for
Go, which is the closest existing precedent to PHP's own camelCase method-name convention.

New engineering throughout; there is nothing to port, since the old repository-presenter project
never had a PHP plugin.
"""

from __future__ import annotations

import json
import re
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from repo_presenter.core.ecosystems import SPECS, EcosystemSpec, SuiteFileRule
from repo_presenter.core.examples import (
    ExampleCandidate,
    ExampleReceipt,
    FormatClaim,
    FormatDeclaration,
)
from repo_presenter.core.facts import Evidence, Fact, fact_id
from repo_presenter.core.probes import ProbeRecord
from repo_presenter.extractors.platforms.php_examples import verify_php_examples
from repo_presenter.extractors.platforms.php_format_declarations import (
    format_declarations as php_format_declarations,
)
from repo_presenter.extractors.surface.registry import observe, repository_of

PHP = EcosystemSpec(
    ecosystem="php",
    language="PHP",
    fence="php",
    registry="Packagist",
    install_fact_id="install_command:composer",
    version_badge=(
        "[![Packagist](https://img.shields.io/packagist/v/{package}.svg)]"
        "(https://packagist.org/packages/{package})"
    ),
    example_timeout_seconds=60.0,
    install_timeout_seconds=180.0,
    fence_aliases=frozenset({"php"}),
    floor_fact_id="package:php_version",
    floor_label="PHP",
    floor_declaration="require.php",
    floor_is_minimum=True,
    manifest_globs=("composer.json",),
    source_suffixes=frozenset({".php"}),
    # A PHPUnit test case either extends TestCase or, less often, carries its attribute; the file
    # name alone (`FooTest.php`, legacy `TestFoo.php`) is Composer/PHPUnit convention, not proof.
    suite_files=SuiteFileRule(
        name=r"Test\.php$|^Test[A-Z_]\w*\.php$",
        marker=r"\bextends\s+(?:\\?PHPUnit\\Framework\\)?TestCase\b"
        r"|\buse\s+PHPUnit\\Framework\\Attributes\\Test\b",
    ),
)
# Adding an ecosystem is a spec, a verifier and a negative control, never an edit to a shared file
# - so the spec is declared beside the plugin that owns it and registered on import, exactly as
# every other plugin's own spec is (java.py's JAVA, net.py... this module follows nodejs.py/go.py,
# which also declare their own EcosystemSpec beside the plugin rather than in core/ecosystems.py).
SPECS.setdefault(PHP.ecosystem, PHP)

# Build output, version control and Composer's own dependency cache carry copies of a manifest or
# a class declaration that is not the product's own.
_IGNORED_DIRECTORIES = frozenset({"vendor", ".git", "node_modules", "build", "dist", "cache"})
_NOT_THE_PRODUCT = frozenset(
    {"samples", "sample", "examples", "example", "demo", "demos", "tests", "test", "benchmarks"}
)
_DEVELOPMENT_SECTION = "require-dev"
_RUNTIME_SECTION = "require"
_PHP_REQUIREMENT_KEY = "php"
_EXTENSION_PREFIX = "ext-"
_MAX_FILE_BYTES = 2_000_000

_NAMESPACE = re.compile(r"(?m)^[ \t]*namespace\s+([A-Za-z_\x80-\xff][\w\\]*)\s*(?:\{|;)")
_TYPE_DECLARATION = re.compile(
    r"(?m)^[ \t]*(?:(?:final|abstract|readonly)\s+)*"
    r"(class|interface|trait|enum)\s+(\w+)\b[^{;]*\{"
)
_METHOD_DECLARATION = re.compile(
    r"(?m)^[ \t]*((?:(?:public|private|protected|static|final|abstract|readonly)\s+)*)"
    r"function\s+(\w+)\s*\(([^)]*)\)"
)
_VISIBILITY = re.compile(r"\b(public|private|protected)\b")
_PHP_COMMENT = re.compile(r"/\*.*?\*/|//[^\n]*", re.DOTALL)
_PHP_STRING = re.compile(r'"(?:\\.|[^"\\])*"|\'(?:\\.|[^\'\\])*\'')
_DOC_COMMENT = re.compile(r"/\*\*((?:(?!\*/).)*)\*/[ \t\r\n]*\Z", re.DOTALL)
_DOC_LINE = re.compile(r"(?m)^[ \t]*\*[ \t]?")
_PHP_VERSION = re.compile(r"\d+(?:\.\d+)*")


def _blank(match: re.Match[str]) -> str:
    """``match`` with every character but its own newlines turned to space - same length, same
    line numbers, no brace or keyword inside it left for a later scan to trip over."""
    return "".join(character if character == "\n" else " " for character in match.group(0))


def _strip_noise(text: str) -> str:
    """Comments and string bodies blanked (length and line numbers preserved) so brace counting
    and keyword matching never see one that only lives inside a string or a comment."""
    return _PHP_COMMENT.sub(_blank, _PHP_STRING.sub(_blank, text))


def _read(path: Path) -> str | None:
    try:
        if path.stat().st_size > _MAX_FILE_BYTES:
            return None
        return path.read_text(encoding="utf-8-sig", errors="replace")
    except OSError:
        return None


def _block_end(text: str, open_brace: int) -> int:
    """The index just past the ``}`` that closes the ``{`` at ``open_brace``, or ``len(text)``
    when the file is truncated or malformed and the block never closes."""
    depth = 0
    for index in range(open_brace, len(text)):
        if text[index] == "{":
            depth += 1
        elif text[index] == "}":
            depth -= 1
            if depth == 0:
                return index + 1
    return len(text)


def _doc_summary(text: str, declaration_start: int) -> str:
    """The PHPDoc summary immediately above a declaration, as plain prose; empty when nothing but
    whitespace, or something other than a doc comment, sits directly before it. ``\\Z`` in
    ``_DOC_COMMENT`` anchors the match to the exact end of ``before``, so a doc comment belonging
    to an earlier, unrelated declaration is never picked up."""
    before = text[:declaration_start]
    match = _DOC_COMMENT.search(before)
    if match is None:
        return ""
    body = _DOC_LINE.sub("", match.group(1))
    lines = [line.strip() for line in body.splitlines()]
    summary: list[str] = []
    for line in lines:
        if not line:
            if summary:
                break
            continue
        if line.startswith("@"):
            break
        summary.append(line)
    return " ".join(summary).strip()


def _namespace_at(text: str, index: int, namespaces: list[tuple[int, str]]) -> str:
    """The namespace in force at ``index``: the last ``namespace`` declaration before it."""
    current = ""
    for start, name in namespaces:
        if start > index:
            break
        current = name
    return current


def _public_methods(clean: str, body_start: int, body_end: int) -> list[tuple[str, str, int]]:
    """``(name, signature, line)`` of every public method directly in a class-like body - never
    one nested inside a closure or an anonymous class a method of this body declares.

    ``clean`` is the noise-stripped text (see ``_strip_noise``): every index here lines up with
    the original source, so the reported line number is the real one.
    """
    found: list[tuple[str, str, int]] = []
    cursor = body_start
    while True:
        match = _METHOD_DECLARATION.search(clean, cursor, body_end)
        if match is None:
            break
        # Only a method whose own brace depth is exactly one level under this body's own opening
        # brace is a direct member; one nested in a closure's body sits deeper and is skipped by
        # counting braces between this body's start and the candidate.
        depth = clean.count("{", body_start, match.start()) - clean.count(
            "}", body_start, match.start()
        )
        if depth == 0:
            modifiers = match.group(1)
            visibility = _VISIBILITY.search(modifiers)
            if visibility is None or visibility.group(1) == "public":
                name = match.group(2)
                params = " ".join(match.group(3).split())
                line = clean.count("\n", 0, match.start()) + 1
                found.append((name, f"function {name}({params})", line))
        cursor = match.end()
    return found


def _type_declarations(clean: str) -> list[tuple[str, str, int, int, int, int]]:
    """``(kind, name, declaration_start, name_start, body_start, body_end)`` of every
    class/interface/trait/enum this file declares at module scope - a top-level declaration is
    public by PHP's own rule, which has no notion of a non-public class.

    Reads ``clean`` (noise-stripped) throughout, including for the brace matching ``_block_end``
    does, so a ``{`` or ``}`` that only lives inside a string or a comment is never counted.
    """
    found: list[tuple[str, str, int, int, int, int]] = []
    for match in _TYPE_DECLARATION.finditer(clean):
        open_brace = match.end() - 1
        end = _block_end(clean, open_brace)
        found.append(
            (match.group(1), match.group(2), match.start(), match.start(2), open_brace + 1, end - 1)
        )
    return found


def _namespaces(clean: str) -> list[tuple[int, str]]:
    return sorted(
        (match.start(), match.group(1).strip("\\")) for match in _NAMESPACE.finditer(clean)
    )


def _qualify(namespace: str, name: str) -> str:
    return f"{namespace}\\{name}" if namespace else name


def _php_floor(constraint: str) -> str:
    """The lowest PHP version a `">=7.4|^8.0"`-shaped Composer constraint names, or the whole
    constraint verbatim when no version-looking token is found inside it (honest, not guessed)."""
    versions = _PHP_VERSION.findall(constraint)
    if not versions:
        return constraint.strip()

    def key(version: str) -> tuple[int, ...]:
        return tuple(int(part) for part in version.split("."))

    return min(versions, key=key)


def _read_composer(manifest: Path) -> dict[str, Any] | None:
    try:
        text = manifest.read_text(encoding="utf-8-sig")
        document = json.loads(text)
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return None
    return document if isinstance(document, dict) else None


def _psr4_directories(manifest: Path, document: dict[str, Any]) -> list[Path]:
    """The directories Composer's own ``autoload.psr-4`` maps a namespace prefix onto - the one
    place the manifest itself states which tree is the published surface."""
    autoload = document.get("autoload")
    psr4 = autoload.get("psr-4") if isinstance(autoload, dict) else None
    if not isinstance(psr4, dict):
        return []
    found: list[Path] = []
    for value in psr4.values():
        paths = value if isinstance(value, list) else [value]
        for raw in paths:
            if isinstance(raw, str) and raw.strip():
                candidate = manifest.parent / raw.strip()
                if candidate.is_dir():
                    found.append(candidate)
    return found


def _dependency_facts(document: dict[str, Any], where: str) -> list[Fact]:
    """The dependency snapshot ``require``/``require-dev`` declare; a PHP extension requirement
    (``ext-xml``) and the ``php`` constraint itself are the runtime floor, not a dependency."""
    facts: list[Fact] = []
    runtime = document.get(_RUNTIME_SECTION)
    development = document.get(_DEVELOPMENT_SECTION)
    any_runtime = False
    if isinstance(runtime, dict):
        for name, constraint in runtime.items():
            if not isinstance(name, str) or name == _PHP_REQUIREMENT_KEY:
                continue
            if name.startswith(_EXTENSION_PREFIX):
                continue
            any_runtime = True
            facts.append(
                Fact(
                    fact_id("dependency", name),
                    "dependency",
                    f"{name} {constraint}".strip(),
                    (Evidence(where, "dependency declared by `composer.json`'s `require`"),),
                )
            )
    if isinstance(development, dict):
        for name, constraint in development.items():
            if not isinstance(name, str) or name.startswith(_EXTENSION_PREFIX):
                continue
            facts.append(
                Fact(
                    fact_id("dependency", "development", name),
                    "dependency",
                    f"{name} {constraint}".strip(),
                    (
                        Evidence(
                            where, "declared with Composer's `require-dev`, never installed "
                            "for a consumer of the published package"
                        ),
                    ),
                )
            )
    if not any_runtime:
        facts.append(
            Fact(
                fact_id("dependency", "none"),
                "dependency",
                "none",
                (Evidence(where, "`composer.json`'s `require` declares no runtime package"),),
            )
        )
    return facts


class PhpPlugin:
    """What the facts stage asks of PHP."""

    ecosystem = PHP.ecosystem
    manifest_globs = PHP.manifest_globs
    source_suffixes = PHP.source_suffixes

    def detect_manifest(self, root: Path) -> Path | None:
        """The ``composer.json`` that governs the package.

        Ranked by what a product manifest looks like - not a dependency's own copy under
        ``vendor/``, not under a directory whose name says it is not the product, and with a PHP
        source tree beside it or a ``psr-4`` autoload entry of its own - then by depth, then by
        path so the choice is deterministic.
        """
        candidates = [
            path
            for pattern in self.manifest_globs
            for path in root.rglob(pattern)
            if not any(part in _IGNORED_DIRECTORIES for part in path.relative_to(root).parts)
        ]
        if not candidates:
            return None

        def rank(path: Path) -> tuple[int, int, int, int, str]:
            parts = path.relative_to(root).parts
            aside = any(part.lower() in _NOT_THE_PRODUCT for part in parts)
            document = _read_composer(path) or {}
            declares_source = bool(_psr4_directories(path, document)) or any(
                path.parent.rglob("*.php")
            )
            return (int(aside), 0 if declares_source else 1, len(parts), str(path))

        return min(candidates, key=rank)

    def manifest_facts(self, root: Path, manifest: Path, tree_paths: list[str]) -> list[Fact]:
        """Package name, version, the PHP floor, the install command, and the dependency
        snapshot - all read straight from ``composer.json``, which is already JSON."""
        document = _read_composer(manifest)
        where = manifest.relative_to(root).as_posix()
        facts: list[Fact] = []
        if document is None:
            return facts
        name = document.get("name")
        if isinstance(name, str) and name.strip():
            name = name.strip()
            facts.append(
                Fact(
                    fact_id("package", "name"),
                    "package",
                    name,
                    (Evidence(where, "`name` declared by `composer.json`"),),
                )
            )
            facts.append(
                Fact(
                    fact_id("install_command", "composer"),
                    "install_command",
                    f"composer require {name}",
                    (
                        Evidence(
                            where, "install command for the package `composer.json` declares"
                        ),
                    ),
                    polarity="UNRESOLVED",
                    confidence=0.5,
                )
            )
        version = document.get("version")
        if isinstance(version, str) and version.strip():
            facts.append(
                Fact(
                    fact_id("package", "version"),
                    "package",
                    version.strip(),
                    (Evidence(where, "`version` declared by `composer.json`"),),
                )
            )
        require = document.get(_RUNTIME_SECTION)
        php_constraint = require.get(_PHP_REQUIREMENT_KEY) if isinstance(require, dict) else None
        if isinstance(php_constraint, str) and php_constraint.strip():
            floor = _php_floor(php_constraint.strip())
            if floor:
                facts.append(
                    Fact(
                        fact_id("package", "php_version"),
                        "package",
                        floor,
                        (
                            Evidence(
                                where,
                                f"`require.php` ({php_constraint.strip()}) declared by "
                                "`composer.json`",
                            ),
                        ),
                    )
                )
        facts.extend(_dependency_facts(document, where))
        return facts

    def source_roots(self, root: Path, manifest: Path | None) -> list[Path]:
        """The directories the package's own ``autoload.psr-4`` names, or the manifest's own
        directory when it declares none - never ``vendor/`` or a directory this ecosystem already
        knows is not the product."""
        if manifest is None:
            return [root]
        document = _read_composer(manifest) or {}
        directories = _psr4_directories(manifest, document)
        return directories or [manifest.parent]

    def surface_facts(self, root: Path, tree_paths: list[str]) -> list[Fact]:
        """Public classes, interfaces, traits, enums and their public methods, read statically
        from the package's own PSR-4 source tree (see this module's own docstring for why this
        plugin reads PHP itself rather than calling the shared tree-sitter extractor)."""
        manifest = self.detect_manifest(root)
        facts: list[Fact] = []
        for source_root in self.source_roots(root, manifest):
            for path in sorted(source_root.rglob("*.php")):
                relative = path.relative_to(root)
                if any(part in _IGNORED_DIRECTORIES for part in relative.parts):
                    continue
                if any(part.lower() in _NOT_THE_PRODUCT for part in relative.parts[:-1]):
                    continue
                text = _read(path)
                if text is None:
                    continue
                clean = _strip_noise(text)
                namespaces = _namespaces(clean)
                for (
                    kind,
                    type_name,
                    declaration_start,
                    name_start,
                    body_start,
                    body_end,
                ) in _type_declarations(clean):
                    namespace = _namespace_at(clean, name_start, namespaces)
                    qualified = _qualify(namespace, type_name)
                    line = clean.count("\n", 0, name_start) + 1
                    attributes = {"symbol_kind": kind}
                    # The real text, never `clean`: `_strip_noise` blanks every block comment
                    # (including a `/** ... */` doc comment) so brace/keyword scanning never sees
                    # one, which would blank the very markers this reads.
                    doc = _doc_summary(text, declaration_start)
                    if doc:
                        attributes["docstring"] = doc
                    facts.append(
                        Fact(
                            fact_id("public_symbol", qualified),
                            "public_symbol",
                            qualified,
                            (
                                Evidence(
                                    relative.as_posix(),
                                    f"line {line}; {kind}; public by PHP's own language rule",
                                ),
                            ),
                            attributes=attributes,
                        )
                    )
                    for method_name, signature, method_line in _public_methods(
                        clean, body_start, body_end
                    ):
                        member = f"{qualified}::{method_name}"
                        facts.append(
                            Fact(
                                fact_id("public_symbol", member),
                                "public_symbol",
                                member,
                                (
                                    Evidence(
                                        relative.as_posix(),
                                        f"line {method_line}; method; public by declaration "
                                        "(or PHP's default visibility)",
                                    ),
                                ),
                                attributes={"symbol_kind": "method", "signature": signature},
                            )
                        )
        return facts

    def registry_facts(self, facts: Sequence[Fact]) -> tuple[list[Fact], list[ProbeRecord]]:
        """Resolve the install claim against Packagist when the shared facade knows it, honestly
        inconclusive otherwise.

        ``surface/registry.py``'s ``REGISTRY_TYPES`` carries no ``php`` entry (the shared facade
        is wired to the ecosystems the old project already ran), so ``observe`` reads nothing and
        returns an inconclusive observation without a network call - the honest answer, not a
        negative one, exactly as ``cpp.py``'s own registry-less plugin records it.
        """
        by_id = {fact.id: fact for fact in facts}
        install = by_id.get(PHP.install_fact_id)
        name = by_id.get("package:name")
        if install is None or name is None:
            return [], []
        reading = observe(self.ecosystem, name.value, repository=repository_of(facts))
        polarity, confidence, detail = reading.install_verdict()
        resolved = Fact(
            install.id,
            install.kind,
            install.value,
            (
                *install.evidence,
                Evidence(reading.evidence_url or reading.registry or "no package registry", detail),
            ),
            polarity=polarity,
            confidence=confidence,
        )
        probe = ProbeRecord(
            kind="registry",
            target=f"{reading.registry or 'packagist'}:{name.value}",
            outcome=polarity,
            status=None,
            elapsed_ms=0,
            observation=reading.method or reading.source,
        )
        return [resolved], [probe]

    def verify_examples(
        self,
        root: Path,
        tree_paths: list[str],
        candidates: Sequence[ExampleCandidate],
        workspace: Path,
    ) -> list[ExampleReceipt]:
        """Lint each candidate with ``php -l`` and, when it names the product's own namespace,
        load it against the product's own autoloader in a disposable workspace.

        A machine with no ``php`` binary is NOT_VERIFIED, which the facts stage records as
        UNRESOLVED - never CONTRADICTED, because "we could not check" is not "we checked and it
        is false".
        """
        manifest = self.detect_manifest(root)
        document = (_read_composer(manifest) if manifest is not None else None) or {}
        namespaces = sorted(
            prefix.rstrip("\\")
            for prefix in (
                (document.get("autoload") or {}).get("psr-4") or {}
                if isinstance(document.get("autoload"), dict)
                else {}
            )
        )
        return verify_php_examples(root, manifest, namespaces, candidates, workspace, PHP.example_timeout_seconds)

    def format_claims(self, code: str) -> Sequence[FormatClaim]:
        """Not yet built; a claim this plugin cannot read is no claim at all."""
        return []

    def format_declarations(self, root: Path, tree_paths: list[str]) -> Sequence[FormatDeclaration]:
        """Static named-method + bare load/save dispatch reading; see
        ``php_format_declarations.py``'s own docstring for the idiom it reads."""
        return php_format_declarations(root, tree_paths)


PLUGIN: Any = PhpPlugin()
