"""Run the documented public installer on a disposable GitHub Linux runner."""

import errno
import fcntl
import json
import os
import re
import select
import signal
import struct
import subprocess
import sys
import termios
import time
from pathlib import Path

REPOSITORY = "https://github.com/Flow-Steward/flow-steward-app.git"
CONTROL_SEQUENCES = re.compile(r"\x1b(?:\[[0-?]*[ -/]*[@-~]|\][^\x07]*\x07)")
CHOICE_PROMPTS = {
    "Environment",
    "How to run Flow Steward",
    "Website access",
    "File storage",
    "HTTPS certificate",
}
PROMPTS = {
    "Environment": "",
    "How to run Flow Steward": "",
    "Website access": "",
    "File storage": "",
    "HTTPS certificate": "",
    "Website domain or IP": "",
    "Development tools": "",
    "Public port": "",
    "Plain-HTTP redirect port": "",
    "Apply this change?": "y",
}


def run(args, root, *, check=True):
    outcome = subprocess.run(
        args, cwd=root, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=2400
    )
    if check and outcome.returncode:
        diagnostic = outcome.stderr[-1800:]
        if "--json" in args:
            try:
                error = json.loads(outcome.stdout).get("error") or {}
            except (ValueError, AttributeError):
                error = {}
            diagnostic += " " + str((error.get("code"), error.get("message")))
        safe = re.sub(r"https?://[^\s]+\?[^\s]+", "[redacted URL]", diagnostic)
        raise RuntimeError(f"{args[:3]} returned {outcome.returncode}: {safe}")
    return outcome.stdout


def install(root, environment, *, source=False, website=False, profile=""):
    answers = {**PROMPTS, "Environment": "2" if environment == "development" else "1"}
    if profile == "scalable":
        answers["How to run Flow Steward"] = "2"
    command = ["./install.sh", "--from-source"] if source else ["./install.sh"]
    if website:
        command = [
            "/bin/bash",
            "-c",
            "bash <(curl -fsSL https://raw.githubusercontent.com/Flow-Steward/flow-steward-deploy/main/vps/install.sh)",
        ]

    pid, terminal = os.forkpty()
    if pid == 0:
        fcntl.ioctl(0, termios.TIOCSWINSZ, struct.pack("HHHH", 30, 110, 0, 0))
        os.chdir(root)
        os.execve(command[0], command, dict(os.environ, TERM="xterm-256color", NO_COLOR="1"))
    fcntl.ioctl(terminal, termios.TIOCSWINSZ, struct.pack("HHHH", 30, 110, 0, 0))
    buffer = b""
    answered = set()
    cursor = 0
    deadline = time.monotonic() + 2400
    try:
        while time.monotonic() < deadline:
            ready, _, _ = select.select([terminal], [], [], 0.5)
            if ready:
                try:
                    chunk = os.read(terminal, 65536)
                except OSError as exc:
                    if exc.errno != errno.EIO:
                        raise
                    chunk = b""
                buffer += chunk
                visible = CONTROL_SEQUENCES.sub("", buffer[cursor:].decode(errors="replace"))
                tail = visible.rsplit("\n", 1)[-1].strip()
                for label, answer in answers.items():
                    if label in answered:
                        continue
                    widget = label in CHOICE_PROMPTS and re.search(
                        rf"{re.escape(label)}:\s*(?:\r?\n|[\u276f\u25b6>])", visible
                    )
                    plain = tail.startswith(label) and tail.endswith(":")
                    if not (widget or plain):
                        continue
                    if widget or (label in CHOICE_PROMPTS and tail == f"{label}:"):
                        keys = b"\x1b[B\r" if answer == "2" else b"\r"
                    else:
                        keys = (answer + "\r").encode()
                    os.write(terminal, keys)
                    cursor = len(buffer)
                    answered.add(label)
                    print(f"Wizard answered {label}", flush=True)
                    break
            waited, status = os.waitpid(pid, os.WNOHANG)
            if waited:
                code = os.waitstatus_to_exitcode(status)
                text = buffer.decode(errors="replace")
                if code:
                    sanitized = re.sub(r"https?://[^\s]+\?[^\s]+", "[redacted URL]", text[-2800:])
                    raise RuntimeError(f"bare installer returned {code}: {sanitized}")
                print(
                    f"{command} completed successfully ({len(answered)} prompts)",
                    flush=True,
                )
                return
        os.killpg(pid, signal.SIGTERM)
        text = CONTROL_SEQUENCES.sub("", buffer[-1300:].decode(errors="replace"))
        sanitized = re.sub(r"https?://[^\s]+\?[^\s]+", "[redacted URL]", text)
        raise TimeoutError(f"Wizard timed out, answered prompts: {sorted(answered)}\n{sanitized}")
    finally:
        os.close(terminal)


def active(root):
    return json.loads(run(["./flow-steward", "config", "show", "--json"], root))["result"]["active"]


def installed_path(root):
    release_file = root / ".flow-steward/release-checkout"
    if not release_file.is_file():
        return root
    return root / ".flow-steward" / release_file.read_text().strip() / "checkout"


def health(root, *, host):
    config = active(root)
    certificate = installed_path(root) / ".ssl/cert.pem"
    run(
        [
            "curl",
            "-fsS",
            "--retry",
            "5",
            "--retry-delay",
            "2",
            "--retry-all-errors",
            "--max-time",
            "10",
            "--cacert",
            str(certificate),
            f"https://{host}:{config['public_port']}/health/ready",
        ],
        root,
    )
    print(f"Verified strict HTTPS readiness on {host}", flush=True)


def project_name(root):
    pin = root / ".flow-steward/bootstrap-release"
    project = (
        pin.read_text().split()[2]
        if pin.is_file()
        else os.environ.get("FS_COMPOSE_PROJECT_NAME", "flow-steward")
    )
    if not project:
        return ""
    if not re.fullmatch(r"[a-z0-9][a-z0-9_-]+", project):
        raise RuntimeError("invalid disposable project name")
    return project


def identifiers(root, resource, *extra):
    return run(
        [
            "docker",
            resource,
            "ls",
            "-q",
            "--filter",
            f"label=com.docker.compose.project={project_name(root)}",
            *extra,
        ],
        root,
    ).split()


def durable_container_ids(root):
    return {
        name: identifiers(
            root, "container", "-a", "--filter", f"label=com.docker.compose.service={name}"
        )
        for name in ("pg-fs", "rabbitmq-fs")
    }


def cleanup(root):
    if not project_name(root):
        return
    for resource, options in (("container", ["-a"]), ("network", []), ("volume", [])):
        ids = identifiers(root, resource, *options)
        if ids:
            run(
                ["docker", resource, "rm", *(["-f"] if resource == "container" else []), *ids], root
            )
        assert not identifiers(root, resource, *options)


def main():
    environment = sys.argv[1]
    root = Path(sys.argv[2])
    mode = sys.argv[3] if len(sys.argv) > 3 else None
    website = mode == "website"
    selected_profile = sys.argv[4] if len(sys.argv) > 4 else ""
    source = mode and not website
    if not website:
        run(["git", "clone", mode if source else REPOSITORY, str(root)], root.parent)
    if source:
        assert (
            run(["git", "rev-parse", "HEAD"], root).strip()
            == "e7ffe7f8d1eac744856b24e42d101a88ed2dd153"
        )
    try:
        install(
            root.parent if website else root,
            environment,
            source=source,
            website=website,
            profile=selected_profile,
        )
        config = active(root)
        assert config["environment"] == environment, config["environment"]
        profile = selected_profile or ("scalable" if environment == "development" else "compact")
        assert config["deployment_profile"] == profile, config["deployment_profile"]
        print("Installed build", run(["./flow-steward", "--version"], root).strip(), flush=True)
        health(root, host=config["public_host"])
        before = durable_container_ids(root)
        assert all(len(ids) == 1 for ids in before.values()), before
        install(root, environment, source=source)
        health(root, host=config["public_host"])
        assert durable_container_ids(root) == before
        if profile == "scalable":
            other_environment = "production" if environment == "development" else "development"
            if os.environ.get("ACCEPTANCE_CASE") != "website-inplace-cert":
                for target in (other_environment, environment):
                    run(
                        ["./flow-steward", "environment", "switch", target, "--confirm", "--json"],
                        root,
                    )
                    assert active(root)["environment"] == target
                    assert durable_container_ids(root) == before
                    health(root, host=config["public_host"])
                    print(
                        f"Environment switch to {target} retained PostgreSQL and RabbitMQ",
                        flush=True,
                    )
            checkout = installed_path(root)
            material = checkout / ".ssl/acceptance"
            material.mkdir()
            cert = material / "cert.pem"
            key = material / "key.pem"
            run(
                [
                    "openssl",
                    "req",
                    "-new",
                    "-newkey",
                    "rsa:2048",
                    "-nodes",
                    "-x509",
                    "-days",
                    "2",
                    "-subj",
                    "/CN=127.0.0.1",
                    "-addext",
                    "subjectAltName=IP:127.0.0.1",
                    "-out",
                    str(cert),
                    "-keyout",
                    str(key),
                ],
                checkout,
            )
            key.chmod(0o600)
            run(
                [
                    "./flow-steward",
                    "config",
                    "set",
                    "--public-host",
                    "127.0.0.1",
                    "--tls-mode",
                    "provided",
                    "--certificate-path",
                    ".ssl/acceptance/cert.pem",
                    "--private-key-path",
                    ".ssl/acceptance/key.pem",
                    "--json",
                ],
                root,
            )
            run(["./flow-steward", "config", "validate", "--json"], root)
            run(["./flow-steward", "config", "apply", "--confirm", "--json"], root)
            assert active(root)["tls_mode"] == "provided"
            assert durable_container_ids(root) == before
            health(root, host="127.0.0.1")
            served = run(
                [
                    "openssl",
                    "s_client",
                    "-connect",
                    f"127.0.0.1:{config['public_port']}",
                    "-verify_ip",
                    "127.0.0.1",
                    "-verify_return_error",
                    "-CAfile",
                    str(cert),
                ],
                root,
            )
            assert cert.read_text().strip() in served
            print(
                "Provided certificate served without replacing the persistent services", flush=True
            )
            if source:
                prove_acme_wiring(root, cert, before)
    except Exception:
        if root.is_dir():
            explain_runtime(root)
        raise
    finally:
        if root.is_dir():
            cleanup(root)


def explain_runtime(root):
    for name in ("fs-worker", "fs-app", "control-plane"):
        try:
            ids = identifiers(
                root, "container", "-a", "--filter", f"label=com.docker.compose.service={name}"
            )
            for container in ids:
                state = run(
                    [
                        "docker",
                        "inspect",
                        "--format",
                        "{{.State.Status}} {{.State.ExitCode}} {{.RestartCount}}",
                        container,
                    ],
                    root,
                )
                print(f"Diagnostic {name}: {state.strip()}", flush=True)
                result = subprocess.run(
                    ["docker", "logs", "--tail", "50", container],
                    cwd=root,
                    capture_output=True,
                    text=True,
                    timeout=15,
                )
                evidence = (result.stdout + result.stderr).splitlines()
                for line in evidence:
                    if not re.search(r"error|warn|fail|exception|denied|traceback", line, re.I):
                        continue
                    if re.search(
                        r"password|token|secret|authorization|credential|api.?key|dsn", line, re.I
                    ):
                        continue
                    print(f"{name}: {line[-620:]}", flush=True)
        except (OSError, RuntimeError, subprocess.SubprocessError) as exc:
            print(f"Could not capture {name} diagnostics: {type(exc).__name__}", flush=True)


def prove_acme_wiring(root, cert, before):
    run(
        [
            "./flow-steward",
            "config",
            "set",
            "--tls-mode",
            "acme",
            "--acme-contact",
            "acceptance@example.test",
            "--acme-directory-url",
            "https://127.0.0.1:1/directory",
            "--json",
        ],
        root,
    )
    run(["./flow-steward", "config", "validate", "--json"], root)
    run(["./flow-steward", "config", "apply", "--confirm", "--json"], root)
    assert active(root)["tls_mode"] == "acme"
    traefik = identifiers(root, "container", "--filter", "label=com.docker.compose.service=traefik")
    assert len(traefik) == 1
    details = json.loads(run(["docker", "inspect", traefik[0]], root))[0]
    assert "--entrypoints.websecure.http.tls.certresolver=flow-steward-acme" in details["Args"]
    challenge = "--certificatesresolvers.flow-steward-acme.acme.httpchallenge.entrypoint=web"
    assert challenge in details["Args"]
    assert any(
        m["Destination"] == "/letsencrypt" and m["Type"] == "volume" for m in details["Mounts"]
    )
    assert (installed_path(root) / ".ssl/cert.pem").read_bytes() == cert.read_bytes()
    assert durable_container_ids(root) == before
    print("ACME resolver and durable storage installed; local certificate preserved", flush=True)


if __name__ == "__main__":
    main()
