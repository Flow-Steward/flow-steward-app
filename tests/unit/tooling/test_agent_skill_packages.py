"""The Operator and Developer agent skill packages install on their own.

Each package directory is a complete plugin root: its client manifests, its
icon, its skills, and a byte-identical copy of every shared skill. Everything
that is not edited by hand is rendered from one source
(`docs/agent-skills/packages.json`, `docs/agent-skills/shared/skills/`, the
product favicon) by `infra/tooling/agent-skills/sync_packages.py`.
"""

from __future__ import annotations

import importlib.util
import json
import re
import shutil
import subprocess
import sys
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[3]
SKILLS_DIR = ROOT / "docs" / "agent-skills"
SYNC_SCRIPT = ROOT / "infra" / "tooling" / "agent-skills" / "sync_packages.py"
# The single source names the favicon, so a move of the favicon is one edit.
ICON_SOURCE = (
    ROOT / json.loads((SKILLS_DIR / "packages.json").read_text(encoding="utf-8"))["icon_source"]
)

#: Core's checker of system descriptions; the describe-system skill ships a copy.
CHECKER = Path("core/application/knowledge_base/system_standard.py")
DESCRIBE_SKILL = SKILLS_DIR / "flow-steward-developer" / "skills" / "flow-steward-describe-system"
SHARED = {"flow-steward-report-issue"}
PACKAGE_SKILLS = {
    "flow-steward-operator": {
        "flow-steward-workflow-authoring",
        "flow-steward-company-knowledge",
        "flow-steward-load-knowledge",
        "flow-steward-migrate-workflow",
        "flow-steward-publish-workflow",
    }
    | SHARED,
    "flow-steward-developer": {
        "flow-steward-extension-authoring",
        "flow-steward-publish-extension",
        "flow-steward-describe-system",
    }
    | SHARED,
}
ALL_SKILLS = set().union(*PACKAGE_SKILLS.values())
_FRONTMATTER_NAME = re.compile(r"\A---\nname: ([a-z0-9-]+)\ndescription: .+?\n---\n", re.S)
_MARKDOWN_LINK = re.compile(r"\]\(([^)#\s]+)(?:#[^)]*)?\)")
_SVG_NAMESPACE = 'xmlns="http://www.w3.org/2000/svg"'


def _sync_module() -> ModuleType:
    spec = importlib.util.spec_from_file_location("sync_packages", SYNC_SCRIPT)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def _package_files(package: str) -> list[Path]:
    return sorted(path for path in (SKILLS_DIR / package).rglob("*") if path.is_file())


def _copy_sources(tmp_path: Path) -> Path:
    shutil.copytree(SKILLS_DIR, tmp_path / "docs" / "agent-skills")
    icon = tmp_path / ICON_SOURCE.relative_to(ROOT)
    icon.parent.mkdir(parents=True)
    shutil.copy2(ICON_SOURCE, icon)
    shutil.copytree(ROOT / CHECKER.parent, tmp_path / CHECKER.parent)
    return tmp_path


def _json(path: Path) -> dict[str, Any]:
    data: dict[str, Any] = json.loads(path.read_text(encoding="utf-8"))
    return data


def test_the_retired_combined_package_is_gone() -> None:
    assert not (SKILLS_DIR / "flow-steward").exists()
    assert sorted(path.name for path in SKILLS_DIR.iterdir() if path.is_dir()) == sorted(
        [*PACKAGE_SKILLS, "shared", "publishing", ".claude-plugin"]
    )


def test_every_shared_copy_matches_its_single_source() -> None:
    sync = _sync_module()

    assert set(sync.PACKAGES) == set(PACKAGE_SKILLS)
    assert set(sync.shared_skill_names(ROOT)) == SHARED
    assert sync.drift(ROOT) == []
    assert sync.main(["--check", "--repo-root", str(ROOT)]) == 0


def test_sync_restores_a_drifted_or_extra_copy(tmp_path: Path) -> None:
    sync = _sync_module()
    _copy_sources(tmp_path)
    operator_copy = (
        tmp_path / "docs/agent-skills/flow-steward-operator/skills/flow-steward-report-issue"
    )
    (operator_copy / "SKILL.md").write_text("edited copy\n", encoding="utf-8")
    (operator_copy / "stray.md").write_text("only here\n", encoding="utf-8")
    shutil.rmtree(tmp_path / "docs/agent-skills/flow-steward-developer/skills" / next(iter(SHARED)))

    assert len(sync.drift(tmp_path)) == 3
    assert sync.main(["--check", "--repo-root", str(tmp_path)]) == 1

    assert sorted(sync.sync(tmp_path)) == [
        "docs/agent-skills/flow-steward-developer/skills/flow-steward-report-issue",
        "docs/agent-skills/flow-steward-operator/skills/flow-steward-report-issue",
    ]
    assert sync.drift(tmp_path) == []
    assert sync.sync(tmp_path) == []


def test_sync_restores_a_hand_edited_or_missing_generated_file(tmp_path: Path) -> None:
    sync = _sync_module()
    _copy_sources(tmp_path)
    operator = tmp_path / "docs/agent-skills/flow-steward-operator"
    native = operator / ".claude-plugin" / "plugin.json"
    native.write_text(json.dumps({**_json(native), "version": "9.9.9"}), encoding="utf-8")
    (operator / ".cursor-plugin" / "plugin.json").unlink()

    assert sync.drift(tmp_path) == [
        "docs/agent-skills/flow-steward-operator/.claude-plugin/plugin.json: "
        "differs from what docs/agent-skills/packages.json renders",
        "docs/agent-skills/flow-steward-operator/.cursor-plugin/plugin.json: missing",
    ]
    assert sorted(sync.sync(tmp_path)) == [
        "docs/agent-skills/flow-steward-operator/.claude-plugin/plugin.json",
        "docs/agent-skills/flow-steward-operator/.cursor-plugin/plugin.json",
    ]
    assert sync.drift(tmp_path) == []


def test_the_describe_system_skill_ships_the_checker_core_uses(tmp_path: Path) -> None:
    scripts = DESCRIBE_SKILL / "scripts"
    standards = ROOT / CHECKER.parent / "standards"

    assert (scripts / "check_description.py").read_bytes() == (ROOT / CHECKER).read_bytes()
    assert {path.name: path.read_bytes() for path in (scripts / "standards").iterdir()} == {
        path.name: path.read_bytes() for path in standards.iterdir()
    }

    sync = _sync_module()
    _copy_sources(tmp_path)
    with (tmp_path / CHECKER).open("a", encoding="utf-8") as checker:
        checker.write("# changed in Core\n")
    (tmp_path / CHECKER.parent / "standards" / "v2.yaml").write_text("next\n", encoding="utf-8")
    folder = "docs/agent-skills/flow-steward-developer/skills/flow-steward-describe-system/scripts"
    assert sorted(sync.sync(tmp_path)) == [
        f"{folder}/check_description.py",
        f"{folder}/standards/v2.yaml",
    ]


def test_the_copied_skill_checks_its_own_example_on_its_own(tmp_path: Path) -> None:
    alone = tmp_path / "skill"
    shutil.copytree(DESCRIBE_SKILL, alone)
    done = subprocess.run(
        [sys.executable, "-I", str(alone / "scripts/check_description.py"), str(alone / "example")],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        check=False,
    )
    assert done.returncode == 0, done.stdout + done.stderr
    assert "Ready" in done.stdout


def test_a_metadata_change_in_the_source_reaches_every_manifest(tmp_path: Path) -> None:
    sync = _sync_module()
    _copy_sources(tmp_path)
    sources_path = tmp_path / "docs/agent-skills/packages.json"
    sources = _json(sources_path)
    package = sources["packages"]["flow-steward-developer"]
    major, minor, patch = (int(part) for part in package["version"].split("."))
    bumped = f"{major}.{minor}.{patch + 1}"
    package["version"] = bumped
    sources_path.write_text(json.dumps(sources), encoding="utf-8")

    assert sorted(sync.sync(tmp_path)) == [
        f"docs/agent-skills/flow-steward-developer/{name}"
        for name in (".claude-plugin/plugin.json", ".cursor-plugin/plugin.json", "plugin.json")
    ]
    root = tmp_path / "docs/agent-skills/flow-steward-developer"
    for manifest in ("plugin.json", ".claude-plugin/plugin.json", ".cursor-plugin/plugin.json"):
        assert _json(root / manifest)["version"] == bumped


@pytest.mark.parametrize("package", sorted(PACKAGE_SKILLS))
def test_package_manifests_name_the_package_and_agree(package: str) -> None:
    root = SKILLS_DIR / package
    portable = _json(root / "plugin.json")
    native = _json(root / ".claude-plugin" / "plugin.json")
    cursor = _json(root / ".cursor-plugin" / "plugin.json")
    spec = _json(SKILLS_DIR / "packages.json")["packages"][package]

    assert re.fullmatch(r"\d+\.\d+\.\d+", spec["version"])
    shared = ("name", "version", "description", "author", "license", "keywords")
    for manifest in (portable, native, cursor):
        assert {key: manifest[key] for key in shared} == {key: portable[key] for key in shared}
    assert portable["name"] == package
    assert portable["version"] == spec["version"]
    # The Agent Plugins 1.0.0 schema allows no other top-level property.
    assert set(portable) <= {
        "$schema",
        "name",
        "version",
        "description",
        "author",
        "homepage",
        "repository",
        "license",
        "keywords",
        "extensions",
    }
    assert portable["$schema"] == "https://agent-plugins.org/schemas/1.0.0/plugin.schema.json"
    assert native["displayName"] == spec["display_name"]


@pytest.mark.parametrize("package", sorted(PACKAGE_SKILLS))
def test_openai_directory_fields_fit_the_listing_limits(package: str) -> None:
    root = SKILLS_DIR / package
    interface = _json(root / "plugin.json")["extensions"]["com.openai"]["interface"]

    assert 0 < len(interface["displayName"]) <= 30
    assert 0 < len(interface["shortDescription"]) <= 30
    assert 0 < len(interface["longDescription"]) <= 4000
    assert 0 < len(interface["developerName"]) <= 80
    assert interface["category"]
    for icon in (interface["logo"], interface["composerIcon"]):
        assert icon.startswith("./")
        assert (root / icon).is_file()


@pytest.mark.parametrize("package", sorted(PACKAGE_SKILLS))
def test_catalog_listings_link_to_the_product_site(package: str) -> None:
    """The directories take their public links from these exact manifest fields."""
    root = SKILLS_DIR / package
    native = _json(root / ".claude-plugin" / "plugin.json")
    portable = _json(root / "plugin.json")
    interface = portable["extensions"]["com.openai"]["interface"]
    site = "https://flowsteward.org/"

    for homepage in (
        native["homepage"],
        portable["homepage"],
        _json(root / ".cursor-plugin" / "plugin.json")["homepage"],
        interface["websiteURL"],
    ):
        assert homepage == site
    assert native["documentationUrl"].startswith("https://docs.flowsteward.org/")
    for claude_field, openai_field in (
        ("supportUrl", "supportURL"),
        ("privacyPolicyUrl", "privacyPolicyURL"),
        ("termsOfServiceUrl", "termsOfServiceURL"),
    ):
        assert native[claude_field] == interface[openai_field]
        assert native[claude_field].startswith("https://")
        assert len(native[claude_field]) <= 1024
    assert native["privacyPolicyUrl"].startswith(site)
    assert native["termsOfServiceUrl"].startswith(site)
    assert f"]({site})" in (root / "README.md").read_text(encoding="utf-8")


@pytest.mark.parametrize("package", sorted(PACKAGE_SKILLS))
def test_icon_is_the_product_favicon_on_a_square_canvas(package: str) -> None:
    icon = (SKILLS_DIR / package / "assets" / "icon.svg").read_bytes()
    source = ICON_SOURCE.read_bytes()
    box = re.search(rb'viewBox="(\S+) (\S+) (\S+) (\S+)"', icon)

    assert box is not None
    assert box.group(3) == box.group(4)
    assert re.sub(rb'viewBox="[^"]*"', b"", icon) == re.sub(rb'viewBox="[^"]*"', b"", source)
    assert (
        _json(SKILLS_DIR / package / ".cursor-plugin" / "plugin.json")["logo"] == "assets/icon.svg"
    )
    assert (
        _json(SKILLS_DIR / package / ".claude-plugin" / "plugin.json")["icon"]
        == "./assets/icon.svg"
    )


def test_only_operator_declares_an_mcp_server_and_only_for_claude() -> None:
    operator = SKILLS_DIR / "flow-steward-operator"
    native = _json(operator / ".claude-plugin" / "plugin.json")
    options = native["userConfig"]
    server = native["mcpServers"]["flow-steward"]

    assert set(options) == {"mcp_url", "mcp_token"}
    assert all(option["required"] is True for option in options.values())
    assert options["mcp_token"]["sensitive"] is True
    assert "sensitive" not in options["mcp_url"]
    assert server == {
        "type": "http",
        "url": "${user_config.mcp_url}",
        "headers": {"Authorization": "Bearer ${user_config.mcp_token}"},
    }
    developer = _json(SKILLS_DIR / "flow-steward-developer" / ".claude-plugin" / "plugin.json")
    assert not {"userConfig", "mcpServers"} & set(developer)
    for package in PACKAGE_SKILLS:
        for manifest in ("plugin.json", ".cursor-plugin/plugin.json"):
            assert not {"mcpServers", "variables", "userConfig"} & set(
                _json(SKILLS_DIR / package / manifest)
            )


def test_claude_marketplace_lists_both_packages_from_their_folders() -> None:
    marketplace = _json(SKILLS_DIR / ".claude-plugin" / "marketplace.json")

    assert marketplace["name"] == "flow-steward"
    assert [entry["name"] for entry in marketplace["plugins"]] == list(PACKAGE_SKILLS)
    for entry in marketplace["plugins"]:
        assert entry["source"] == f"./{entry['name']}"
        assert "version" not in entry
        assert (SKILLS_DIR / entry["source"] / ".claude-plugin" / "plugin.json").is_file()


@pytest.mark.parametrize("package", sorted(PACKAGE_SKILLS))
def test_package_ships_exactly_its_skills_under_their_own_names(package: str) -> None:
    skills = SKILLS_DIR / package / "skills"

    assert {path.name for path in skills.iterdir()} == PACKAGE_SKILLS[package]
    for name in PACKAGE_SKILLS[package]:
        match = _FRONTMATTER_NAME.match((skills / name / "SKILL.md").read_text(encoding="utf-8"))
        assert match, f"{package}/{name}: SKILL.md needs name and description front matter"
        assert match.group(1) == name


@pytest.mark.parametrize("package", sorted(PACKAGE_SKILLS))
def test_package_needs_no_skill_from_the_other_package(package: str) -> None:
    foreign = ALL_SKILLS - PACKAGE_SKILLS[package]
    for path in _package_files(package):
        text = path.read_text(encoding="utf-8")
        named = {name for name in foreign if name in text}
        assert not named, f"{path.relative_to(ROOT)} names {sorted(named)}"


@pytest.mark.parametrize("package", sorted(PACKAGE_SKILLS))
def test_relative_links_stay_inside_the_package(package: str) -> None:
    root = (SKILLS_DIR / package).resolve()
    for path in _package_files(package):
        if path.suffix != ".md":
            continue
        for target in _MARKDOWN_LINK.findall(path.read_text(encoding="utf-8")):
            if "://" in target or target.startswith("mailto:"):
                continue
            resolved = (path.parent / target).resolve()
            assert resolved.is_relative_to(root), f"{path.relative_to(ROOT)} -> {target}"
            assert resolved.exists(), f"{path.relative_to(ROOT)} -> {target}"


@pytest.mark.parametrize("package", sorted(PACKAGE_SKILLS))
def test_package_carries_no_endpoint_token_or_server_configuration(package: str) -> None:
    names = {path.name for path in _package_files(package)}
    assert not names & {".mcp.json", "mcp.json", ".env"}
    for path in _package_files(package):
        text = path.read_text(encoding="utf-8").replace(_SVG_NAMESPACE, "")
        assert "http://" not in text, path
        assert not re.search(r"\blocalhost\b|\b\d{1,3}(?:\.\d{1,3}){3}\b", text), path
        assert not re.search(r"Bearer\s+[A-Za-z0-9._~+/-]{8,}", text), path


def test_developer_package_installs_nothing_and_needs_no_outside_rules() -> None:
    """Plugin directories hold back a package that sets up a machine or takes rules elsewhere."""
    for path in _package_files("flow-steward-developer"):
        text = path.read_text(encoding="utf-8")
        for forbidden in (
            "./install.sh",
            "pre-commit install",
            "gh repo fork",
            "git clone",
            "plugin marketplace",
            "plugin install",
            "extensions install /",
            "pip install",
            "AGENTS.md",
            "source of truth",
        ):
            assert forbidden not in text, f"{path.relative_to(ROOT)}: {forbidden}"


def test_web_ui_bundle_is_both_packages_as_a_sync_leaves_them(tmp_path: Path) -> None:
    sync = _sync_module()
    _copy_sources(tmp_path)
    # The bundle is written only into a checkout that has the web UI.
    assert sync.WEB_BUNDLE_FILE.as_posix() not in sync.generated_files(tmp_path)
    web_ui = tmp_path / sync.WEB_UI_PACKAGE_JSON
    web_ui.parent.mkdir(parents=True, exist_ok=True)
    web_ui.write_text("{}\n", encoding="utf-8")
    operator = tmp_path / "docs/agent-skills/flow-steward-operator"
    (operator / ".claude-plugin" / "plugin.json").write_text("{}\n", encoding="utf-8")
    pycache = operator / "skills" / "flow-steward-migrate-workflow" / "scripts" / "__pycache__"
    pycache.mkdir()
    (pycache / "n8n.cpython-312.pyc").write_bytes(b"\0")

    assert sync.WEB_BUNDLE_FILE.as_posix() in sync.sync(tmp_path)
    assert sync.drift(tmp_path) == []
    bundle = _json(tmp_path / sync.WEB_BUNDLE_FILE)

    def shipped(package: Path) -> dict[str, str]:
        return {
            path.relative_to(package).as_posix(): path.read_text(encoding="utf-8")
            for path in sorted(package.rglob("*"))
            if path.is_file() and "__pycache__" not in path.parts
        }

    developer = tmp_path / "docs/agent-skills/flow-steward-developer"
    assert bundle["packages"] == {
        "flow-steward-operator": shipped(operator),
        "flow-steward-developer": shipped(developer),
    }
    assert json.loads(bundle["marketplace"]) == _json(
        tmp_path / "docs/agent-skills/.claude-plugin/marketplace.json"
    )

    (operator / "README.md").write_text("changed\n", encoding="utf-8")
    assert sync.drift(tmp_path) == [
        f"{sync.WEB_BUNDLE_FILE.as_posix()}: differs from what docs/agent-skills/packages.json renders"
    ]


def test_a_report_is_prepared_in_order_and_asked_for_by_its_workflow() -> None:
    skill = SKILLS_DIR / "flow-steward-operator" / "skills" / "flow-steward-workflow-authoring"
    text = (skill / "references" / "dataset-queries.md").read_text(encoding="utf-8")
    order = [
        "Settle the meaning",
        "Reuse a ready query",
        "`dataset_query_validate(",
        "`dataset_query_preview`",
        "in plain words how the figure is made",
        "`dataset_query_save`",
        "## Build the report",
        "`format: report`",
    ]
    assert [text.index(step) for step in order] == sorted(text.index(step) for step in order)
    assert "question to the user **before** any SQL" in text

    chat = (skill / "SKILL.md").read_text(encoding="utf-8")
    chat = chat[chat.index("## Figures, reports and actions") : chat.index("## Knowledge in a")]
    for rule in ("clear yes", "no_workflow=true", "workflow_contract", "do not\ncalculate"):
        assert rule in chat, rule


def test_the_skills_follow_a_request_from_one_system_to_the_next() -> None:
    describe = (DESCRIBE_SKILL / "SKILL.md").read_text(encoding="utf-8")
    update = describe[describe.index("## Bring it up to date") :]
    for kind in ("repository", "API specification", "documentation service", "schema snapshot"):
        assert f"| {kind}" in update or f"{kind} |" in update, kind
    assert "`studied_from`" in update and "never the card of the other system" in update

    assert "`standard.manifest`: after an update always send that card too" in " ".join(
        describe.split()
    )

    author = SKILLS_DIR / "flow-steward-operator" / "skills" / "flow-steward-workflow-authoring"
    text = (author / "SKILL.md").read_text(encoding="utf-8")
    order = (
        "`system_card` of every such",
        "`exchanges`",
        "`field_there`",
        "which systems you used",
    )
    assert [text.index(part) for part in order] == sorted(text.index(part) for part in order)


#: How long a page is, and which page comes next: the same everywhere.
_PAGING = {"limit", "cursor"}


def test_every_knowledge_and_query_tool_is_explained_to_the_assistant(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A new tool or parameter that no skill names stays unused, or is used wrongly."""
    monkeypatch.setenv("FS_MCP_AUTH_DISABLED", "1")
    from core.entrypoints.mcp.server import mcp

    skills = "\n".join(
        path.read_text(encoding="utf-8")
        for name in (
            "flow-steward-company-knowledge",
            "flow-steward-load-knowledge",
            "flow-steward-workflow-authoring",
        )
        for path in (SKILLS_DIR / "flow-steward-operator" / "skills" / name).rglob("*.md")
    )
    tools = {
        name: tool
        for name, tool in mcp._tool_manager._tools.items()
        if name.startswith(("knowledge_", "dataset_query_")) or name in {"search", "fetch"}
    }
    assert {"knowledge_search", "dataset_query_save", "search", "fetch"} <= set(tools)
    assert [name for name in sorted(tools) if f"`{name}" not in skills] == []

    explained = f"{skills}\n{mcp.instructions}"
    missing = [
        f"{name}: {parameter}"
        for name, tool in sorted(tools.items())
        for parameter in tool.parameters.get("properties", {})
        if parameter not in _PAGING and not re.search(rf"\b{parameter}\b", explained)
    ]
    assert missing == []


def test_the_rules_for_company_knowledge_are_in_one_skill_only() -> None:
    skills = SKILLS_DIR / "flow-steward-operator" / "skills"
    knowledge = (skills / "flow-steward-company-knowledge" / "SKILL.md").read_text(encoding="utf-8")
    loading = (skills / "flow-steward-load-knowledge" / "SKILL.md").read_text(encoding="utf-8")
    building = (skills / "flow-steward-workflow-authoring" / "SKILL.md").read_text(encoding="utf-8")
    for tool in ("knowledge_save_draft", "knowledge_publish"):
        assert f"`{tool}" in knowledge
        assert f"`{tool}" not in building
    for tool in ("knowledge_add_file", "knowledge_upload_link", "knowledge_load_file"):
        assert f"`{tool}" in loading
        assert f"`{tool}" not in knowledge + building
    assert "`flow-steward-load-knowledge` skill" in knowledge
    assert "`flow-steward-company-knowledge` skill" in loading
    assert "`flow-steward-company-knowledge` skill" in building
    assert "`flow-steward-workflow-authoring`" in knowledge
    assert "`flow-steward-workflow-authoring` skill" in loading
    order = ["## 1. Look and agree", "## 2. Store", "## 4. Try 5 to 10", "## 5. Load the rest"]
    order += ["## 6. Compare"]
    assert [loading.index(step) for step in order] == sorted(map(loading.index, order))
