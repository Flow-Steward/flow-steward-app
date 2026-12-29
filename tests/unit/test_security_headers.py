from __future__ import annotations

import asyncio
from pathlib import Path

import pytest
from starlette.requests import Request
from starlette.responses import Response


def _request(host: str) -> Request:
    return Request(
        {
            "type": "http",
            "method": "GET",
            "scheme": "https",
            "path": "/",
            "query_string": b"",
            "server": (host, 443),
            "headers": [(b"host", host.encode())],
        }
    )


async def _ok(_request) -> Response:
    return Response("ok")


def test_security_headers_middleware_uses_declared_extension_browser_origins(
    monkeypatch,
) -> None:
    from core.infrastructure.runtime import http_app_lifecycle

    monkeypatch.setattr(
        http_app_lifecycle,
        "extension_browser_permission_snapshot",
        lambda: {
            "script-src": ("https://script.fixture.test",),
            "connect-src": ("https://connect.fixture.test",),
            "frame-src": ("https://frame.fixture.test",),
        },
    )

    async def call_next(_request) -> Response:
        return Response("ok")

    response = asyncio.run(
        http_app_lifecycle._security_headers_middleware(_request("flow.example.com"), call_next)
    )

    assert response.headers["x-frame-options"] == "SAMEORIGIN"
    assert response.headers["x-content-type-options"] == "nosniff"
    assert response.headers["referrer-policy"] == "strict-origin-when-cross-origin"
    assert "default-src 'self'" in response.headers["content-security-policy"]
    assert "frame-ancestors 'self'" in response.headers["content-security-policy"]
    assert "script-src 'self'" in response.headers["content-security-policy"]
    assert "style-src 'self'" in response.headers["content-security-policy"]
    assert "connect-src 'self'" in response.headers["content-security-policy"]
    assert (
        "script-src 'self' https://script.fixture.test"
        in response.headers["content-security-policy"]
    )
    assert (
        "connect-src 'self' https://connect.fixture.test"
        in response.headers["content-security-policy"]
    )
    assert (
        "frame-src 'self' https://frame.fixture.test" in response.headers["content-security-policy"]
    )
    assert "*.fixture.test" not in response.headers["content-security-policy"]
    assert "script-src 'self' 'unsafe-inline'" not in response.headers["content-security-policy"]
    assert "style-src 'self' 'unsafe-inline'" not in response.headers["content-security-policy"]
    assert "camera=()" in response.headers["permissions-policy"]
    assert response.headers["cross-origin-opener-policy"] == "same-origin-allow-popups"
    assert response.headers["cross-origin-embedder-policy"] == "unsafe-none"
    assert response.headers["cross-origin-resource-policy"] == "same-origin"
    assert response.headers["strict-transport-security"] == "max-age=63072000; includeSubDomains"


@pytest.mark.parametrize(
    ("permissions", "opener", "embedder"),
    [
        pytest.param({}, "same-origin", "credentialless", id="nothing-declared"),
        pytest.param(
            {"script-src": (), "connect-src": (), "frame-src": ()},
            "same-origin",
            "credentialless",
            id="empty-declarations",
        ),
        pytest.param(
            {"connect-src": ("https://connect.fixture.test",)},
            "same-origin",
            "credentialless",
            id="connect-only",
        ),
        pytest.param(
            {"script-src": ("https://script.fixture.test",)},
            "same-origin-allow-popups",
            "credentialless",
            id="sign-in-script",
        ),
        pytest.param(
            {"frame-src": ("https://frame.fixture.test",)},
            "same-origin-allow-popups",
            "unsafe-none",
            id="provider-frame",
        ),
    ],
)
def test_cross_origin_policies_loosen_only_for_declared_picker_origins(
    monkeypatch, permissions, opener: str, embedder: str
) -> None:
    """A picker's sign-in popup must answer the page; its chooser is a provider frame."""
    from core.infrastructure.runtime import http_app_lifecycle

    monkeypatch.setattr(
        http_app_lifecycle, "extension_browser_permission_snapshot", lambda: permissions
    )

    response = asyncio.run(
        http_app_lifecycle._security_headers_middleware(_request("flow.example.com"), _ok)
    )

    assert response.headers["cross-origin-opener-policy"] == opener
    assert response.headers["cross-origin-embedder-policy"] == embedder
    assert response.headers["cross-origin-resource-policy"] == "same-origin"
    assert response.headers["x-frame-options"] == "SAMEORIGIN"
    assert "frame-ancestors 'self'" in response.headers["content-security-policy"]


@pytest.mark.parametrize(
    "host",
    [
        "localhost",
        "localhost:8443",
        "LOCALHOST",
        "app.localhost",
        "127.0.0.1:8443",
        "[::1]:8443",
        "10.0.0.5",
    ],
)
def test_no_hsts_for_localhost_or_ip_hosts(host: str) -> None:
    """A two-year HSTS on localhost would force HTTPS on every other local app."""
    from core.infrastructure.runtime import http_app_lifecycle

    response = asyncio.run(http_app_lifecycle._security_headers_middleware(_request(host), _ok))

    assert "strict-transport-security" not in response.headers
    assert response.headers["x-frame-options"] == "SAMEORIGIN"


@pytest.mark.parametrize(
    "host", ["flow.example.com", "flow.example.com:8443", "localhost.example.com"]
)
def test_hsts_for_domain_names(host: str) -> None:
    from core.infrastructure.runtime import http_app_lifecycle

    response = asyncio.run(http_app_lifecycle._security_headers_middleware(_request(host), _ok))

    assert response.headers["strict-transport-security"] == "max-age=63072000; includeSubDomains"


def test_extension_csp_core_is_provider_neutral_and_never_scans_bundles() -> None:
    root = Path(__file__).parents[2] / "core"
    sources = [
        root / "infrastructure" / "runtime" / "http_app_lifecycle.py",
        root / "infrastructure" / "extension_runtime" / "browser_permissions.py",
    ]
    contents = "\n".join(source.read_text(encoding="utf-8") for source in sources).lower()

    assert "google" not in contents
    assert "scan_extensions" not in contents


_PICKER_PERMISSIONS = {
    "script-src": ("https://script.fixture.test",),
    "frame-src": ("https://frame.fixture.test",),
}
_UNCHANGED_CSP = (
    "default-src 'self'; "
    "base-uri 'self'; "
    "object-src 'none'; "
    "frame-ancestors 'self'; "
    "script-src 'self'; "
    "style-src 'self'; "
    "style-src-attr 'unsafe-inline'; "
    "img-src 'self' data: blob:; "
    "font-src 'self' data:; "
    "connect-src 'self'; "
    "frame-src 'self'; "
    "form-action 'self'"
)


def _style_src(csp: str) -> str:
    return next(part.strip() for part in csp.split(";") if part.strip().startswith("style-src "))


def _shell_client(monkeypatch, tmp_path: Path, permissions):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from core.entrypoints.web.frontend_shell import create_frontend_shell_router
    from core.infrastructure.runtime import http_app_lifecycle
    from core.infrastructure.runtime.frontend_shell_runtime import (
        build_frontend_shell_artifacts,
        frontend_shell_available,
        load_frontend_manifest,
        manifest_asset_paths,
        resolve_frontend_asset,
    )

    monkeypatch.setattr(
        http_app_lifecycle, "extension_browser_permission_snapshot", lambda: permissions
    )
    (tmp_path / "assets").mkdir()
    (tmp_path / "assets" / "main.js").write_text("void 0", encoding="utf-8")
    (tmp_path / ".vite").mkdir()
    (tmp_path / ".vite" / "manifest.json").write_text(
        '{"src/main.tsx": {"file": "assets/main.js"}}', encoding="utf-8"
    )
    (tmp_path / ("index." + "html")).write_text(
        "<!doctype html><html><head><title>t</title></head><body></body></html>",
        encoding="utf-8",
    )
    app = FastAPI()
    app.include_router(
        create_frontend_shell_router(
            build_artifacts=lambda: build_frontend_shell_artifacts(tmp_path),
            frontend_shell_available=frontend_shell_available,
            load_frontend_manifest=load_frontend_manifest,
            manifest_asset_paths=manifest_asset_paths,
            resolve_frontend_asset=resolve_frontend_asset,
        )
    )

    @app.get("/api/fixture")
    async def _fixture():
        return {"ok": True}

    app.middleware("http")(http_app_lifecycle._security_headers_middleware)
    return TestClient(app)


def _shell_nonce(body: str) -> str:
    import re

    match = re.search(r'<head><style nonce="([A-Za-z0-9_-]+)"></style><title>', body)
    assert match, body
    return match.group(1)


def test_shell_style_nonce_matches_header_and_differs_per_response(
    monkeypatch, tmp_path: Path
) -> None:
    """A declared picker copies the page's style nonce onto its injected stylesheet."""
    client = _shell_client(monkeypatch, tmp_path, _PICKER_PERMISSIONS)

    nonces = []
    for path in ("/", "/app/projects", "/app/projects"):
        response = client.get(path)
        assert response.status_code == 200
        assert response.headers["cache-control"] == "no-store"
        nonce = _shell_nonce(response.text)
        csp = response.headers["content-security-policy"]
        assert _style_src(csp) == f"style-src 'self' 'nonce-{nonce}'"
        assert "'unsafe-inline'" not in _style_src(csp)
        assert "style-src-attr 'unsafe-inline'" in csp
        assert len(nonce) >= 22
        nonces.append(nonce)

    assert len(set(nonces)) == len(nonces)


def test_style_nonce_joins_only_responses_that_embed_it(monkeypatch, tmp_path: Path) -> None:
    client = _shell_client(monkeypatch, tmp_path, _PICKER_PERMISSIONS)

    api = client.get("/api/fixture")
    asset = client.get("/app/assets/main.js")

    for response in (api, asset):
        assert response.status_code == 200
        assert _style_src(response.headers["content-security-policy"]) == "style-src 'self'"


@pytest.mark.parametrize(
    "permissions",
    [
        pytest.param({}, id="nothing-declared"),
        pytest.param({"connect-src": ("https://connect.fixture.test",)}, id="connect-only"),
    ],
)
def test_shell_without_declared_picker_keeps_exact_policy_and_html(
    monkeypatch, tmp_path: Path, permissions
) -> None:
    client = _shell_client(monkeypatch, tmp_path, permissions)

    response = client.get("/")

    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-store"
    assert "nonce" not in response.text
    csp = response.headers["content-security-policy"]
    assert "nonce" not in csp
    if not permissions:
        assert csp == _UNCHANGED_CSP
    else:
        assert _style_src(csp) == "style-src 'self'"


def test_embed_style_nonce_targets_head_not_header() -> None:
    from core.infrastructure.security.style_nonce import embed_style_nonce

    assert (
        embed_style_nonce(b'<!doctype html><header></header><head lang="en"><title>', "n1")
        == b'<!doctype html><header></header><head lang="en"><style nonce="n1"></style><title>'
    )
    assert (
        embed_style_nonce(b"<!DOCTYPE html><div id='root'></div>", "n2")
        == b"<!DOCTYPE html><style nonce=\"n2\"></style><div id='root'></div>"
    )
