from __future__ import annotations

import os
import shlex
import shutil
import subprocess
from pathlib import Path

import pytest

REPO = Path(__file__).parents[2]
SCRIPT = REPO / "scripts/release/upgrade-installed.sh"


def _executable(path: Path, source: str) -> None:
    path.write_text(source, encoding="utf-8")
    path.chmod(0o700)


@pytest.mark.parametrize(
    ("mount_matches", "managed", "logs_mode", "redirected"),
    [
        (True, False, 0o500, False),
        (False, False, 0o500, False),
        (True, True, 0o500, False),
        (False, False, 0o700, False),
        (True, False, 0o500, True),
    ],
)
def test_repairs_only_the_matching_legacy_checkout_before_upgrade(
    tmp_path: Path, mount_matches: bool, managed: bool, logs_mode: int, redirected: bool
) -> None:
    launch = tmp_path / "install root"
    root = launch
    if managed:
        root = launch / ".flow-steward/release.test/checkout"
        root.mkdir(parents=True)
        (root / ".git").mkdir()
        _executable(root / "install.sh", "#!/bin/sh\nexit 1\n")
        _executable(root / "flow-steward", "#!/bin/sh\nexit 1\n")
        (launch / ".flow-steward/release-checkout").write_text("release.test\n", encoding="utf-8")
        helper = Path("core/entrypoints/cli/scripts/managed_release_path.sh")
        (launch / helper).parent.mkdir(parents=True)
        shutil.copyfile(REPO / helper, launch / helper)
    state = root / ".flow-steward"
    state.mkdir(parents=True, exist_ok=True)
    (state / "installed-release.json").write_text("{}\n", encoding="utf-8")
    (root / "VERSION").write_text("0.9.30\n", encoding="utf-8")
    logs = root / "logs"
    if redirected:
        outside = tmp_path / "outside"
        outside.mkdir(mode=logs_mode)
        logs.symlink_to(outside, target_is_directory=True)
    else:
        logs.mkdir(mode=logs_mode)
    trace = tmp_path / "trace"
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    mount = root if mount_matches else tmp_path / "other-installation"
    _executable(
        bin_dir / "docker",
        "#!/bin/bash\nset -euo pipefail\n"
        'case "$1" in\n'
        '  ps) printf "other\\ncli\\n" ;;\n'
        "  inspect)\n"
        '    printf "%s:%s\\n" "$(id -u)" "$(id -g)"\n'
        '    if [[ "${@: -1}" == cli ]]; then\n'
        f"      printf '%s\\t%s\\n' {shlex.quote(str(mount))} {shlex.quote(str(mount))}\n"
        "    else printf '/unrelated\\t/unrelated\\n'; fi ;;\n"
        '  exec) [[ "$2 $3 $4 $5 $6 $7 $8" == "--user 0 -i cli python -I -S" ]]; cat >/dev/null; '
        f"chmod 700 -- {shlex.quote(str(logs))}; "
        f"printf 'repair\\n' >> {shlex.quote(str(trace))} ;;\n"
        "  *) exit 99 ;;\n"
        "esac\n",
    )
    _executable(
        launch / "flow-steward",
        '#!/bin/sh\n[ "$*" = "release upgrade" ] || exit 98\n'
        f"printf 'upgrade\\n' >> {shlex.quote(str(trace))}\n",
    )
    if os.getuid() == 0:
        pytest.skip("the legacy upgrade must run as the deployment user")

    result = subprocess.run(
        ["bash", str(SCRIPT)],
        cwd=launch,
        env={**os.environ, "PATH": f"{bin_dir}:{os.environ['PATH']}"},
        capture_output=True,
        text=True,
        check=False,
    )

    if redirected:
        assert result.returncode != 0
        assert "redirected" in result.stderr
        assert not trace.exists()
    elif logs_mode == 0o700:
        assert result.returncode == 0, result.stderr
        assert trace.read_text(encoding="utf-8").splitlines() == ["upgrade"]
    elif mount_matches:
        assert result.returncode == 0, result.stderr
        assert trace.read_text(encoding="utf-8").splitlines() == ["repair", "upgrade"]
    else:
        assert result.returncode != 0
        assert "matching Flow Steward CLI" in result.stderr
        assert not trace.exists()
