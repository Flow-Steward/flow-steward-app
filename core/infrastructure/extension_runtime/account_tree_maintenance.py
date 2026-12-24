"""Reconciliation over every account's managed extensions tree (ADR 0084 section 12).

Startup, ``flow-steward database`` initialization and a scan used to reconcile the one
managed extensions root. Every account now has its own tree
(:mod:`core.infrastructure.extension_runtime.account_roots`), so each step runs once per
tree on disk:

* :func:`scan_account_trees` scans every tree and stamps each bundle with its account;
* :func:`recover_account_publications` finishes committed release publications;
* :func:`reconcile_account_cleanups` finishes committed uninstalls;
* :func:`materialize_account_releases` creates the release directories a database
  migration recorded for an account but could not write: an install that another
  account's code used to serve (``20261223180000_extensions_installed_per_account.sql``)
  gets its own copy of that release, with its own install id.
"""

from __future__ import annotations

import logging
import os
import shutil
import stat
import uuid
from collections.abc import Callable, Iterable, Mapping
from pathlib import Path
from typing import Any

from core.infrastructure.extension_runtime import bundle_cleanup
from core.infrastructure.extension_runtime.account_roots import (
    ACCOUNTS_DIRNAME,
    account_extensions_root,
    account_tree_account_id,
    iter_account_extension_roots,
)
from core.infrastructure.extension_runtime.bundle_cleanup import CleanupReconciliation
from core.infrastructure.extension_runtime.package_identity import extension_folder_name

logger = logging.getLogger(__name__)

#: The installer's per-install metadata file inside a release directory.
INSTALL_METADATA_FILENAME = ".fs-extension-install.yaml"


def scan_account_trees(
    scan: Callable[[str], list[dict[str, Any]]], *, root: str | Path | None = None
) -> list[dict[str, Any]]:
    """Every bundle of every account tree, each with ``account_id`` set to its account."""
    trees = iter_account_extension_roots(root=root)
    installation_scan = scan(str(trees[0][1]))
    if len(trees) == 1:
        # A bundle without an account is the installation account's: one tree only
        # passes the scan through unchanged.
        return installation_scan
    scanned: list[dict[str, Any]] = [item for item in installation_scan or [] if item]
    for account_id, tree in trees[1:]:
        for item in scan(str(tree)) or []:
            if isinstance(item, dict):
                scanned.append({**item, "account_id": account_id})
    return scanned


def recover_account_publications(
    extensions: Iterable[Mapping[str, Any]], *, root: str | Path | None = None
) -> int:
    """Finish committed publications in every tree; a row only matches its own tree."""
    from core.infrastructure.extension_runtime.publication_recovery import (
        recover_managed_release_publications,
    )

    rows = list(extensions or [])
    return sum(
        recover_managed_release_publications(extensions_root=tree, extensions=rows)
        for _account_id, tree in iter_account_extension_roots(root=root)
    )


def reconcile_account_cleanups(
    *,
    is_installed: Callable[[str, str], bool],
    discard_installed_intents: bool = False,
    discovered_extension_ids: Iterable[str] = (),
    root: str | Path | None = None,
) -> CleanupReconciliation:
    """Finish committed cleanups in every tree and add up the results."""
    discovered = set(discovered_extension_ids)
    completed = discarded = pending = 0
    errors: list[str] = []
    for _account_id, tree in iter_account_extension_roots(root=root):
        result = bundle_cleanup.reconcile_cleanup_journal(
            extensions_root=tree,
            is_installed=is_installed,
            discard_installed_intents=discard_installed_intents,
            discovered_extension_ids=discovered,
        )
        completed += result.completed
        discarded += result.discarded
        pending += result.pending
        errors.extend(result.errors)
    return CleanupReconciliation(
        completed=completed, discarded=discarded, pending=pending, errors=tuple(errors)
    )


def _release_parts(release_root: Path, tree: Path) -> tuple[str, str] | None:
    """``(folder, release name)`` when *release_root* is ``tree/.releases/folder/name``."""
    if release_root.parent.parent != tree / ".releases":
        return None
    return release_root.parent.name, release_root.name


def _copy_release(*, source: Path, target: Path, install_id: str, source_active: Path) -> None:
    """Copy *source* to *target* through a staged sibling, with *install_id* recorded."""
    import yaml

    from core.infrastructure.extension_runtime.atomic_publish import rename_no_replace
    from core.infrastructure.extension_runtime.tree_modes import apply_extension_directory_mode

    _make_directories(target.parent, apply_extension_directory_mode)
    staged = target.parent / f".{target.name}.materialize-{uuid.uuid4().hex[:8]}"
    try:
        shutil.copytree(source, staged, symlinks=False)
        metadata_path = staged / INSTALL_METADATA_FILENAME
        payload: dict[str, Any] = {}
        if metadata_path.is_file():
            loaded = yaml.safe_load(metadata_path.read_text(encoding="utf-8")) or {}
            payload = dict(loaded) if isinstance(loaded, dict) else {}
        payload["install_id"] = install_id
        python_deps = payload.get("python_dependencies")
        if isinstance(python_deps, dict):
            site_dir = str(python_deps.get("site_dir") or "")
            # The site directory lives under the active folder of the install.
            if site_dir.startswith(str(source_active)):
                target_active = target.parent.parent.parent / source_active.name
                python_deps["site_dir"] = str(target_active) + site_dir[len(str(source_active)) :]
        mode = stat.S_IMODE(metadata_path.stat().st_mode) if metadata_path.exists() else 0o640
        metadata_path.write_text(yaml.safe_dump(payload, sort_keys=True), encoding="utf-8")
        metadata_path.chmod(mode)
        rename_no_replace(staged, target)
    finally:
        if staged.exists():
            shutil.rmtree(staged, ignore_errors=True)


def _make_directories(directory: Path, apply_mode: Callable[..., Any]) -> None:
    """Create *directory* and its missing parents with the tree's directory mode."""
    missing: list[Path] = []
    current = directory
    while not current.exists():
        missing.append(current)
        current = current.parent
    for path in reversed(missing):
        path.mkdir()
        apply_mode(path.chmod)


def _activate(*, active_root: Path, release_root: Path) -> None:
    staged_link = active_root.parent / f".{active_root.name}.link-{uuid.uuid4().hex[:8]}"
    try:
        staged_link.symlink_to(
            os.path.relpath(release_root, active_root.parent), target_is_directory=True
        )
        os.replace(staged_link, active_root)
    finally:
        if staged_link.is_symlink():
            staged_link.unlink()


def materialize_account_releases(
    installs: Iterable[Mapping[str, Any]], *, root: str | Path | None = None
) -> int:
    """Give each listed install of a non-installation account its own release directory.

    *installs* are rows with ``account_id``, ``extension_id``, ``install_id`` and
    ``bundle_root`` (the release directory the database records for the install). An
    install whose directory is missing gets a copy of the same release from the
    installation account's tree, and its active link. A missing source is logged and
    left for a reinstall; nothing is ever overwritten.
    """
    base = Path(root) if root is not None else None
    installation_tree = account_extensions_root("", root=base)
    created = 0
    for row in installs:
        account_id = str(row.get("account_id") or "").strip()
        extension_id = str(row.get("extension_id") or "").strip()
        install_id = str(row.get("install_id") or "").strip()
        bundle_root = str(row.get("bundle_root") or "").strip()
        if not (account_id and extension_id and install_id and bundle_root):
            continue
        tree = account_extensions_root(account_id, root=base)
        if tree == installation_tree or account_tree_account_id(tree, root=base) != account_id:
            continue
        release_root = Path(os.path.abspath(bundle_root))
        parts = _release_parts(release_root, tree)
        try:
            folder = extension_folder_name(extension_id)
        except ValueError:
            continue
        if parts is None or parts[0] != folder:
            continue
        active_root = tree / folder
        try:
            if not release_root.exists():
                source = installation_tree / ".releases" / folder / parts[1]
                if not source.is_dir() or source.is_symlink():
                    logger.warning(
                        "Extension %s of account %s has no release to copy from (%s)",
                        extension_id,
                        account_id,
                        source,
                    )
                    continue
                _copy_release(
                    source=source,
                    target=release_root,
                    install_id=install_id,
                    source_active=installation_tree / folder,
                )
                created += 1
            if not (active_root.is_symlink() and active_root.resolve() == release_root.resolve()):
                if active_root.exists() and not active_root.is_symlink():
                    logger.warning(
                        "Extension folder %s is not a release link; left as it is", active_root
                    )
                    continue
                _activate(active_root=active_root, release_root=release_root)
            _owned_like_root(tree, installation_tree)
        except OSError as exc:
            logger.warning(
                "Extension %s of account %s could not get its own release: %s",
                extension_id,
                account_id,
                exc,
            )
    return created


def _owned_like_root(tree: Path, base: Path) -> None:
    """A root process (a one-shot upgrade) leaves the tree owned like the extensions root.

    The extension installer, which later updates or removes it, writes as the root's
    owner.
    """
    if not hasattr(os, "geteuid") or os.geteuid() != 0:
        return
    owner = base.stat()
    for directory in (base / ACCOUNTS_DIRNAME, tree):
        os.lchown(directory, owner.st_uid, owner.st_gid)
    for path in tree.rglob("*"):
        os.lchown(path, owner.st_uid, owner.st_gid)


def installs_to_materialize(connection: Any) -> list[dict[str, Any]]:
    """Every install of a non-installation account with the release directory it records."""
    from core.infrastructure.config.platform_identity import DEFAULT_ACCOUNT_ID

    with connection.cursor() as cur:
        cur.execute(
            """
            SELECT ei.account_id::text, ei.extension_id, ei.install_id,
                   COALESCE(er.descriptor_jsonb->>'bundle_root', '')
              FROM extension_installs ei
              JOIN extension_releases er ON er.release_id = ei.release_id
             WHERE ei.account_id::text <> %s
               AND ei.state IN ('active', 'disabled')
            """,
            (str(DEFAULT_ACCOUNT_ID),),
        )
        rows = cur.fetchall() or []
    result: list[dict[str, Any]] = []
    for row in rows:
        values = list(row.values()) if isinstance(row, Mapping) else list(row)
        result.append(
            {
                "account_id": values[0],
                "extension_id": values[1],
                "install_id": values[2],
                "bundle_root": values[3],
            }
        )
    return result


def managed_root_is_writable(root: str | Path | None = None) -> bool:
    """Whether this process writes the managed extensions root (the installer on Compact)."""
    base = Path(root) if root is not None else account_extensions_root("")
    return base.is_dir() and os.access(base, os.W_OK | os.X_OK)


__all__ = [
    "installs_to_materialize",
    "managed_root_is_writable",
    "materialize_account_releases",
    "reconcile_account_cleanups",
    "recover_account_publications",
    "scan_account_trees",
]
