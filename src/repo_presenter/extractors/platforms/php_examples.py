"""Check each README PHP example against the product's own PSR-4 sources, with the ``php`` CLI.

A PHP example has no compiler to type-check it, and actually running it would both reach for the
network the library talks to and touch files the snippet's own fixtures do not exist here
(``$doc->save('out.docx')`` against no input file) - so, exactly as the Node.js verifier reads
("Check each candidate's syntax and its imports of the package, in a disposable copy",
``nodejs_examples.py``), what this proves is what can be honestly claimed of a snippet that is not
run: it parses (``php -l``), and every class, interface or trait it names from the product's own
namespace - by a ``use`` import or a fully-qualified reference - resolves and really exists,
because the product's own PSR-4 autoloader (read straight from ``composer.json``'s own
``autoload.psr-4`` declaration, never ``composer install``, which this machine may have no network
to run) is asked for exactly those names.

A toolchain this machine lacks (no ``php`` on PATH) is NOT_VERIFIED, which the facts stage records
as UNRESOLVED - never CONTRADICTED, because "we could not check" is not "we checked and it is
false". A snippet that names nothing of the product's own namespace is NOT_VERIFIED too: it
parses, but nothing about *this* package was resolved. A class the autoloader cannot find under
the product's own namespace is FAILED - the one outcome this reader can state with confidence,
since the autoloader is built from the manifest's own declaration, not guessed.

New engineering; there is nothing to port, since the old repository-presenter project never had a
PHP plugin.
"""

from __future__ import annotations

import json
import re
import shutil
import tempfile
from collections.abc import Sequence
from pathlib import Path

from repo_presenter.core.examples import ExampleCandidate, ExampleOutcome, ExampleReceipt
from repo_presenter.core.execution import execute, profile_environment
from repo_presenter.core.receipt_paths import scrub_machine_paths

_FIRST_LINE_CHARS = 300
_MAX_OUTPUT_CHARS = 4000
_OPENING_TAG = re.compile(r"^\s*<\?php\b")
_USE_IMPORT = re.compile(r"(?m)^[ \t]*use\s+([A-Za-z_][\w\\]*)\s*(?:as\s+\w+)?\s*;")
_FQN_REFERENCE = re.compile(r"\\([A-Za-z_][\w]*(?:\\[A-Za-z_]\w*)+)")
_CLASS_PROBE_MARKER = "__rp_class_missing__"


def _php_binary() -> str | None:
    """The ``php`` CLI on this machine's PATH, or None - this ecosystem is not in
    ``core/toolchains.py``'s registry (architecture freeze: adding it would edit a shared file
    for one new ecosystem), so this plugin resolves its own interpreter rather than widen that
    registry."""
    return shutil.which("php") or shutil.which("php.exe")


def _first_line(text: str) -> str:
    for line in text.splitlines():
        stripped = line.strip()
        if stripped:
            return stripped[:_FIRST_LINE_CHARS]
    return ""


def _clip(text: str) -> str:
    return text if len(text) <= _MAX_OUTPUT_CHARS else text[:_MAX_OUTPUT_CHARS] + " …(clipped)"


def _as_php_source(code: str) -> str:
    """``code`` as a standalone ``.php`` file: a README fence conventionally omits the opening
    tag, since the surrounding prose already says the block is PHP, but ``php -l`` and the CLI
    both require one."""
    return code if _OPENING_TAG.match(code) else "<?php\n" + code


def _product_classes(code: str, namespaces: Sequence[str]) -> list[str]:
    """Every class/interface/trait the snippet names from one of the product's own PSR-4 prefixes
    - by a ``use`` import or a fully-qualified (``\\Vendor\\Package\\Class``) reference - in first
    appearance order, never duplicated."""
    prefixes = tuple(prefix.rstrip("\\") + "\\" for prefix in namespaces if prefix.strip())
    if not prefixes:
        return []
    found: dict[str, None] = {}
    for match in _USE_IMPORT.finditer(code):
        name = match.group(1).lstrip("\\")
        if name.startswith(prefixes):
            found.setdefault(name, None)
    for match in _FQN_REFERENCE.finditer(code):
        name = match.group(1)
        if name.startswith(prefixes):
            found.setdefault(name, None)
    return list(found)


def _autoload_bootstrap(manifest_directory: Path, psr4: dict[str, object]) -> str:
    """A minimal PSR-4 autoloader, generated straight from ``composer.json``'s own
    ``autoload.psr-4`` map - never Composer itself, which this machine may have no network to run
    ``composer install`` with. Each prefix is its own registered closure, so one prefix's mismatch
    never shadows the next."""
    lines = ["<?php"]
    for prefix, relative in psr4.items():
        if not isinstance(prefix, str) or not prefix.strip():
            continue
        directories = relative if isinstance(relative, list) else [relative]
        for directory in directories:
            if not isinstance(directory, str) or not directory.strip():
                continue
            base = (manifest_directory / directory.strip()).resolve()
            if not base.is_dir():
                continue
            quoted_prefix = prefix.rstrip("\\").replace("\\", "\\\\") + "\\\\"
            quoted_base = str(base).replace("\\", "\\\\").replace("'", "\\'")
            lines.append(
                "spl_autoload_register(function ($class) {\n"
                f"    $prefix = '{quoted_prefix}';\n"
                f"    $base_dir = '{quoted_base}' . DIRECTORY_SEPARATOR;\n"
                "    $len = strlen($prefix);\n"
                "    if (strncmp($prefix, $class, $len) !== 0) {\n        return;\n    }\n"
                "    $relative_class = substr($class, $len);\n"
                "    $file = $base_dir . str_replace('\\\\', DIRECTORY_SEPARATOR, $relative_class)"
                " . '.php';\n"
                "    if (is_file($file)) {\n        require $file;\n    }\n"
                "});"
            )
    return "\n".join(lines) + "\n"


def _probe_script(bootstrap_path: Path, classes: Sequence[str]) -> str:
    entries = ",\n".join(f"    '{name.replace(chr(92), chr(92) * 2)}'" for name in classes)
    bootstrap = str(bootstrap_path).replace("\\", "\\\\")
    return (
        "<?php\n"
        f"require '{bootstrap}';\n"
        f"$__rp_classes = [\n{entries}\n];\n"
        "foreach ($__rp_classes as $__rp_class) {\n"
        "    if (!class_exists($__rp_class) && !interface_exists($__rp_class) "
        "&& !trait_exists($__rp_class) && !enum_exists($__rp_class)) {\n"
        f'        fwrite(STDERR, "{_CLASS_PROBE_MARKER}: {{$__rp_class}}\\n");\n'
        "        exit(1);\n"
        "    }\n"
        "}\n"
    )


def _version(php: str, run: Path) -> str:
    result = execute(
        [php, "-v"], workspace=run, timeout_seconds=30.0, extra_environment=profile_environment(run)
    )
    if result.return_code != 0:
        return ""
    return _first_line(result.stdout)


def _receipt(
    candidate: ExampleCandidate,
    outcome: ExampleOutcome,
    detail: str,
    run: Path,
    return_code: int | None = None,
    stdout: str = "",
    stderr: str = "",
) -> ExampleReceipt:
    return ExampleReceipt(
        ordinal=candidate.ordinal,
        outcome=outcome,
        return_code=return_code,
        stdout=_clip(scrub_machine_paths(stdout, run)),
        stderr=_clip(scrub_machine_paths(stderr, run)),
        detail=detail,
    )


def _blocked(candidates: Sequence[ExampleCandidate], run: Path, detail: str) -> list[ExampleReceipt]:
    return [_receipt(candidate, "NOT_VERIFIED", detail, run) for candidate in candidates]


def _check(
    candidate: ExampleCandidate,
    php: str,
    version: str,
    namespaces: Sequence[str],
    bootstrap: Path | None,
    run: Path,
    timeout_seconds: float,
) -> ExampleReceipt:
    source = _as_php_source(candidate.code)
    stem = f"example_{candidate.ordinal:03d}"
    lint_path = run / f"{stem}.php"
    lint_path.write_text(source, encoding="utf-8", newline="\n")
    environment = profile_environment(run)
    lint = execute(
        [php, "-l", str(lint_path)], workspace=run, timeout_seconds=timeout_seconds,
        extra_environment=environment,
    )
    if lint.timed_out:
        return _receipt(
            candidate, "NOT_VERIFIED", f"BLOCKED_TOOLCHAIN: php did not answer within "
            f"{timeout_seconds:g}s", run, lint.return_code, lint.stdout, lint.stderr,
        )
    if lint.return_code != 0:
        detail = _first_line(lint.stdout + "\n" + lint.stderr) or "php -l refused the snippet"
        return _receipt(candidate, "FAILED", detail, run, lint.return_code, lint.stdout, lint.stderr)
    classes = _product_classes(candidate.code, namespaces)
    if not classes:
        detail = (
            f"syntax-checked with {version or 'php'}, but the snippet names none of the "
            "product's own PSR-4 namespaces, so nothing about this package was resolved"
        )
        return _receipt(candidate, "NOT_VERIFIED", detail, run, 0, lint.stdout, lint.stderr)
    if bootstrap is None:
        detail = (
            "BLOCKED_TOOLCHAIN: the product declares no `autoload.psr-4` directory this machine "
            "can read, so the names the snippet references cannot be resolved"
        )
        return _receipt(candidate, "NOT_VERIFIED", detail, run, None)
    probe_path = run / f"{stem}.probe.php"
    probe_path.write_text(_probe_script(bootstrap, classes), encoding="utf-8", newline="\n")
    probe = execute(
        [php, str(probe_path)], workspace=run, timeout_seconds=timeout_seconds,
        extra_environment=environment,
    )
    if probe.timed_out:
        detail = f"BLOCKED_TOOLCHAIN: resolving the product's own classes did not finish within " \
            f"{timeout_seconds:g}s"
        return _receipt(candidate, "NOT_VERIFIED", detail, run, probe.return_code, probe.stdout, probe.stderr)
    if probe.return_code != 0:
        output = probe.stderr + "\n" + probe.stdout
        if _CLASS_PROBE_MARKER in output:
            missing = _first_line(output.split(_CLASS_PROBE_MARKER, 1)[-1]) or (
                "a class the snippet references does not exist under the product's own autoloader"
            )
            detail = f"does not provide a class, interface, trait or enum named{missing}"
            return _receipt(
                candidate, "FAILED", detail, run, probe.return_code, probe.stdout, probe.stderr
            )
        detail = f"BLOCKED_TOOLCHAIN: the product would not load here ({_first_line(output)})"
        return _receipt(candidate, "NOT_VERIFIED", detail, run, probe.return_code, probe.stdout, probe.stderr)
    count = len(classes)
    detail = (
        f"syntax-checked with {version or 'php'}; its {count} reference{'' if count == 1 else 's'} "
        "to the product's own namespace resolved against the product's own PSR-4 autoloader "
        "(built from `composer.json`'s own declaration, not run, since an example may reach a "
        "network)"
    )
    return _receipt(candidate, "EXECUTED", detail, run, 0, probe.stdout, probe.stderr)


def verify_php_examples(
    root: Path,
    manifest: Path | None,
    namespaces: Sequence[str],
    candidates: Sequence[ExampleCandidate],
    workspace: Path,
    timeout_seconds: float,
) -> list[ExampleReceipt]:
    """One receipt per candidate: resolved against the product's own sources, failed, or not
    verified at all."""
    if not candidates:
        return []
    try:
        run = workspace.resolve()
        run.mkdir(parents=True, exist_ok=True)
    except OSError:
        run = Path(tempfile.mkdtemp(prefix="rp-php-"))
    php = _php_binary()
    if php is None:
        return _blocked(candidates, run, "BLOCKED_TOOLCHAIN: no php on this machine")
    version = _version(php, run)
    if manifest is None:
        return _blocked(candidates, run, "no composer.json to check against; nothing to resolve")
    try:
        document = json.loads(manifest.read_text(encoding="utf-8-sig"))
    except (OSError, UnicodeDecodeError, ValueError):
        document = {}
    autoload = document.get("autoload") if isinstance(document, dict) else None
    psr4 = autoload.get("psr-4") if isinstance(autoload, dict) else None
    bootstrap: Path | None = None
    if isinstance(psr4, dict) and psr4:
        bootstrap = run / "_rp_autoload.php"
        bootstrap.write_text(
            _autoload_bootstrap(manifest.parent, psr4), encoding="utf-8", newline="\n"
        )
    return [
        _check(candidate, php, version, namespaces, bootstrap, run, timeout_seconds)
        for candidate in candidates
    ]
