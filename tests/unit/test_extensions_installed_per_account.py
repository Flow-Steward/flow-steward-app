"""Every account installs its own extensions (ADR 0084 section 12)."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
import yaml

from core.application.auth.config import DEFAULT_ACCOUNT_ID
from core.application.extensions.install import ExtensionInstallStore
from core.application.management.errors import ServiceValidationError
from core.application.management.scope import ScopeContext
from core.infrastructure.extension_runtime import account_roots
from core.infrastructure.extension_runtime.account_roots import (
    ACCOUNTS_DIRNAME,
    account_extensions_root,
    acting_extension_account,
    acting_extension_account_id,
    iter_account_extension_roots,
    managed_extensions_root,
)
from core.infrastructure.extension_runtime.account_tree_maintenance import (
    INSTALL_METADATA_FILENAME,
    materialize_account_releases,
    scan_account_trees,
)

COMPANY_D = "02f03bb7-5491-41e8-98e7-6d4e07263f6a"
COMPANY_E = "0e13a490-06d0-4cd7-997b-cfa90837c388"


@pytest.fixture
def extensions_root(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    root = tmp_path / "extensions"
    root.mkdir()
    monkeypatch.setattr(account_roots, "_extensions_root", lambda: root)
    return root


def _admin(account_id: str) -> ScopeContext:
    return ScopeContext(account_id=account_id, actor_id="admin", principal_type="admin")


def test_each_account_has_its_own_tree(extensions_root: Path) -> None:
    assert account_extensions_root(DEFAULT_ACCOUNT_ID) == extensions_root
    assert account_extensions_root(COMPANY_D) == extensions_root / ACCOUNTS_DIRNAME / COMPANY_D
    with pytest.raises(ValueError):
        account_extensions_root("../escape")


def test_lifecycle_code_acts_in_the_bound_account_only(extensions_root: Path) -> None:
    assert acting_extension_account_id() == DEFAULT_ACCOUNT_ID
    with acting_extension_account(COMPANY_D):
        assert managed_extensions_root() == extensions_root / ACCOUNTS_DIRNAME / COMPANY_D
        with acting_extension_account(COMPANY_E):
            assert acting_extension_account_id() == COMPANY_E
        assert acting_extension_account_id() == COMPANY_D
    assert managed_extensions_root() == extensions_root


def test_an_account_lists_only_its_own_installs() -> None:
    store = ExtensionInstallStore()
    store.install(extension_id="acme.records-api", account_id=DEFAULT_ACCOUNT_ID, version="0.2.12")
    store.install(
        extension_id="acme.search-index",
        account_id=DEFAULT_ACCOUNT_ID,
        version="1.0.7",
        visibility="global",
    )
    store.install(extension_id="acme.records-api", account_id=COMPANY_D, version="0.2.10")

    listed = store.list_for_account(COMPANY_D, include_global=True)

    assert [(row.extension_id, row.version) for row in listed] == [("acme.records-api", "0.2.10")]
    assert store.list_for_account(COMPANY_E, include_global=True) == []


def test_a_company_resolves_only_its_own_install() -> None:
    from core.infrastructure.extension_runtime.extension_runtime_helpers import (
        extension_install_account,
    )

    class _Store:
        def __init__(self, owners: dict[str, str]) -> None:
            self.owners = owners

        def get_extension_account_access(self, extension_key: str, *, account_id: str) -> Any:
            if self.owners.get(account_id) != extension_key:
                return None
            return {"access": "owner", "owner_account_id": account_id, "install_state": "active"}

    store = _Store({DEFAULT_ACCOUNT_ID: "acme.records-api", COMPANY_D: "acme.records-api"})

    assert extension_install_account(store, "acme.records-api", COMPANY_D)[0] == COMPANY_D
    assert extension_install_account(store, "acme.records-api", COMPANY_E)[0] is None
    assert (
        extension_install_account(store, "acme.records-api", DEFAULT_ACCOUNT_ID)[0]
        == DEFAULT_ACCOUNT_ID
    )


def test_a_catalog_install_runs_in_the_callers_account(monkeypatch: pytest.MonkeyPatch) -> None:
    from core.application.extensions.archive_install_service import ExtensionArchiveInstallService

    service = ExtensionArchiveInstallService.__new__(ExtensionArchiveInstallService)
    seen: list[str] = []

    def _install(**_kwargs: Any) -> str:
        seen.append(acting_extension_account_id())
        return "installed"

    monkeypatch.setattr(service, "_install_extension_archive_in_account", _install)

    result = service.install_extension_archive(
        filename="acme.records-api-0.2.12.zip",
        content=b"zip",
        scope=_admin(COMPANY_D),
        _from_catalog=True,
    )

    assert result == "installed"
    assert seen == [COMPANY_D]


def test_a_company_does_not_upload_a_raw_package(monkeypatch: pytest.MonkeyPatch) -> None:
    from core.application.extensions.archive_install_service import ExtensionArchiveInstallService

    service = ExtensionArchiveInstallService.__new__(ExtensionArchiveInstallService)
    monkeypatch.setattr(
        service,
        "_install_extension_archive_in_account",
        lambda **_kwargs: pytest.fail("a raw package must not reach the installer"),
    )

    with pytest.raises(ServiceValidationError, match="installation account"):
        service.install_extension_archive(
            filename="vendor.zip", content=b"zip", scope=_admin(COMPANY_D)
        )


def _write_release(tree: Path, folder: str, name: str, install_id: str) -> Path:
    release = tree / ".releases" / folder / name
    release.mkdir(parents=True)
    (release / "extension.yaml").write_text("extension_id: acme.records-api\n", encoding="utf-8")
    (release / INSTALL_METADATA_FILENAME).write_text(
        yaml.safe_dump({"install_id": install_id, "python_dependencies": {"mode": "none"}}),
        encoding="utf-8",
    )
    (tree / folder).symlink_to(Path(".releases") / folder / name, target_is_directory=True)
    return release


def test_a_migrated_install_gets_its_own_copy_of_the_release(extensions_root: Path) -> None:
    _write_release(extensions_root, "acme_records_api", "0.2.12-abc", "pi_main")
    company_tree = extensions_root / ACCOUNTS_DIRNAME / COMPANY_D
    target = company_tree / ".releases" / "acme_records_api" / "0.2.12-abc"
    row = {
        "account_id": COMPANY_D,
        "extension_id": "acme.records-api",
        "install_id": "pi_company",
        "bundle_root": str(target),
    }

    assert materialize_account_releases([row], root=extensions_root) == 1
    assert materialize_account_releases([row], root=extensions_root) == 0

    metadata = yaml.safe_load((target / INSTALL_METADATA_FILENAME).read_text(encoding="utf-8"))
    assert metadata["install_id"] == "pi_company"
    assert (company_tree / "acme_records_api").resolve() == target.resolve()
    source_metadata = extensions_root / ".releases/acme_records_api/0.2.12-abc"
    assert "pi_main" in (source_metadata / INSTALL_METADATA_FILENAME).read_text(encoding="utf-8")


def test_a_release_without_a_source_is_left_for_a_reinstall(extensions_root: Path) -> None:
    target = extensions_root / ACCOUNTS_DIRNAME / COMPANY_D / ".releases/acme_records_api/1.0.0-x"
    row = {
        "account_id": COMPANY_D,
        "extension_id": "acme.records-api",
        "install_id": "pi_company",
        "bundle_root": str(target),
    }

    assert materialize_account_releases([row], root=extensions_root) == 0
    assert not target.exists()


def test_a_scan_of_the_root_never_sees_another_accounts_tree(extensions_root: Path) -> None:
    (extensions_root / ACCOUNTS_DIRNAME / COMPANY_D / "acme_records_api").mkdir(parents=True)
    (extensions_root / "acme_search_index").mkdir()

    def _scan(root: str) -> list[dict[str, Any]]:
        return [
            {"extension_key": child.name, "bundle_root": str(child)}
            for child in sorted(Path(root).iterdir())
            if not child.name.startswith(".")
        ]

    scanned = scan_account_trees(_scan, root=extensions_root)

    assert [account for account, _tree in iter_account_extension_roots(root=extensions_root)] == [
        DEFAULT_ACCOUNT_ID,
        COMPANY_D,
    ]
    # A bundle without an account is the installation account's.
    assert {
        (row["extension_key"], row.get("account_id", DEFAULT_ACCOUNT_ID)) for row in scanned
    } == {
        ("acme_search_index", DEFAULT_ACCOUNT_ID),
        ("acme_records_api", COMPANY_D),
    }


def test_the_filesystem_loader_reads_the_accounts_own_tree(
    extensions_root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from core.infrastructure.extension_runtime import extension_runtime_helpers

    seen: list[Path] = []

    def _load(extension_id: str, **kwargs: Any) -> dict[str, Any]:
        seen.append(Path(kwargs["extensions_root"]))
        return {"extension_key": extension_id}

    monkeypatch.setattr(
        "core.infrastructure.extension_runtime.extension_filesystem_loader."
        "load_extension_from_filesystem",
        _load,
    )

    extension_runtime_helpers.load_extension_from_filesystem(
        "acme.records-api", account_id=COMPANY_D
    )
    with acting_extension_account(COMPANY_E):
        extension_runtime_helpers.load_extension_from_filesystem("acme.records-api")

    assert seen == [
        extensions_root / ACCOUNTS_DIRNAME / COMPANY_D,
        extensions_root / ACCOUNTS_DIRNAME / COMPANY_E,
    ]


def test_the_release_id_of_a_company_is_its_own() -> None:
    from core.application.extensions.command_core_persistence import _account_release_identity

    digest = "ab" * 32

    assert _account_release_identity(digest, DEFAULT_ACCOUNT_ID) == digest
    assert _account_release_identity(digest, "") == digest
    assert _account_release_identity(digest, COMPANY_D) != digest
    assert _account_release_identity(digest, COMPANY_D) != _account_release_identity(
        digest, COMPANY_E
    )


def test_install_requests_ask_the_accounts_own_install() -> None:
    from core.application.extensions.install_requests import ExtensionInstallRequestService

    store = ExtensionInstallStore()
    store.install(extension_id="acme.records-api", account_id=DEFAULT_ACCOUNT_ID, version="0.2.12")
    service = ExtensionInstallRequestService(
        get_store=lambda: SimpleNamespace(),
        get_install_store=lambda: store,
        catalog_name=lambda extension_id: extension_id,
    )

    assert service._in_use("acme.records-api", DEFAULT_ACCOUNT_ID) is True
    assert service._in_use("acme.records-api", COMPANY_D) is False
