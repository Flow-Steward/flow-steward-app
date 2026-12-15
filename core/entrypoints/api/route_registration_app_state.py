# ruff: noqa: F405, RUF100
# mypy: ignore-errors
"""Runtime-container accessors used while registering the HTTP routes.

Split out of ``core.entrypoints.api.route_registration`` unchanged. These
helpers read the app's runtime container (registries, edition, platform
contracts, sign-in and auth switches, page and navigation registries) and are
re-exported from ``route_registration``, whose route bindings call them.
"""

from core.application.jobs.workflow_launch_admission import account_launch_limits
from core.entrypoints.api.runtime_wiring import *  # noqa: F403,F401  # NOSONAR
from core.infrastructure.config.runtime_env import runtime_env as _runtime_env


def _app_container(current_app: FastAPI):
    return getattr(current_app.state, "runtime_container", None)


def _app_registries(current_app: FastAPI) -> dict:
    registries = getattr(_app_container(current_app), "registries", None)
    return registries if isinstance(registries, dict) else {}


def _app_edition(current_app: FastAPI) -> str:
    metadata = getattr(_app_container(current_app), "metadata", None)
    if not isinstance(metadata, dict):
        return "community"
    return str(metadata.get("edition") or "community").strip() or "community"


def _app_feature_endpoints(current_app: FastAPI) -> dict[str, str]:
    """Every registered feature endpoint (ADR 0082); bootstrap filters by entitlement."""
    registry = getattr(_app_container(current_app), "feature_endpoints", None)
    snapshot = getattr(registry, "snapshot", None)
    return dict(snapshot()) if callable(snapshot) else {}


def _app_platform_contract(current_app: FastAPI, contract_key: str):
    contracts = _app_registries(current_app).get("platform_contracts")
    if not isinstance(contracts, dict):
        return None
    return contracts.get(str(contract_key or ""))


def _app_local_auth_enabled(current_app: FastAPI) -> bool:
    override = getattr(current_app.state, "local_auth_enabled_override", None)
    if callable(override):
        return bool(override())
    metadata = getattr(_app_container(current_app), "metadata", None)
    default_enabled = (
        bool(metadata.get("local_auth_default_enabled", True))
        if isinstance(metadata, dict)
        else True
    )
    return _env_flag("FS_LOCAL_AUTH_ENABLED", default_enabled)


def _app_external_auth_enabled(current_app: FastAPI) -> bool:
    override = getattr(current_app.state, "external_auth_enabled_override", None)
    if callable(override):
        return bool(override())
    resolvers = _app_registries(current_app).get("external_auth_enabled")
    if callable(resolvers):
        resolvers = (resolvers,)
    for resolver in resolvers or ():
        if not callable(resolver):
            continue
        try:
            if resolver():
                return True
        except Exception:
            logger.debug("External auth enabled resolver failed", exc_info=True)
    return False


def _resolve_request_principal(current_app: FastAPI, request, bl):
    resolvers = _app_registries(current_app).get("request_principal_resolvers")
    if not isinstance(resolvers, (list, tuple)):
        return None
    container = _app_container(current_app)
    for resolver in resolvers:
        if not callable(resolver):
            continue
        try:
            payload = resolver(request=request, bl=bl, container=container)
        except TypeError:
            payload = resolver(request, bl)
        except Exception:
            logger.debug("External principal resolver failed", exc_info=True)
            continue
        if isinstance(payload, dict):
            return payload
    return None


def _app_registered_settings_pages(current_app: FastAPI, *, auth_user=None, locale=None):
    registries = _app_registries(current_app)
    return _ui_page_registry.resolve_registered_settings_pages(
        registries,
        edition=_app_edition(current_app),
        auth_user=auth_user,
        locale=locale,
        include_core=True,
        authorization_service=_app_platform_contract(current_app, "authorization_service"),
        entitlement_service=_app_platform_contract(current_app, "entitlement_service"),
    )


def _app_registered_pages(current_app: FastAPI, *, auth_user=None, locale=None):
    registries = _app_registries(current_app)
    return _ui_page_registry.resolve_registered_pages(
        registries,
        edition=_app_edition(current_app),
        auth_user=auth_user,
        locale=locale,
        authorization_service=_app_platform_contract(current_app, "authorization_service"),
        entitlement_service=_app_platform_contract(current_app, "entitlement_service"),
    )


def _app_shell_navigation(current_app: FastAPI, *, auth_user=None, locale=None):
    registries = _app_registries(current_app)
    return _ui_page_registry.resolve_registered_navigation_sections(
        registries,
        edition=_app_edition(current_app),
        auth_user=auth_user,
        locale=locale,
        authorization_service=_app_platform_contract(current_app, "authorization_service"),
        entitlement_service=_app_platform_contract(current_app, "entitlement_service"),
    )


def _app_external_sign_in(current_app: FastAPI) -> dict:
    payload = _app_registries(current_app).get("external_sign_in")
    if isinstance(payload, Mapping) and payload:
        return dict(payload)
    from core.application.auth.external_sign_in_service import (
        OPTIONS_PATH,
        external_sign_in_offered,
    )

    port = getattr(_app_container(current_app), "external_sign_in", None)
    if external_sign_in_offered(port):
        # The sign-in page reads its buttons from this path (bootstrap key kept).
        return {"providers_path": OPTIONS_PATH}
    return {}


def _app_account_launch_limits(current_app: FastAPI):
    return account_launch_limits(
        _app_platform_contract(current_app, "entitlement_service"),
        required_source=_runtime_env.get("FS_REQUIRED_ENTITLEMENT_SOURCE", ""),
    )


__all__ = [name for name in globals() if not (name.startswith("__") and name.endswith("__"))]
