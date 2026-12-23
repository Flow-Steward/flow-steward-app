"""Where each account's installed extension code lives (ADR 0084 section 12).

Every account installs its own extensions, so every account has its own managed
extensions tree with the layout the installer always used: ``<folder>`` is the link to
the active release and ``.releases/<folder>/<version>-<fingerprint>`` holds the
immutable release directories, staging and cleanup journals sit next to them.

* The installation account's tree is the extensions root itself
  (``FS_EXTENSIONS_ROOT``), exactly where its installs already were, together with the
  unmanaged bundles a developer puts there; only the installation account resolves
  those.
* Every other account's tree is ``<root>/.accounts/<account_id>``. The dot keeps it out
  of every scan of the root, so another account's code is never discovered as a bundle
  of the installation account.

Code that changes an account's installed extensions runs inside
:func:`acting_extension_account`; :func:`managed_extensions_root` then answers that
account's tree. Readers that know the account pass it explicitly to
:func:`account_extensions_root`.
"""

from __future__ import annotations

import contextvars
import re
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

#: The folder under the extensions root that holds the other accounts' trees.
ACCOUNTS_DIRNAME = ".accounts"

#: An account id that is not a UUID (tests and offline tools) must still be one path part.
_SAFE_ACCOUNT_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")

_ACTING_ACCOUNT: contextvars.ContextVar[str] = contextvars.ContextVar(
    "flow_steward_extension_account", default=""
)


def _installation_account_id() -> str:
    from core.infrastructure.config.platform_identity import DEFAULT_ACCOUNT_ID

    return str(DEFAULT_ACCOUNT_ID)


def _extensions_root() -> Path:
    # Read through the runtime facade, the one place that names the configured root.
    from core.infrastructure.extension_runtime import extension_runtime

    return Path(extension_runtime.default_extensions_root())


def _canonical_account_id(account_id: object) -> str:
    text = str(account_id or "").strip()
    if not text:
        return ""
    try:
        return str(uuid.UUID(text))
    except ValueError:
        if _SAFE_ACCOUNT_ID_RE.fullmatch(text):
            return text
        raise ValueError("An extension account must be an account id") from None


def account_extensions_root(account_id: object, *, root: str | Path | None = None) -> Path:
    """The managed extensions tree of *account_id* (the root for the installation account)."""
    base = Path(root) if root is not None else _extensions_root()
    canonical = _canonical_account_id(account_id) or _installation_account_id()
    if canonical == _installation_account_id():
        return base
    return base / ACCOUNTS_DIRNAME / canonical


def account_tree_account_id(tree: str | Path, *, root: str | Path | None = None) -> str:
    """The account whose tree *tree* is; empty when it is no account's tree."""
    base = Path(root) if root is not None else _extensions_root()
    candidate = Path(tree)
    if candidate == base:
        return _installation_account_id()
    if candidate.parent != base / ACCOUNTS_DIRNAME:
        return ""
    try:
        return _canonical_account_id(candidate.name)
    except ValueError:
        return ""


def iter_account_extension_roots(*, root: str | Path | None = None) -> list[tuple[str, Path]]:
    """Every account tree on disk: the installation account first, then the others."""
    base = Path(root) if root is not None else _extensions_root()
    trees: list[tuple[str, Path]] = [(_installation_account_id(), base)]
    accounts_dir = base / ACCOUNTS_DIRNAME
    if accounts_dir.is_dir() and not accounts_dir.is_symlink():
        for child in sorted(accounts_dir.iterdir()):
            if child.is_symlink() or not child.is_dir():
                continue
            try:
                canonical = _canonical_account_id(child.name)
            except ValueError:
                continue
            if canonical and canonical != _installation_account_id() and child.name == canonical:
                trees.append((canonical, child))
    return trees


@contextmanager
def acting_extension_account(account_id: object) -> Iterator[str]:
    """Run an install, update, uninstall or scan in *account_id*'s tree."""
    canonical = _canonical_account_id(account_id) or _installation_account_id()
    token = _ACTING_ACCOUNT.set(canonical)
    try:
        yield canonical
    finally:
        _ACTING_ACCOUNT.reset(token)


def bind_extension_account(account_id: object) -> None:
    """Bind *account_id* for the rest of the current request task (the HTTP request).

    A worker or a lifecycle call uses :func:`acting_extension_account`, which restores
    the previous binding. An id that is no account clears the binding.
    """
    try:
        canonical = _canonical_account_id(account_id)
    except ValueError:
        canonical = ""
    _ACTING_ACCOUNT.set(canonical)


def acting_extension_account_id() -> str:
    """The account whose tree lifecycle code acts on; the installation account by default."""
    return _ACTING_ACCOUNT.get() or _installation_account_id()


def managed_extensions_root() -> Path:
    """The managed extensions tree of the acting account."""
    return account_extensions_root(acting_extension_account_id())


def ensure_managed_extensions_root() -> Path:
    """The acting account's tree, created with the tree's directory mode when missing."""
    tree = managed_extensions_root()
    base = _extensions_root()
    base.mkdir(parents=True, exist_ok=True)
    if tree == base:
        return tree
    from core.infrastructure.extension_runtime.tree_modes import apply_extension_directory_mode

    for directory in (base / ACCOUNTS_DIRNAME, tree):
        if directory.is_symlink():
            raise ValueError("An account extensions tree may not be a symlink")
        if not directory.is_dir():
            directory.mkdir(exist_ok=True)
            apply_extension_directory_mode(directory.chmod)
    return tree


__all__ = [
    "ACCOUNTS_DIRNAME",
    "account_extensions_root",
    "account_tree_account_id",
    "acting_extension_account",
    "acting_extension_account_id",
    "bind_extension_account",
    "ensure_managed_extensions_root",
    "iter_account_extension_roots",
    "managed_extensions_root",
]
