#!/usr/bin/env bash
# Entry point for installations whose published CLI still uses logs/runtime for backups.
set -euo pipefail

fail() {
  printf 'Flow Steward upgrade: %s\n' "$1" >&2
  exit 4
}

[[ $# == 0 ]] || fail "Run this script without arguments from the installation directory."
uid=$(id -u)
gid=$(id -g)
[[ "$uid" != 0 ]] || fail "Run this from the same account that installed Flow Steward."
launch_root=$(pwd -P)
checkout=$launch_root
[[ -O "$launch_root" && -x "$launch_root/flow-steward" ]] ||
  fail "Open the Flow Steward installation directory first."

# The web installer may keep the active release below the launcher directory.
if [[ -e "$launch_root/.flow-steward/release-checkout" || -L "$launch_root/.flow-steward/release-checkout" ]]; then
  managed_path="$launch_root/core/entrypoints/cli/scripts/managed_release_path.sh"
  [[ -f "$managed_path" && -O "$managed_path" && ! -L "$managed_path" ]] ||
    fail "The managed installation launcher is unavailable."
  source "$managed_path"
  checkout=$(flow_steward_managed_checkout "$launch_root") || fail "The active release checkout is unavailable."
fi
state="$checkout/.flow-steward"
[[ -d "$state" && -O "$state" && ! -L "$state" &&
  -f "$state/installed-release.json" && -O "$state/installed-release.json" && ! -L "$state/installed-release.json" ]] ||
  fail "This directory has no installed official Flow Steward release."

case "$(cat "$checkout/VERSION")" in
  0.9.30|0.9.31) ;;
  *) exec "$launch_root/flow-steward" release upgrade ;;
esac

logs="$checkout/logs"
runtime="$logs/runtime"
for path in "$logs" "$runtime"; do
  [[ ! -L "$path" && ( ! -e "$path" || -d "$path" ) ]] ||
    fail "The legacy backup log path is redirected or is not a directory. No permissions were changed."
done

repair_logs=0
repair_runtime=0
if [[ -d "$logs" && ( ! -w "$logs" || ! -x "$logs" ) ]]; then repair_logs=1; fi
if [[ -d "$runtime" && ( ! -O "$runtime" || ! -w "$runtime" || ! -x "$runtime" ) ]]; then repair_runtime=1; fi
if [[ "$repair_logs$repair_runtime" == 00 ]]; then
  exec "$launch_root/flow-steward" release upgrade
fi
[[ "$checkout" != *$'\t'* && "$checkout" != *$'\n'* ]] ||
  fail "The installation path cannot be matched safely to a Docker bind mount."

containers=$(docker ps -q --filter label=com.docker.compose.service=fs-cli \
  --filter label=com.flow-steward.cli-runtime=true --filter label=com.docker.compose.oneoff=False) ||
  fail "Flow Steward could not reach Docker from this account."
matching=()
for container in $containers; do
  details=$(docker inspect --format '{{println .Config.User}}{{range .Mounts}}{{if and (eq .Type "bind") .RW}}{{printf "%s\t%s\n" .Source .Destination}}{{end}}{{end}}' "$container") || continue
  [[ "${details%%$'\n'*}" == "$uid:$gid" ]] || continue
  if grep -Fqx -- "$checkout"$'\t'"$checkout" <<< "$details"; then
    matching+=("$container")
  fi
done
[[ ${#matching[@]} == 1 ]] || fail "Could not identify one matching Flow Steward CLI container."

# Use the existing Docker access. Open only the two exact directory entries to
# avoid symlink traversal, recursive ownership changes, or touching log files.
docker exec --user 0 -i "${matching[0]}" python -I -S - "$checkout" "$uid" "$repair_logs" "$repair_runtime" <<'PY' ||
import os
import stat
import sys

checkout, owner, repair_logs, repair_runtime = sys.argv[1:]
uid = int(owner)
flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
try:
    root = os.open(checkout, flags)
    root_info = os.fstat(root)
    if uid == 0 or root_info.st_uid != uid:
        raise ValueError("installation owner mismatch")
    logs = os.open("logs", flags, dir_fd=root)
    changes = [logs] if repair_logs == "1" else []
    # A non-searchable logs directory can hide runtime from the host check.
    try:
        runtime = os.open("runtime", flags, dir_fd=logs)
    except FileNotFoundError:
        if repair_runtime == "1":
            raise
    else:
        info = os.fstat(runtime)
        if repair_runtime == "1" or info.st_uid != uid or info.st_mode & 0o300 != 0o300:
            changes.append(runtime)
    entries = [(fd, os.fstat(fd)) for fd in changes]
    if any(info.st_uid not in (0, uid) or info.st_dev != root_info.st_dev for _, info in entries):
        raise ValueError("backup log directory is owned by someone else or on another filesystem")
    for fd, info in entries:
        if info.st_uid != uid:
            os.fchown(fd, uid, -1)
        os.fchmod(fd, stat.S_IMODE(info.st_mode) | 0o700)
except (OSError, ValueError) as error:
    sys.exit(f"Could not prepare the legacy backup log directory: {error}")
PY
  fail "Docker could not prepare the legacy backup log directory."

[[ -w "$logs" && -x "$logs" &&
  ( ! -d "$runtime" || ( -O "$runtime" && -w "$runtime" && -x "$runtime" ) ) ]] ||
  fail "The legacy backup log directory is still unavailable."
printf 'Flow Steward prepared the backup log directory.\n' >&2
exec "$launch_root/flow-steward" release upgrade
