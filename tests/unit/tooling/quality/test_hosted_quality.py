from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[4]
SCRIPT = ROOT / "core/entrypoints/cli/scripts/hosted-quality.sh"


def _git(root: Path, *args: str) -> str:
    return subprocess.check_output(["git", "-C", str(root), *args], text=True).strip()


@pytest.fixture
def candidate(tmp_path: Path) -> tuple[Path, dict[str, str]]:
    origin = tmp_path / "origin"
    origin.mkdir()
    _git(origin, "init", "-b", "main")
    _git(origin, "config", "user.name", "Quality test")
    _git(origin, "config", "user.email", "quality@example.invalid")
    (origin / "source.py").write_text("VALUE = 1\n")
    _git(origin, "add", ".")
    _git(origin, "commit", "-m", "Initial main")
    checkout = tmp_path / "checkout"
    subprocess.run(["git", "clone", str(origin), str(checkout)], check=True, capture_output=True)
    _git(checkout, "config", "user.name", "Quality test")
    _git(checkout, "config", "user.email", "quality@example.invalid")
    env = {
        **os.environ,
        "GITHUB_ACTIONS": "true",
        "RUNNER_ENVIRONMENT": "github-hosted",
        "GITHUB_REPOSITORY": "Flow-Steward/flow-steward-app",
        "GITHUB_WORKSPACE": str(checkout),
        "GITHUB_SHA": _git(checkout, "rev-parse", "HEAD"),
        "GITHUB_RUN_ID": "123",
        "GITHUB_RUN_ATTEMPT": "1",
        "GITHUB_JOB": "quality",
        "GITHUB_REF": "refs/heads/release/test-quality",
        "GITHUB_EVENT_NAME": "workflow_dispatch",
        "QUALITY_MODE": "release",
    }
    return origin, env


def _run(env: dict[str, str], command: str = "check-candidate") -> subprocess.CompletedProcess[str]:
    assert SCRIPT.is_file(), "hosted quality adapter is missing"
    return subprocess.run(["bash", str(SCRIPT), command], env=env, text=True, capture_output=True)


def test_current_clean_candidate_is_accepted(candidate: tuple[Path, dict[str, str]]) -> None:
    _, env = candidate
    result = _run(env)
    assert result.returncode == 0, result.stderr
    assert env["GITHUB_SHA"] in result.stdout


def test_main_is_fetched_again_and_stale_candidate_is_rejected(
    candidate: tuple[Path, dict[str, str]],
) -> None:
    origin, env = candidate
    assert _run(env).returncode == 0
    (origin / "source.py").write_text("VALUE = 2\n")
    _git(origin, "commit", "-am", "Advance main during verification")
    result = _run(env)
    assert result.returncode != 0
    assert "Update this branch from origin/main" in result.stderr


@pytest.mark.parametrize("mode", ["pre-release", "release", "release-sonar", "release-full"])
def test_release_candidate_behind_main_is_rejected_with_both_commits(
    candidate: tuple[Path, dict[str, str]], mode: str
) -> None:
    origin, env = candidate
    (origin / "source.py").write_text("VALUE = 2\n")
    _git(origin, "commit", "-am", "Another pull request lands")
    result = _run({**env, "QUALITY_MODE": mode})
    assert result.returncode != 0
    assert _git(origin, "rev-parse", "--short", "HEAD") in result.stderr
    assert env["GITHUB_SHA"][:7] in result.stderr
    assert "Update this branch from origin/main" in result.stderr


@pytest.mark.parametrize("event", ["schedule", "workflow_dispatch"])
def test_full_main_run_keeps_results_for_its_snapshot_when_main_advances(
    candidate: tuple[Path, dict[str, str]], event: str
) -> None:
    origin, env = candidate
    env.update(QUALITY_MODE="release-full", GITHUB_REF="refs/heads/main", GITHUB_EVENT_NAME=event)
    assert _run(env).returncode == 0

    (origin / "source.py").write_text("VALUE = 2\n")
    _git(origin, "commit", "-am", "Advance main during the full run")
    result = _run(env)

    assert result.returncode == 0, result.stderr
    assert "main snapshot" in result.stdout
    assert env["GITHUB_SHA"] in result.stdout
    assert _git(origin, "rev-parse", "HEAD") in result.stdout


def test_full_main_run_rejects_a_snapshot_no_longer_in_main(
    candidate: tuple[Path, dict[str, str]],
) -> None:
    origin, env = candidate
    env.update(QUALITY_MODE="release-full", GITHUB_REF="refs/heads/main")
    _git(origin, "checkout", "--orphan", "replacement")
    _git(origin, "commit", "-m", "Replace main history")
    _git(origin, "branch", "-M", "main")

    result = _run(env)

    assert result.returncode != 0
    assert "::error::" in result.stderr


@pytest.mark.parametrize("mode", ["tier2", "single-check"])
def test_branch_result_behind_main_is_kept_with_a_warning(
    candidate: tuple[Path, dict[str, str]], mode: str
) -> None:
    origin, env = candidate
    (origin / "source.py").write_text("VALUE = 2\n")
    _git(origin, "commit", "-am", "Another pull request lands")
    result = _run({**env, "QUALITY_MODE": mode})
    assert result.returncode == 0, result.stderr
    assert "::warning::" in result.stdout
    assert f"This {mode} result describes this branch only" in result.stdout


@pytest.mark.parametrize("change", ["sha", "tracked", "untracked"])
def test_wrong_or_dirty_candidate_is_rejected(
    candidate: tuple[Path, dict[str, str]], change: str
) -> None:
    _, env = candidate
    root = Path(env["GITHUB_WORKSPACE"])
    if change == "sha":
        env["GITHUB_SHA"] = "a" * 40
    elif change == "tracked":
        (root / "source.py").write_text("VALUE = 3\n")
    else:
        (root / "untracked.py").write_text("VALUE = 3\n")
    result = _run(env)
    assert result.returncode != 0
    assert "candidate" in result.stderr


@pytest.mark.parametrize(
    ("key", "value"),
    [
        ("GITHUB_ACTIONS", "false"),
        ("RUNNER_ENVIRONMENT", "self-hosted"),
        ("GITHUB_REPOSITORY", "other/repository"),
        ("GITHUB_RUN_ID", "../other"),
    ],
)
def test_cleanup_refuses_local_or_unidentified_runner(
    candidate: tuple[Path, dict[str, str]], key: str, value: str
) -> None:
    _, env = candidate
    env[key] = value
    result = _run(env, "cleanup")
    assert result.returncode != 0
    assert "hosted" in result.stderr


def test_toolchain_metadata_does_not_need_docker() -> None:
    source_root = Path(os.environ.get("PYTEST_SOURCE_REPO_ROOT", str(ROOT)))
    result = subprocess.run(
        [
            "bash",
            str(source_root / "core/entrypoints/cli/scripts/lint.sh"),
            "--audit-toolchain-digest",
        ],
        text=True,
        capture_output=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    digest = result.stdout.strip()
    assert len(digest) == 40
    assert all(char in "0123456789abcdef" for char in digest)


@pytest.mark.parametrize(("owned", "auto_removed"), [(True, False), (True, True), (False, False)])
def test_cleanup_checks_identity_before_removing_a_leftover_one_off(
    candidate: tuple[Path, dict[str, str]], owned: bool, auto_removed: bool
) -> None:
    _, env = candidate
    root = Path(env["GITHUB_WORKSPACE"])
    fake_bin = root / "bin"
    fake_bin.mkdir()
    calls = root / "docker-calls.jsonl"
    removed = root / "removed"
    project = "fs-quality-123-1-quality" if owned else "another-project"
    docker = fake_bin / "docker"
    docker.write_text(
        "#!/usr/bin/env python3\n"
        "import json, pathlib, sys\n"
        f"calls = pathlib.Path({str(calls)!r})\n"
        f"removed = pathlib.Path({str(removed)!r})\n"
        "args = sys.argv[1:]\n"
        "with calls.open('a') as out: out.write(json.dumps(args) + '\\n')\n"
        "if args[0] == 'ps' and not removed.exists(): print('abc123')\n"
        f"if args[0] == 'inspect': print({project!r})\n"
        "if args[:2] == ['rm', '-f']:\n"
        "    removed.touch()\n"
        f"    sys.exit({1 if auto_removed else 0})\n"
    )
    docker.chmod(0o755)
    env["PATH"] = f"{fake_bin}:{env['PATH']}"
    result = _run(env, "cleanup")
    recorded = [json.loads(line) for line in calls.read_text().splitlines()]
    if owned:
        assert result.returncode == 0, result.stderr
        assert ["rm", "-f", "abc123"] in recorded
    else:
        assert result.returncode != 0
        assert not any(call[0] == "rm" for call in recorded)
    assert not any("prune" in call for call in recorded)


def test_artifact_ownership_handoff_is_limited_to_owned_outputs(
    candidate: tuple[Path, dict[str, str]],
) -> None:
    _, env = candidate
    root = Path(env["GITHUB_WORKSPACE"])
    for path in ("logs/quality", "logs/coverage", "runner-temp/fs-quality-packages", "bin"):
        (root / path).mkdir(parents=True)
    env["RUNNER_TEMP"] = str(root / "runner-temp")
    calls = root / "ownership.jsonl"
    sudo = root / "bin/sudo"
    sudo.write_text(
        "#!/usr/bin/env python3\nimport json, pathlib, sys\n"
        f"with pathlib.Path({str(calls)!r}).open('a') as out:\n"
        "    out.write(json.dumps(sys.argv[1:]) + '\\n')\n"
    )
    sudo.chmod(0o755)
    env["PATH"] = f"{root / 'bin'}:{env['PATH']}"
    result = _run(env, "prepare-artifacts")
    assert result.returncode == 0, result.stderr
    recorded = [json.loads(line) for line in calls.read_text().splitlines()]
    identity = f"{os.getuid()}:{os.getgid()}"
    assert recorded == [
        ["chown", "-R", identity, "logs/quality"],
        ["chown", "-R", identity, "logs/coverage"],
        ["chown", "-R", identity, str(root / "runner-temp/fs-quality-packages")],
    ]


def test_each_tier3_part_is_restored_from_its_newest_attempt(
    candidate: tuple[Path, dict[str, str]],
) -> None:
    _, env = candidate
    root = Path(env["GITHUB_WORKSPACE"])
    sha = env["GITHUB_SHA"]
    downloads = root / "runner-temp/tier3"
    # "Re-run failed jobs": backend passed in attempt 1, contracts failed there
    # and passed in attempt 2; another commit's part must never be read.
    for name, verdict in (
        (f"tier3-backend-{sha}-1", "backend passed"),
        (f"tier3-contracts-{sha}-1", "contracts failed"),
        (f"tier3-contracts-{sha}-2", "contracts passed"),
        (f"tier3-frontend-{'0' * 40}-3", "other commit"),
    ):
        evidence = downloads / name / "quality/evidence"
        evidence.mkdir(parents=True)
        part = name.split("-")[1]
        (evidence / f"{part}.json").write_text(verdict)

    result = subprocess.run(
        ["bash", str(SCRIPT), "merge-tier3", str(downloads)],
        env=env,
        text=True,
        capture_output=True,
    )

    assert result.returncode == 0, result.stderr
    restored = root / "logs/quality/evidence"
    assert sorted(path.name for path in restored.iterdir()) == ["backend.json", "contracts.json"]
    assert (restored / "contracts.json").read_text() == "contracts passed"
    assert (restored / "backend.json").read_text() == "backend passed"


def test_tier3_merge_keeps_the_shared_mode_of_existing_log_directories(
    candidate: tuple[Path, dict[str, str]],
) -> None:
    """Run 44744006520: `cp -a` reset logs/quality to the artifact's 0755, and the
    image user lost the group access prepare-quality had given it."""
    _, env = candidate
    root = Path(env["GITHUB_WORKSPACE"])
    sha = env["GITHUB_SHA"]
    shared = root / "logs/quality"
    shared.mkdir(parents=True)
    shared.chmod(0o775)
    part = root / f"runner-temp/tier3/tier3-backend-{sha}-1/quality/evidence"
    part.mkdir(parents=True)
    (part / "backend.json").write_text("backend passed")
    (part.parent).chmod(0o755)

    result = subprocess.run(
        ["bash", str(SCRIPT), "merge-tier3", str(root / "runner-temp/tier3")],
        env=env,
        text=True,
        capture_output=True,
    )

    assert result.returncode == 0, result.stderr
    assert (shared / "evidence/backend.json").read_text() == "backend passed"
    assert shared.stat().st_mode & 0o777 == 0o775


def test_tier3_merge_without_a_part_of_this_commit_fails(
    candidate: tuple[Path, dict[str, str]],
) -> None:
    _, env = candidate
    downloads = Path(env["GITHUB_WORKSPACE"]) / "runner-temp/tier3"
    (downloads / f"tier3-backend-{'0' * 40}-1").mkdir(parents=True)

    result = subprocess.run(
        ["bash", str(SCRIPT), "merge-tier3", str(downloads)],
        env=env,
        text=True,
        capture_output=True,
    )

    assert result.returncode == 1
    assert "No Tier 3 part" in result.stderr


def test_jobs_after_quality_read_its_artifacts_by_the_attempt_that_made_them() -> None:
    """Re-running failed jobs skips the quality job: its artifacts keep its attempt."""
    workflow = _remote_quality_workflow()
    jobs = workflow["jobs"]
    assert jobs["quality"]["outputs"]["attempt"] == "${{ github.run_attempt }}"
    for job in ("tier3", "release_gate", "sonar"):
        for step in jobs[job]["steps"]:
            name = str(step.get("with", {}).get("name", ""))
            pattern = str(step.get("with", {}).get("pattern", ""))
            if name.startswith(("quality-stage-", "postgres-image-")) or "'quality-stage'" in name:
                assert name.endswith("-${{ needs.quality.outputs.attempt }}"), (job, name)
            if pattern.startswith("tier3-"):
                # Parts may come from different attempts: every attempt is
                # downloaded and merge-tier3 keeps each part's newest.
                assert pattern == "tier3-*-${{ github.sha }}-*", (job, pattern)
                assert "merge-multiple" not in step["with"], job
        assert any("merge-tier3" in str(step.get("run", "")) for step in jobs[job]["steps"]) or (
            job == "tier3"
        ), job


def test_sonar_bootstrap_does_not_trip_the_secret_scanner() -> None:
    from detect_secrets import SecretsCollection
    from detect_secrets.settings import default_settings

    secrets = SecretsCollection()
    with default_settings():
        secrets.scan_file(str(ROOT / ".github/workflows/remote-quality.yml"))
    assert not secrets.json(), secrets.json()


def test_sonar_bootstrap_generated_password_satisfies_server_policy() -> None:
    source = (ROOT / ".github/workflows/remote-quality.yml").read_text()
    assignment = next(
        line.strip() for line in source.splitlines() if line.strip().startswith("password=")
    )
    result = subprocess.run(
        ["bash", "-euc", assignment + '\n printf "%s" "$password"'],
        capture_output=True,
        text=True,
        check=True,
    )
    # Sonar's bootstrap API rejects a long hexadecimal password: length alone
    # is insufficient; all four character classes are mandatory.
    value = result.stdout
    assert len(value) >= 12
    assert any(char.islower() for char in value)
    assert any(char.isupper() for char in value)
    assert any(char.isdigit() for char in value)
    assert any(not char.isalnum() for char in value)


def test_cumulative_reader_is_dispatched_with_privileged_identity() -> None:
    import shlex

    source = (ROOT / "core/entrypoints/cli/scripts/lint.sh").read_text()
    dispatch = source.split("python -m core.application.tooling.quality.release_gate", 1)[0]
    dispatch = dispatch.rsplit("fs_compose run", 1)[1]
    arguments = shlex.split(dispatch)
    assert arguments[arguments.index("--user") + 1] == "0:0"


def test_retry_restores_previous_attempt_evidence_only_from_same_run() -> None:
    import yaml

    source_root = Path(os.environ.get("PYTEST_SOURCE_REPO_ROOT", str(ROOT)))
    workflow = yaml.safe_load((source_root / ".github/workflows/remote-quality.yml").read_text())
    quality = workflow["jobs"]["quality"]
    steps = quality["steps"]
    retry = next(step for step in steps if step.get("id") == "previous-attempt")
    assert "GITHUB_RUN_ATTEMPT" in retry["run"]
    restore = next(step for step in steps if step.get("id") == "restore-prior-evidence")
    assert restore["continue-on-error"] is True
    assert restore["with"]["run-id"] == "${{ github.run_id }}"
    assert "github.sha" in restore["with"]["name"]
    assert "previous-attempt" in restore["with"]["name"]
    assert "run_attempt" in restore["if"]
    assert quality["permissions"]["actions"] == "read"


def _remote_quality_workflow() -> dict:
    import yaml

    source_root = Path(os.environ.get("PYTEST_SOURCE_REPO_ROOT", str(ROOT)))
    return yaml.safe_load((source_root / ".github/workflows/remote-quality.yml").read_text())


def test_remote_quality_automates_only_pre_release_pushes() -> None:
    workflow = _remote_quality_workflow()
    events = workflow.get("on", workflow.get(True))
    assert set(events) == {"push", "workflow_dispatch", "schedule"}
    assert events["push"] == {"branches": ["release/**", "*/release-[0-9]*"]}
    assert "github.event_name == 'push' && 'pre-release'" in workflow["env"]["QUALITY_MODE"]
    assert "github.event_name" in workflow["concurrency"]["group"]
    for name in ("tier3", "release_gate", "sonar"):
        assert "github.event_name == 'push'" not in workflow["jobs"][name]["if"]


@pytest.mark.parametrize(
    ("quality", "codeql", "behind", "error"),
    [
        ("success", "success", "0", ""),
        ("cancelled", "success", "0", "Quality"),
        ("missing", "success", "0", "Quality"),
        ("old-mode", "success", "0", "Quality"),
        ("old-sha", "success", "0", "Quality"),
        ("success", "failure", "0", "CodeQL"),
        ("success", "success", "1", "main"),
    ],
)
def test_release_merge_requires_green_checks_on_current_candidate(
    tmp_path: Path, quality: str, codeql: str, behind: str, error: str
) -> None:
    gh = tmp_path / "gh"
    gh.write_text(
        f"#!{sys.executable}\n"
        + """\
import os
import sys

args = sys.argv[1:]
sha = "a" * 40
branch = "release/0.9.29"
if args[:2] == ["pr", "view"]:
    print(branch, sha, sep="\\t")
elif args[:2] == ["run", "list"]:
    assert args[args.index("--branch") + 1] == branch
    assert args[args.index("--commit") + 1] == sha
    assert args[args.index("--event") + 1] == "push"
    quality = args[args.index("--workflow") + 1] == "remote-quality.yml"
    conclusion = os.environ["QUALITY_RESULT" if quality else "CODEQL_RESULT"]
    if conclusion != "missing":
        title = f"Quality pre-release · {branch}" if quality else "CodeQL"
        if conclusion == "old-mode":
            title = f"Quality tier2 · {branch}"
        print("b" * 40 if conclusion == "old-sha" else sha, "completed",
              "success" if conclusion in {"old-mode", "old-sha"} else conclusion, title, sep="\\t")
elif args[0] == "api":
    assert args[1].endswith("/compare/main..." + sha)
    print(os.environ["BEHIND_MAIN"])
elif args[:2] == ["pr", "merge"]:
    assert args[args.index("--match-head-commit") + 1] == sha
    print("merged exact candidate")
else:
    raise AssertionError(args)
"""
    )
    gh.chmod(0o755)
    result = subprocess.run(
        ["bash", str(SCRIPT.with_name("merge-release-pr.sh")), "53"],
        env={
            **os.environ,
            "PATH": f"{tmp_path}:{os.environ['PATH']}",
            "QUALITY_RESULT": quality,
            "CODEQL_RESULT": codeql,
            "BEHIND_MAIN": behind,
        },
        capture_output=True,
        text=True,
    )
    if error:
        assert result.returncode == 1
        assert error in result.stderr
        assert "merged exact candidate" not in result.stdout
    else:
        assert result.returncode == 0, result.stderr
        assert "merged exact candidate" in result.stdout


def test_explicit_cross_run_import_is_optional_and_fails_closed_before_building() -> None:
    workflow = _remote_quality_workflow()
    # PyYAML's YAML 1.1 loader treats the Actions `on` key as True.
    inputs = workflow.get("on", workflow.get(True))["workflow_dispatch"]["inputs"]
    assert inputs["reuse_run_id"]["type"] == "string"
    assert inputs["reuse_run_id"]["required"] is False
    quality = workflow["jobs"]["quality"]
    steps = quality["steps"]
    validate = next(step for step in steps if step.get("id") == "validate-reuse-source")
    download = next(step for step in steps if step.get("id") == "restore-source-evidence")
    assert "inputs.reuse_run_id != ''" in validate["if"]
    assert validate["env"]["REUSE_RUN_ID"] == (
        "${{ inputs.reuse_run_id || steps.smoke-source.outputs.run_id }}"
    )
    assert validate.get("continue-on-error", False) is False
    assert download.get("continue-on-error", False) is False
    assert download["with"]["run-id"] == "${{ steps.validate-reuse-source.outputs.run_id }}"
    assert download["with"]["name"] == "${{ steps.validate-reuse-source.outputs.artifact_name }}"
    assert download["with"]["repository"] == "${{ github.repository }}"
    assert download["with"]["github-token"] == "${{ github.token }}"
    assert download["with"]["path"] == "${{ runner.temp }}/source-quality"
    prepare = next(
        step for step in steps if step.get("uses") == "./.github/actions/prepare-quality"
    )
    tier_two = next(step for step in steps if "lint.sh --fast" in step.get("run", ""))
    assert (
        steps.index(validate) < steps.index(download) < steps.index(prepare) < steps.index(tier_two)
    )
    assert quality["permissions"] == {"contents": "read", "actions": "read"}
    assert "needs.quality.outputs.evidence_imported == 'true'" in workflow["jobs"]["sonar"]["if"]


def _validate_reuse_source(run_id: str, run: dict, artifacts: list[dict]) -> dict:
    steps = _remote_quality_workflow()["jobs"]["quality"]["steps"]
    script = next(step for step in steps if step.get("id") == "validate-reuse-source")["with"][
        "script"
    ]
    command = """
const input = JSON.parse(process.argv[1]);
const outputs = {};
const github = {
  rest: {actions: {
    getWorkflow: async () => ({data: {id: 99}}),
    getWorkflowRun: async ({run_id}) => {
      if (String(run_id) !== input.run_id) throw new Error('Wrong requested run');
      return {data: input.run};
    },
    listWorkflowRunArtifacts: () => {},
  }},
  paginate: async (_method, {run_id}) => {
    if (String(run_id) !== input.run_id) throw new Error('Wrong artifact source');
    return input.artifacts;
  },
};
const core = {
  setOutput: (name, value) => { outputs[name] = String(value); },
  info: () => {},
};
const context = {repo: {owner: 'Flow-Steward', repo: 'flow-steward-app'}};
const AsyncFunction = Object.getPrototypeOf(async function() {}).constructor;
new AsyncFunction('github', 'context', 'core', input.script)(github, context, core)
  .then(() => process.stdout.write(JSON.stringify({ok: true, outputs})))
  .catch(error => process.stdout.write(JSON.stringify({ok: false, error: error.message, outputs})));
"""
    result = subprocess.run(
        [
            "node",
            "-e",
            command,
            json.dumps({"script": script, "run_id": run_id, "run": run, "artifacts": artifacts}),
        ],
        env={
            **os.environ,
            "REUSE_RUN_ID": run_id,
            "GITHUB_REPOSITORY": "Flow-Steward/flow-steward-app",
            "GITHUB_REPOSITORY_ID": "42",
            "GITHUB_RUN_ID": "999",
            "GITHUB_SHA": "b" * 40,
        },
        capture_output=True,
        text=True,
        check=True,
    )
    return json.loads(result.stdout)


def _reusable_source() -> tuple[dict, list[dict]]:
    run = {
        "id": 321,
        "head_sha": "a" * 40,
        "run_attempt": 2,
        "workflow_id": 99,
        "event": "push",
        "status": "completed",
        "conclusion": "failure",
        "repository": {"id": 42},
        "head_repository": {"id": 42},
    }
    artifacts = [{"name": f"quality-{'a' * 40}-2", "expired": False}]
    return run, artifacts


@pytest.mark.parametrize("event", ["push", "workflow_dispatch"])
@pytest.mark.parametrize("conclusion", ["success", "failure"])
def test_cross_sha_import_accepts_official_completed_run_checks(
    event: str, conclusion: str
) -> None:
    run, artifacts = _reusable_source()
    run.update(event=event, conclusion=conclusion)
    result = _validate_reuse_source("321", run, artifacts)
    assert result["ok"] is True, result
    assert result["outputs"] == {
        "run_id": "321",
        "artifact_name": f"quality-{'a' * 40}-2",
        "source_sha": "a" * 40,
    }


@pytest.mark.parametrize(
    "run_id", ["0", "-1", "321junk", "3.21", " 321", "0321", "1e3", "9007199254740992"]
)
def test_cross_run_import_rejects_non_decimal_or_unsafe_run_id(run_id: str) -> None:
    run, artifacts = _reusable_source()
    result = _validate_reuse_source(run_id, run, artifacts)
    assert result["ok"] is False, result
    assert "run ID" in result["error"]
    assert not result["outputs"]


@pytest.mark.parametrize(
    "fault",
    [
        "run_id",
        "workflow",
        "repository",
        "head_repository",
        "missing_head_repository",
        "event",
        "in_progress",
        "cancelled",
        "sha",
        "attempt",
        "missing_artifact",
        "wrong_artifact_sha",
        "wrong_artifact_attempt",
        "expired_artifact",
        "duplicate_artifact",
    ],
)
def test_cross_run_import_rejects_wrong_or_missing_source(fault: str) -> None:
    run, artifacts = _reusable_source()
    if fault == "run_id":
        run["id"] = 322
    elif fault == "workflow":
        run["workflow_id"] = 100
    elif fault in {"repository", "head_repository"}:
        run[fault] = {"id": 43}
    elif fault == "missing_head_repository":
        run["head_repository"] = None
    elif fault == "event":
        run["event"] = "pull_request"
    elif fault == "in_progress":
        run["status"] = "in_progress"
    elif fault == "cancelled":
        run["conclusion"] = "cancelled"
    elif fault == "sha":
        run["head_sha"] = "../bad-sha"
    elif fault == "attempt":
        run["run_attempt"] = 0
    elif fault == "missing_artifact":
        artifacts.clear()
    elif fault == "wrong_artifact_sha":
        artifacts[0]["name"] = f"quality-{'b' * 40}-2"
    elif fault == "wrong_artifact_attempt":
        artifacts[0]["name"] = f"quality-{'a' * 40}-1"
    elif fault == "expired_artifact":
        artifacts[0]["expired"] = True
    elif fault == "duplicate_artifact":
        artifacts.append(artifacts[0].copy())
    result = _validate_reuse_source("321", run, artifacts)
    assert result["ok"] is False, result
    assert not result["outputs"]


def test_import_copies_evidence_unchanged_and_prefers_same_run_attempt() -> None:
    steps = _remote_quality_workflow()["jobs"]["quality"]["steps"]
    restore = next(step for step in steps if step.get("id") == "copy-restored-evidence")
    assert "steps.restore-source-evidence.outcome == 'success'" in restore["if"]
    assert "steps.restore-prior-evidence.outcome == 'success'" in restore["if"]
    script = restore["run"]
    assert script.index('"$RUNNER_TEMP/source-quality"') < script.index(
        '"$RUNNER_TEMP/previous-quality"'
    )
    assert 'cp -R "$previous/quality/evidence/." logs/quality/evidence/' in script
    assert 'cp -R "$previous/coverage/." logs/coverage/' in script
    assert restore["env"]["SOURCE_SHA"] == "${{ steps.validate-reuse-source.outputs.source_sha }}"
    assert restore["env"]["GITHUB_SHA"] == "${{ github.sha }}"
    assert '"$SOURCE_SHA" == "$GITHUB_SHA"' in script


@pytest.mark.parametrize("has_evidence", [False, True])
def test_requested_source_content_is_required_and_copied_without_promoting_commit(
    tmp_path: Path, has_evidence: bool
) -> None:
    steps = _remote_quality_workflow()["jobs"]["quality"]["steps"]
    script = next(step for step in steps if step.get("id") == "copy-restored-evidence")["run"]
    runner_temp = tmp_path / "runner-temp"
    source = runner_temp / "source-quality"
    source.mkdir(parents=True)
    record = '{"commit_sha": "' + "a" * 40 + '", "status": "passed"}\n'
    if has_evidence:
        for name in ("source-quality", "previous-quality"):
            artifact = runner_temp / name
            evidence = artifact / "quality/evidence/check/fingerprint"
            evidence.mkdir(parents=True)
            (evidence / "evidence.json").write_text(record)
            coverage = artifact / "coverage"
            coverage.mkdir()
            (coverage / "coverage.xml").write_text(name)
        reports = source / "quality/hosted"
        reports.mkdir()
        (reports / "old-hosted.log").write_text("prior hosted diagnostics")
    fake_bin = tmp_path / "bin"
    fake_bin.mkdir()
    sudo = fake_bin / "sudo"
    sudo.write_text("#!/usr/bin/env bash\nexit 0\n")
    sudo.chmod(0o755)
    result = subprocess.run(
        ["bash", "-euo", "pipefail", "-c", script],
        cwd=tmp_path,
        env={
            **os.environ,
            "RUNNER_TEMP": str(runner_temp),
            "SOURCE_RESTORED": "true",
            "SOURCE_SHA": "a" * 40,
            "GITHUB_SHA": "b" * 40,
            "PATH": f"{fake_bin}:{os.environ['PATH']}",
        },
        capture_output=True,
        text=True,
        check=False,
    )
    if has_evidence:
        assert result.returncode == 0, result.stderr
        assert (
            tmp_path / "logs/quality/evidence/check/fingerprint/evidence.json"
        ).read_text() == record
        assert (tmp_path / "logs/coverage/coverage.xml").read_text() == "previous-quality"
        assert not (tmp_path / "logs/quality/hosted/old-hosted.log").exists()
    else:
        assert result.returncode != 0
        assert "refusing an implicit full run" in result.stdout
        assert not (tmp_path / "logs").exists()


@pytest.mark.parametrize("same_sha", [False, True])
def test_source_coverage_is_restored_only_for_exact_current_sha(
    tmp_path: Path, same_sha: bool
) -> None:
    steps = _remote_quality_workflow()["jobs"]["quality"]["steps"]
    script = next(step for step in steps if step.get("id") == "copy-restored-evidence")["run"]
    runner_temp = tmp_path / "runner-temp"
    source = runner_temp / "source-quality"
    evidence = source / "quality/evidence/check/fingerprint"
    evidence.mkdir(parents=True)
    record = '{"commit_sha": "' + "a" * 40 + '", "status": "passed"}\n'
    (evidence / "evidence.json").write_text(record)
    coverage = source / "coverage"
    coverage.mkdir()
    (coverage / "coverage.xml").write_text("source coverage")
    fake_bin = tmp_path / "bin"
    fake_bin.mkdir()
    sudo = fake_bin / "sudo"
    sudo.write_text("#!/usr/bin/env bash\nexit 0\n")
    sudo.chmod(0o755)
    result = subprocess.run(
        ["bash", "-euo", "pipefail", "-c", script],
        cwd=tmp_path,
        env={
            **os.environ,
            "RUNNER_TEMP": str(runner_temp),
            "SOURCE_RESTORED": "true",
            "SOURCE_SHA": "a" * 40,
            "GITHUB_SHA": ("a" if same_sha else "b") * 40,
            "PATH": f"{fake_bin}:{os.environ['PATH']}",
        },
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    assert (
        tmp_path / "logs/quality/evidence/check/fingerprint/evidence.json"
    ).read_text() == record
    restored = tmp_path / "logs/coverage/coverage.xml"
    if same_sha:
        assert restored.read_text() == "source coverage"
    else:
        assert not restored.exists()


@pytest.mark.parametrize("build_status", [0, 17])
def test_hosted_postgres_preparation_builds_without_starting_services(
    candidate: tuple[Path, dict[str, str]], build_status: int
) -> None:
    _, env = candidate
    root = Path(env["GITHUB_WORKSPACE"])
    fake_bin = root / "bin"
    fake_bin.mkdir()
    calls = root / "docker-calls.jsonl"
    docker = fake_bin / "docker"
    docker.write_text(
        "#!/usr/bin/env python3\nimport json, pathlib, sys\n"
        f"with pathlib.Path({str(calls)!r}).open('a') as out:\n"
        "    out.write(json.dumps(sys.argv[1:]) + '\\n')\n"
        f"sys.exit({build_status})\n"
    )
    docker.chmod(0o755)
    env["PATH"] = f"{fake_bin}:{env['PATH']}"
    result = _run(env, "prepare-postgres")
    assert result.returncode == build_status, result.stderr
    assert [json.loads(line) for line in calls.read_text().splitlines()] == [
        [
            "compose",
            "-p",
            "fs-quality-123-1-quality",
            "-f",
            "infra/docker/docker-compose.yaml",
            "-f",
            "infra/docker/docker-compose.quality-hosted.yaml",
            "build",
            "pg-fs",
        ]
    ]


def test_audit_pytest_interrupts_a_test_that_exceeds_its_timeout(tmp_path: Path) -> None:
    # Exercise the installed audit toolchain, not an explicit plugin import:
    # forgetting the dependency would silently let this test finish normally.
    probe = tmp_path / "test_timeout_probe.py"
    probe.write_text(
        "import time\nimport pytest\n\n"
        "@pytest.mark.timeout(0.1)\n"
        "def test_hanging_probe():\n"
        "    time.sleep(2)\n"
    )
    env = {**os.environ, "PYTEST_ADDOPTS": "", "PYTEST_TIMEOUT": "0"}
    env.pop("PYTEST_DISABLE_PLUGIN_AUTOLOAD", None)
    result = subprocess.run(
        [sys.executable, "-m", "pytest", "-q", str(probe)],
        cwd=tmp_path,
        env=env,
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    output = result.stdout + result.stderr
    assert result.returncode == 1, output
    assert "Timeout (>0.1s)" in output, output
    assert "PytestUnknownMarkWarning" not in output
