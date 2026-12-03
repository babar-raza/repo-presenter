"""Pinned, push-neutered, read-only clones under ``runs/``.

The only git verbs ever issued against a real remote here are ``ls-remote``, ``clone``, ``fetch``
and, for compiled build inputs only, ``lfs pull`` (``pull_lfs_build_inputs``); every one only
reads. The remote's default-branch revision is observed first, the clone is taken, and the
checked-out revision must equal the observed one or the clone fails closed; a race with an
upstream push is therefore a visible failure, never a silently different snapshot. Every clone is
neutered and hooked, then independently verified before it is returned.

``clone_at_revision`` (TC-030, R46 frozen-code trust proof's REPLAYED-mode cells, plan sec 6) is
the one exception to "the checked-out revision must equal the OBSERVED one": its revision is
caller-supplied, not freshly observed via ``ls-remote``, because it exists to pin a past snapshot
on purpose. It still only reads (``init`` + ``remote add`` + ``fetch`` + ``checkout``, never a
push) and is still neutered, hooked and verified identically before it is returned.

Ported (REUSE, verbatim apart from the import path) from the old repository-presenter project,
2026-10-23, after a research fork confirmed it is a bounded, single-pass port (every dependency
beyond core/long_paths.py -- itself ported the same day -- was already present): a research pass
checked aspose.org first per an explicit request, and found aspose.org has no equivalent
push-safety mechanism at all (its own clone_cache.py solves a different problem -- efficient
shallow-clone reuse across runs, not provable push-safety for a one-shot clone).
"""

from __future__ import annotations

import os
import shutil
import stat
import sys
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from subprocess import CompletedProcess

from repo_presenter.core.errors import GitSafetyError
from repo_presenter.core.git_safety.git import github_https_auth_env, run_git
from repo_presenter.core.git_safety.hooks import install_pre_push_hook
from repo_presenter.core.git_safety.neuter import neuter_push
from repo_presenter.core.git_safety.process import TIMEOUT_EXIT_CODE
from repo_presenter.core.git_safety.verify import PushBlockProof, verify_push_blocked
from repo_presenter.core.long_paths import long_path
from repo_presenter.core.retry import RETRY_POLICIES, RetryableOperationError, run_with_retry
from repo_presenter.core.secrets import redact

CLONE_TIMEOUT_SECONDS = 600.0
MAX_CLONE_ATTEMPTS = RETRY_POLICIES["clone"].max_attempts

_TRANSIENT_CLONE_STDERR_MARKERS = (
    "Connection reset",
    "Connection timed out",
    "Connection refused",
    "Could not resolve host",
    "The remote end hung up unexpectedly",
    "early EOF",
    "unexpected disconnect",
    "RPC failed",
    "Recv failure",
    "Empty reply from server",
)

_DIR_NOT_EMPTY_WINERROR = 145
_DIR_NOT_EMPTY_RETRY_ATTEMPTS = 3
_DIR_NOT_EMPTY_RETRY_BACKOFF_SECONDS = 0.5


@dataclass(frozen=True)
class ReadOnlyClone:
    """A verified push-disabled clone checked out at exactly ``revision``."""

    path: Path
    clone_url: str
    revision: str
    proof: PushBlockProof


def _github_read_auth_env(clone_url: str, token: str | None) -> dict[str, str]:
    if not clone_url.casefold().startswith("https://github.com/"):
        return {}
    return github_https_auth_env(token)


def remote_head_revision(
    clone_url: str,
    *,
    token: str | None = None,
    timeout: float = 15,
    failure_detail: list[str] | None = None,
) -> str | None:
    """The remote default branch's HEAD revision via ``ls-remote``; ``None`` on any failure.

    ``failure_detail``, when given, receives the real git failure reason (redacted of ``token``,
    the same discipline ``core/state/git_backend.py``'s own ``_run_remote_git`` already applies to
    its own stderr) - optional and additive so every existing caller/test keeps its exact
    "returns ``None`` on failure" contract unchanged; only ``pinned_read_only_clone`` reads it, to
    turn a bare "cannot resolve" message into one naming the actual cause (auth, 404, timeout,
    transient network) instead of discarding it (found live, G5-W05's first hosted run: an opaque
    failure with no way to tell an auth problem from a network blip from the log alone).
    """
    result = run_git(
        ["ls-remote", clone_url, "HEAD"],
        timeout=timeout,
        env=_github_read_auth_env(clone_url, token),
    )
    if result.returncode != 0 or not result.stdout.strip():
        if failure_detail is not None:
            reason = result.stderr.strip() or f"exit {result.returncode}, no output"
            failure_detail.append(redact(reason, [token] if token else []))
        return None
    first_line = result.stdout.strip().splitlines()[0]
    parts = first_line.split()
    return parts[0] if parts and len(parts[0]) == 40 else None


def _is_transient_clone_failure(result: CompletedProcess[str]) -> bool:
    if result.returncode == TIMEOUT_EXIT_CODE:
        return True
    return any(marker in result.stderr for marker in _TRANSIENT_CLONE_STDERR_MARKERS)


def clone_pinned(
    clone_url: str,
    revision: str,
    destination: Path,
    *,
    token: str | None = None,
    timeout: float = CLONE_TIMEOUT_SECONDS,
    sleep: Callable[[float], None] = time.sleep,
) -> ReadOnlyClone:
    """Fresh shallow clone of the default branch, required to land on ``revision``."""
    if destination.exists():
        force_rmtree(destination)
    destination.parent.mkdir(parents=True, exist_ok=True)

    def clone_once() -> None:
        result = run_git(
            ["clone", "--depth", "1", "--no-tags", clone_url, str(destination)],
            timeout=timeout,
            env={"GIT_LFS_SKIP_SMUDGE": "1", **_github_read_auth_env(clone_url, token)},
        )
        if result.returncode == 0:
            return
        if destination.exists():
            force_rmtree(destination)
        if _is_transient_clone_failure(result):
            raise RetryableOperationError(f"transient clone failure: {result.stderr}")
        raise GitSafetyError(f"clone of {clone_url} failed: {result.stderr}")

    try:
        run_with_retry("clone", clone_once, sleep=sleep)
    except RetryableOperationError as exc:
        raise GitSafetyError(
            f"clone of {clone_url} failed after {MAX_CLONE_ATTEMPTS} attempts: {exc}"
        ) from exc

    head = run_git(["rev-parse", "HEAD"], cwd=destination, timeout=10)
    if head.returncode != 0:
        raise GitSafetyError(f"cannot read the cloned revision of {clone_url}: {head.stderr}")
    checked_out = head.stdout.strip()
    if checked_out != revision:
        raise GitSafetyError(
            f"default branch of {clone_url} moved from {revision} to {checked_out} during clone"
        )

    pull_lfs_build_inputs(destination, token=token, clone_url=clone_url)
    neuter_push(destination)
    install_pre_push_hook(destination)
    proof = verify_push_blocked(destination)
    if not proof.ok:
        raise GitSafetyError(f"push is not proven blocked in {destination}: {proof.detail}")
    return ReadOnlyClone(path=destination, clone_url=clone_url, revision=revision, proof=proof)


#: Compiled artifacts a product's own build references by path (a .NET `<Reference
#: Include="..\\packages\\X.dll">`, a vendored jar). Only these are fetched through LFS: test data,
#: golden images and documents stay pointers, as GIT_LFS_SKIP_SMUDGE leaves everything else.
LFS_BUILD_INPUTS = ("*.dll", "*.jar", "*.nupkg")
LFS_TIMEOUT_SECONDS = 300.0


def declares_lfs(destination: Path) -> bool:
    """Whether the checkout's root ``.gitattributes`` routes any path through the LFS filter."""
    attributes = destination / ".gitattributes"
    try:
        text = attributes.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return False
    return any(
        "filter=lfs" in line and not line.lstrip().startswith("#") for line in text.splitlines()
    )


def pull_lfs_build_inputs(
    destination: Path, *, token: str | None = None, clone_url: str = ""
) -> bool:
    """Replace the LFS pointer files of compiled build inputs with their real bytes.

    The clone is taken with ``GIT_LFS_SKIP_SMUDGE=1`` so a repository's LFS-tracked test corpus is
    never downloaded. But a product whose build references a vendored assembly by path then
    compiles against a 130-byte pointer: Aspose.Words-FOSS-for-.NET tracks ``*.dll`` in LFS, its
    ``Aspose.Foundation.csproj`` references ``packages/Aspose.JavaAttributes/.../*.dll``, and every
    one of its README examples (5 in each lane) was recorded "the product's own build failed"
    on ``CS0234: The type or namespace name 'JavaAttributes' does not exist``. Best effort: no
    ``git lfs``, or a fetch that fails, leaves the pointers - and the verifier's honest
    NOT_VERIFIED - exactly as before. Returns whether a pull ran and exited 0.
    """
    if not declares_lfs(destination):
        return False
    version = run_git(["lfs", "version"], cwd=destination, timeout=30)
    if version.returncode != 0:
        return False
    result = run_git(
        ["lfs", "pull", "--include", ",".join(LFS_BUILD_INPUTS)],
        cwd=destination,
        timeout=LFS_TIMEOUT_SECONDS,
        env=_github_read_auth_env(clone_url, token) if clone_url else None,
    )
    return result.returncode == 0


def clone_at_revision(
    clone_url: str,
    revision: str,
    destination: Path,
    *,
    token: str | None = None,
    timeout: float = CLONE_TIMEOUT_SECONDS,
    sleep: Callable[[float], None] = time.sleep,
) -> ReadOnlyClone:
    """Clone and check out an exact, caller-chosen revision -- not necessarily the live
    default-branch tip.

    ``clone_pinned`` above assumes its own ``revision`` argument IS the current default-branch
    tip: it takes a shallow ``--depth 1`` clone of the branch and then only VERIFIES that HEAD
    still matches (a race-with-an-upstream-push guard). That assumption breaks for an arbitrary
    historical SHA, which a shallow branch clone never contains unless it happens to be the live
    tip. This inits an empty repository and fetches exactly ``revision`` instead of the branch,
    so the R46 frozen-code trust proof's REPLAYED-mode cells (``pinned_read_only_clone``'s
    ``pinned_revision`` parameter) can pin a past revision deterministically.
    """
    if destination.exists():
        force_rmtree(destination)
    destination.parent.mkdir(parents=True, exist_ok=True)

    def clone_once() -> None:
        destination.mkdir(parents=True, exist_ok=True)
        init = run_git(["init", "-q", str(destination)], timeout=timeout)
        if init.returncode != 0:
            raise GitSafetyError(f"cannot initialize {destination}: {init.stderr}")
        # A named `origin` remote, exactly as a real `git clone` leaves behind: `neuter_push` and
        # `verify_push_blocked` below both read/write the remote named `origin`, and a bare
        # `fetch <url> <revision>` (no remote name) never creates one.
        remote_add = run_git(
            ["remote", "add", "origin", clone_url], cwd=destination, timeout=timeout
        )
        if remote_add.returncode != 0:
            raise GitSafetyError(
                f"cannot add the origin remote in {destination}: {remote_add.stderr}"
            )
        result = run_git(
            ["fetch", "--depth", "1", "--no-tags", "origin", revision],
            cwd=destination,
            timeout=timeout,
            env={"GIT_LFS_SKIP_SMUDGE": "1", **_github_read_auth_env(clone_url, token)},
        )
        if result.returncode == 0:
            return
        if destination.exists():
            force_rmtree(destination)
        if _is_transient_clone_failure(result):
            raise RetryableOperationError(f"transient fetch failure: {result.stderr}")
        raise GitSafetyError(f"fetch of {revision} from {clone_url} failed: {result.stderr}")

    try:
        run_with_retry("clone", clone_once, sleep=sleep)
    except RetryableOperationError as exc:
        raise GitSafetyError(
            f"fetch of {revision} from {clone_url} failed after {MAX_CLONE_ATTEMPTS} attempts: {exc}"
        ) from exc

    checkout = run_git(["checkout", "--detach", "FETCH_HEAD"], cwd=destination, timeout=timeout)
    if checkout.returncode != 0:
        raise GitSafetyError(
            f"cannot check out the fetched revision {revision} of {clone_url}: {checkout.stderr}"
        )

    head = run_git(["rev-parse", "HEAD"], cwd=destination, timeout=10)
    if head.returncode != 0:
        raise GitSafetyError(f"cannot read the checked-out revision of {clone_url}: {head.stderr}")
    checked_out = head.stdout.strip()
    if checked_out != revision:
        raise GitSafetyError(
            f"checked out {checked_out} of {clone_url}, not the pinned revision {revision}"
        )

    pull_lfs_build_inputs(destination, token=token, clone_url=clone_url)
    neuter_push(destination)
    install_pre_push_hook(destination)
    proof = verify_push_blocked(destination)
    if not proof.ok:
        raise GitSafetyError(f"push is not proven blocked in {destination}: {proof.detail}")
    return ReadOnlyClone(path=destination, clone_url=clone_url, revision=revision, proof=proof)


def pinned_read_only_clone(
    clone_url: str,
    destination: Path,
    *,
    token: str | None = None,
    timeout: float = CLONE_TIMEOUT_SECONDS,
    sleep: Callable[[float], None] = time.sleep,
    pinned_revision: str | None = None,
) -> ReadOnlyClone:
    """Observe the remote default-branch revision, then clone pinned to it.

    ``pinned_revision``, when given, skips the ``ls-remote`` observation and clones/checks out
    exactly that revision instead of the live default-branch head (``clone_at_revision``) -- the
    R46 frozen-code trust proof's REPLAYED-mode cells (TC-030, plan sec 6), which must read the
    SAME upstream snapshot on every pass, not whatever the default branch happens to be the day a
    pass runs. ``None`` (the default) is today's always-latest behavior, unchanged: every existing
    caller passes nothing here and is unaffected.
    """
    if pinned_revision is not None:
        return clone_at_revision(
            clone_url, pinned_revision, destination, token=token, timeout=timeout, sleep=sleep
        )
    failure_detail: list[str] = []
    revision = remote_head_revision(clone_url, token=token, failure_detail=failure_detail)
    if revision is None:
        reason = f": {failure_detail[0]}" if failure_detail else ""
        raise GitSafetyError(f"cannot resolve the default-branch revision of {clone_url}{reason}")
    return clone_pinned(clone_url, revision, destination, token=token, timeout=timeout, sleep=sleep)


def _is_windows_dir_not_empty_error(exc: BaseException) -> bool:
    return (
        sys.platform == "win32"
        and isinstance(exc, OSError)
        and getattr(exc, "winerror", None) == _DIR_NOT_EMPTY_WINERROR
    )


def _force_clear_directory_contents(directory: str) -> None:
    """Sweep whatever remains under ``directory`` through the long-path form, best effort."""
    long_directory = str(long_path(Path(directory)))
    try:
        with os.scandir(long_directory) as it:
            children = list(it)
    except OSError:
        return
    for child in children:
        try:
            if child.is_dir(follow_symlinks=False):
                _force_clear_directory_contents(child.path)
                os.rmdir(child.path)
            else:
                os.chmod(child.path, stat.S_IWRITE)
                os.unlink(child.path)
        except OSError:
            pass


def _retry_dir_not_empty(
    func: Callable[[str], object], target_path: str, original_exc: OSError
) -> None:
    """Two remedies for the same ``WinError 145``: a long-path sweep, then a bounded retry."""
    _force_clear_directory_contents(target_path)
    try:
        func(str(long_path(Path(target_path))))
        return
    except OSError:
        pass
    last_exc: OSError = original_exc
    for _attempt in range(_DIR_NOT_EMPTY_RETRY_ATTEMPTS):
        time.sleep(_DIR_NOT_EMPTY_RETRY_BACKOFF_SECONDS)
        _force_clear_directory_contents(target_path)
        try:
            func(target_path)
            return
        except OSError as retry_exc:
            last_exc = retry_exc
    raise last_exc


def force_rmtree(path: Path) -> None:
    """Remove a clone even though git writes read-only objects and Windows paths run long."""

    def handle(func: Callable[..., object], target_path: str, exc: BaseException) -> None:
        if isinstance(exc, PermissionError):
            os.chmod(target_path, stat.S_IWRITE)
            func(target_path)
            return
        if _is_windows_dir_not_empty_error(exc):
            assert isinstance(exc, OSError)
            _retry_dir_not_empty(func, target_path, exc)
            return
        raise exc

    if sys.version_info >= (3, 12):
        shutil.rmtree(path, onexc=handle)
    else:

        def on_error(
            func: Callable[..., object],
            target_path: str,
            exc_info: tuple[object, BaseException, object],
        ) -> None:
            handle(func, target_path, exc_info[1])

        shutil.rmtree(path, onerror=on_error)
