"""The routes a role of a place may lift above the person's own role (ADR 0076 §8c).

Nothing is trusted by prefix. Each entry names one method, one path and the
permission the route table gives it (``permission``), the place-level permission
that lifts it (``lifted_by``) and how its place is checked (``kind``):

* ``project``: the path names its project; the middleware checks ``lifted_by`` in
  that project, or in the workflow the path or the body names. A secret binding is
  re-checked by its service (a project's own secret, a workflow within the places).
* ``service``: the service checks the project the write acts on
  (``require_project_permission``) with ``lifted_by``.
* ``workflow``: the path names a workflow; it goes on only while every project the
  workflow is linked to holds ``lifted_by`` (``auth/workflow_places.py``), checked
  under the workflow's places lock held until the request ends.
* ``create``: creating a workflow; the body must name a project holding
  ``lifted_by``, and the workflow is created and linked to it in one transaction.
* ``catalogue``: a read of the step catalogue the workflow editor needs (agent and
  skill pairs, connectors, file formats, extension forms), never a secret value; it
  needs ``lifted_by`` held in some place.

A test classifies every route of the application against :data:`PLACE_ROUTES`.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

_SEG = r"[^/]+"
#: A workflow id segment; the reserved collection paths of /api/workflows are not ids.
_WF = r"(?P<workflow>(?!(?:meta|catalog|import|test-runs)(?:/|$))[^/]+)"
_GET, _POST, _PUT, _PATCH, _DELETE = "GET", "POST", "PUT", "PATCH", "DELETE"


@dataclass(frozen=True)
class PlaceRoute:
    method: str
    pattern: re.Pattern[str]
    permission: str
    lifted_by: str
    kind: str

    def workflow_id(self, path: str) -> str | None:
        match = self.pattern.match(path)
        if match is None or "workflow" not in match.groupdict():
            return None
        return match.group("workflow")


def _route(method: str, pattern: str, permission: str, lifted_by: str, kind: str) -> PlaceRoute:
    return PlaceRoute(method, re.compile(rf"^{pattern}$"), permission, lifted_by, kind)


#: Reads of a workflow the editor makes (route permission ``registry.read``).
_WORKFLOW_READS = (
    "",
    "/canvas-graph",
    "/canvas-layout",
    "/annotations",
    rf"/annotations/{_SEG}/image",
    "/available-variables",
    "/contract",
    "/contract-validation",
    "/dag",
    "/diff",
    "/history",
    rf"/history/{_SEG}",
    "/kept-test-outputs",
    "/stats",
    "/step-contract-preview",
    rf"/steps/{_SEG}/available-outputs",
    rf"/steps/{_SEG}/available-variables",
    rf"/steps/{_SEG}/input-defaults",
    rf"/steps/{_SEG}/io-validation",
    rf"/steps/{_SEG}/outputs",
    "/suggestions",
    "/transform-actions",
    "/validate",
)
#: Changes to a workflow (route permission ``workflows.manage``): its metadata, its
#: definition (steps, groups, for-each), the editor session, a revision restored, the
#: canvas and its notes, turning it on or off, and moving it to the trash. Not here:
#: secret defaults of inputs, sample files, cloning, converting a group into a child
#: workflow, test runs and simulations, triggers, webhooks and reactions.
_WORKFLOW_WRITES = (
    (_PUT, ""),
    (_PATCH, ""),
    (_DELETE, ""),
    (_PATCH, "/toggle"),
    (_POST, "/changes"),
    (_POST, "/edit-session/compare"),
    (_POST, "/edit-session/apply"),
    (_POST, "/restore"),
    (_POST, "/validate"),
    (_PUT, "/canvas-layout"),
    (_PUT, rf"/annotations/{_SEG}"),
    (_DELETE, rf"/annotations/{_SEG}"),
    (_PUT, rf"/annotations/{_SEG}/image"),
    (_DELETE, rf"/annotations/{_SEG}/image"),
)

PLACE_ROUTES: tuple[PlaceRoute, ...] = (
    # --- the work in a project ----------------------------------------------------------
    _route(
        _POST,
        rf"/api/projects/{_SEG}/workflow-preview",
        "workflows.run",
        "workflows.run",
        "project",
    ),
    _route(
        _POST,
        rf"/api/projects/{_SEG}/notifications/dispatch",
        "notify.dispatch",
        "notify.dispatch",
        "project",
    ),
    _route(
        _POST,
        rf"/api/projects/{_SEG}/extensions/{_SEG}/external-effects/{_SEG}/resolution",
        "extensions.use",
        "extensions.use",
        "project",
    ),
    _route(_POST, r"/api/workflow-runs", "workflows.run", "workflows.run", "service"),
    _route(_POST, rf"/api/workflows/{_SEG}/run", "workflows.run", "workflows.run", "service"),
    _route(_POST, rf"/api/approvals/{_SEG}", "approvals.decide", "approvals.decide", "service"),
    _route(
        _POST,
        rf"/api/jobs/{_SEG}/decision-overrides",
        "approvals.decide",
        "approvals.decide",
        "service",
    ),
    _route(
        _POST,
        rf"/api/jobs/{_SEG}/(?:acknowledge|unacknowledge|cancel|restart|retry-step)",
        "jobs.write",
        "jobs.write",
        "service",
    ),
    _route(_POST, r"/api/reports/generate", "reports.write", "reports.write", "service"),
    _route(
        _POST,
        rf"/api/extensions/{_SEG}/(?:action|query)/{_SEG}",
        "extensions.use",
        "extensions.use",
        "service",
    ),
    # --- a project's own stored secrets -------------------------------------------------
    _route(
        _POST,
        rf"/api/projects/{_SEG}/secrets",
        "secrets.project.manage",
        "secrets.project.manage",
        "project",
    ),
    _route(
        _PUT,
        rf"/api/projects/{_SEG}/secrets/{_SEG}/value",
        "secrets.project.manage",
        "secrets.project.manage",
        "project",
    ),
    _route(
        _DELETE,
        rf"/api/projects/{_SEG}/secrets/{_SEG}",
        "secrets.project.manage",
        "secrets.project.manage",
        "project",
    ),
    *(
        _route(
            method,
            rf"/api/projects/{_SEG}/workflows/{_SEG}/secret-bindings/{_SEG}",
            "secrets.bind",
            "secrets.project.manage",
            "project",
        )
        for method in (_PUT, _DELETE)
    ),
    # --- workflows whose every place is the person's ------------------------------------
    *(
        _route(
            _GET, rf"/api/workflows/{_WF}{suffix}", "registry.read", "workflows.manage", "workflow"
        )
        for suffix in _WORKFLOW_READS
    ),
    *(
        _route(
            method,
            rf"/api/workflows/{_WF}{suffix}",
            "workflows.manage",
            "workflows.manage",
            "workflow",
        )
        for method, suffix in _WORKFLOW_WRITES
    ),
    _route(_POST, r"/api/workflows", "workflows.manage", "workflows.manage", "create"),
    # --- the step catalogue the editor reads --------------------------------------------
    _route(
        _GET,
        r"/api/workflows/meta/(?:agent-file-formats|agent-skill-pairs|connector-catalog"
        r"|extension-form-schema|extension-install-contract)",
        "registry.read",
        "workflows.manage",
        "catalogue",
    ),
)


def place_route(method: str, path: str, permission: str | None) -> PlaceRoute | None:
    """The entry for this request and its route permission, or ``None``.

    A path holding ``?`` or ``#`` once decoded never matches.
    """
    text = str(path or "")
    if not permission or "?" in text or "#" in text:
        return None
    upper = str(method or "").upper()
    for route in PLACE_ROUTES:
        if route.method == upper and route.permission == permission and route.pattern.match(text):
            return route
    return None


__all__ = ["PLACE_ROUTES", "PlaceRoute", "place_route"]
