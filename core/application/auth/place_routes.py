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
* ``list``: the workflow list; it needs ``lifted_by`` held in some place, and the
  route lists only the workflows whose every place holds it (beside the ones the
  person's own ``registry.read`` shows).
* ``catalogue``: a read of the step catalogue the workflow editor needs (agent and
  skill pairs, callable workflows, connectors, file formats, extension forms, pick
  lists of agents, published blocks and saved queries) or of a test run it started,
  never a secret value; it needs ``lifted_by`` held in some place, and the route
  limits what it answers to the person's places.

* ``company``: a section of the company's registry (agents, skills, tools,
  guardrails, datasets) or its extension catalog. These objects belong to the whole
  company, so ``lifted_by`` held in any place opens the route, and the service holds
  the request to the company (and datasets to the person's projects).

A route may have several entries; the first one whose ``lifted_by`` the person holds
decides. A test classifies every route of the application against
:data:`PLACE_ROUTES`.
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
    # The builder's reads of the workflow's own settings, places and channels.
    "/export-policy",
    "/linked-projects",
    "/reactions",
    "/triggers",
    "/triggers/catalog",
    rf"/triggers/webhooks/{_SEG}/deliveries",
)
#: Changes to a workflow (route permission ``workflows.manage``): its metadata, its
#: definition (steps, groups, for-each), the editor session, a revision restored, the
#: canvas and its notes, turning it on or off, moving it to the trash, its test runs,
#: simulations and kept test outputs, its triggers, webhooks and reactions. Not here:
#: secret defaults of inputs, sample files, cloning and converting a group into a
#: child workflow.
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
    (_POST, "/test-run"),
    (_POST, rf"/steps/{_SEG}/test-run"),
    (_POST, "/simulate"),
    (_POST, "/transform-preview"),
    (_PUT, rf"/kept-test-outputs/{_SEG}"),
    (_DELETE, rf"/kept-test-outputs/{_SEG}"),
    (_POST, "/reactions"),
    (_POST, "/triggers/webhooks"),
    (_PATCH, rf"/triggers/webhooks/{_SEG}"),
    (_DELETE, rf"/triggers/webhooks/{_SEG}"),
    (_POST, rf"/triggers/webhooks/{_SEG}/rotate-secret"),
    (_POST, rf"/triggers/webhooks/{_SEG}/regenerate-entry-key"),
    (_POST, rf"/triggers/webhooks/{_SEG}/dry-run"),
    (_POST, "/triggers/providers"),
    (_PATCH, rf"/triggers/providers/{_SEG}"),
    (_DELETE, rf"/triggers/providers/{_SEG}"),
)

#: Registry sections a role opens for the company: the reads and the changes of each.
#: Not here: restoring a revision (the administrator's), categories, fields and
#: contracts' changes, data connections' changes, MCP connectors and published blocks.
_ID = _SEG
_SECTION_READS: dict[str, tuple[tuple[str, str], ...]] = {
    "agents": (
        (_GET, ""),
        (_GET, rf"/{_ID}"),
        (_POST, "/contract-validation/batch"),
        (
            _GET,
            rf"/{_ID}/(?:contract-validation|history|diff|performance|inputs|outputs"
            r"|own-inputs|own-outputs|effective-io|template-variables|skills|tools"
            r"|effective-tools)",
        ),
        (_GET, rf"/{_ID}/history/{_SEG}"),
    ),
    "skills": (
        (_GET, ""),
        (_GET, rf"/{_ID}"),
        (_POST, "/contract-validation/batch"),
        (_GET, rf"/{_ID}/(?:contract-validation|agents|history|diff|inputs|outputs)"),
        (_GET, rf"/{_ID}/history/{_SEG}"),
    ),
    "tools": (
        (_GET, ""),
        (_GET, rf"/{_ID}"),
        (_GET, rf"/{_ID}/(?:contract-validation|agents|history|diff)"),
        (_GET, rf"/{_ID}/history/{_SEG}"),
    ),
    "guardrails": (
        (_GET, ""),
        (_GET, rf"/{_ID}"),
        (_GET, rf"/{_ID}/(?:history|diff)"),
        (_GET, rf"/{_ID}/history/{_SEG}"),
    ),
    "datasets": (
        (_GET, ""),
        (_GET, r"/(?:connectors|query-templates)"),
        (_GET, rf"/(?!data-connections$){_ID}"),
        (_GET, rf"/{_ID}/projects"),
    ),
}
_SECTION_CHANGES: dict[str, tuple[tuple[str, str], ...]] = {
    "agents": (
        (_POST, ""),
        (_PUT, rf"/{_ID}"),
        (_PATCH, rf"/{_ID}"),
        (_PATCH, rf"/{_ID}/toggle"),
        (_DELETE, rf"/{_ID}"),
        (_POST, rf"/{_ID}/(?:clone|generate-output-format|skills|tools)"),
        (
            _PUT,
            rf"/{_ID}/(?:inputs|outputs|own-inputs|own-outputs|relationships|skills/reorder)",
        ),
        (_PUT, rf"/{_ID}/skills/{_SEG}/prompt"),
        (_DELETE, rf"/{_ID}/(?:skills|tools)/{_SEG}"),
    ),
    "skills": (
        (_POST, ""),
        (_PUT, rf"/{_ID}"),
        (_PATCH, rf"/{_ID}"),
        (_PATCH, rf"/{_ID}/toggle"),
        (_DELETE, rf"/{_ID}"),
        (_POST, rf"/{_ID}/clone"),
        (_PUT, rf"/{_ID}/(?:inputs|outputs)"),
    ),
    "tools": (
        (_POST, ""),
        (_PUT, rf"/{_ID}"),
        (_PATCH, rf"/{_ID}"),
        (_PATCH, rf"/{_ID}/toggle"),
        (_DELETE, rf"/{_ID}"),
        (_GET, rf"/{_ID}/delete-plan"),
        (_POST, rf"/{_ID}/(?:delete|clone)"),
    ),
    "guardrails": (
        (_POST, ""),
        (_PUT, rf"/{_ID}"),
        (_PATCH, rf"/{_ID}"),
        (_PATCH, rf"/{_ID}/toggle"),
        (_DELETE, rf"/{_ID}"),
        (_PUT, rf"/{_ID}/agents"),
    ),
    "datasets": (
        (_POST, ""),
        (_PUT, rf"/{_ID}"),
        (_PATCH, rf"/{_ID}"),
        (_PATCH, rf"/{_ID}/toggle"),
        (_DELETE, rf"/{_ID}"),
        (_PUT, rf"/{_ID}/projects"),
        (_POST, rf"/data-connections/{_SEG}/introspect"),
        (_POST, "/query-templates"),
        (_PUT, rf"/query-templates/{_SEG}"),
        (_PATCH, rf"/query-templates/{_SEG}/toggle"),
        (_DELETE, rf"/query-templates/{_SEG}"),
        (_POST, rf"/query-templates/{_SEG}/(?:validate|preview|infer-output-schema)"),
    ),
}
#: Lists a section's pages choose from or name things by, beside the section itself:
#: the path, its route permission, the sections that read it and the kind.
_SECTION_SUPPORT: tuple[tuple[str, str, tuple[str, ...], str], ...] = (
    (r"/api/catalog-categories", "registry.manage", ("agents", "skills", "tools"), "company"),
    (r"/api/(?:fields|data-contracts)", "registry.manage", ("agents", "skills"), "company"),
    (r"/api/(?:skills|tools)", "registry.manage", ("agents",), "company"),
    (r"/api/model-selection/options", "registry.read", ("agents",), "company"),
    # Cut to the fields a choice needs, as for the step editor.
    (r"/api/agents", "registry.manage", ("guardrails",), "catalogue"),
    (r"/api/datasets/data-connections", "registry.manage", ("datasets",), "catalogue"),
)
#: The changelog names an entity by its type; a section reads only its own.
_CHANGELOG_TYPES = {
    "agents": "agent",
    "skills": "skill",
    "tools": "tool",
    "guardrails": "guardrail",
}


def _company_routes() -> tuple[PlaceRoute, ...]:
    """The registry sections and the extension catalog."""
    routes: list[PlaceRoute] = []
    for area, reads in _SECTION_READS.items():
        routes += [
            _route(method, rf"/api/{area}{suffix}", "registry.manage", f"{area}.manage", "company")
            for method, suffix in (*reads, *_SECTION_CHANGES[area])
        ]
        if area in _CHANGELOG_TYPES:
            routes.append(
                _route(
                    _GET,
                    rf"/api/changelog/{_CHANGELOG_TYPES[area]}/{_SEG}/(?:history|diff)",
                    "registry.read",
                    f"{area}.manage",
                    "company",
                )
            )
    routes += [
        _route(_GET, path, permission, f"{area}.manage", kind)
        for path, permission, areas, kind in _SECTION_SUPPORT
        for area in areas
    ]
    routes += [
        _route(method, rf"/api/extensions{suffix}", permission, "extensions.request", "company")
        for method, suffix, permission in (
            (_GET, "", "registry.read"),
            (_GET, "/catalog", "extensions.read"),
            (_GET, "/catalog/(?:updates|availability)", "registry.read"),
            (_GET, rf"/catalog/{_SEG}/icon", "registry.read"),
            (_GET, rf"/{_SEG}/icon", "registry.read"),
            (_GET, "/capabilities/archive-lifecycle", "registry.read"),
            (_GET, "/install-requests", "extensions.manage"),
            (_POST, "/install-requests", "extensions.manage"),
            (_POST, rf"/install-requests/{_SEG}/cancel", "extensions.manage"),
            (_POST, rf"/{_SEG}/account-enablement/enable", "extensions.manage"),
        )
    ]
    return tuple(routes)


PLACE_ROUTES: tuple[PlaceRoute, ...] = (
    # --- the company's registry sections and extension catalog --------------------------
    *_company_routes(),
    # --- the work in a project ----------------------------------------------------------
    _route(
        _POST,
        rf"/api/projects/{_SEG}/workflow-preview",
        "workflows.run",
        "workflows.run",
        "project",
    ),
    # The workflows a project links, which the builder of a workflow of the place reads;
    # changing the links stays the administrator's.
    _route(
        _GET,
        rf"/api/projects/{_SEG}/workflows",
        "workflows.manage",
        "workflows.manage",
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
    _route(_GET, r"/api/workflows", "registry.read", "workflows.manage", "list"),
    # --- the step catalogue the editor reads --------------------------------------------
    _route(
        _GET,
        r"/api/workflows/meta/(?:agent-file-formats|agent-skill-pairs|callable-workflows"
        r"|connector-catalog|extension-form-schema|extension-install-contract)",
        "registry.read",
        "workflows.manage",
        "catalogue",
    ),
    # The state of a test run the editor started; the route checks its workflow.
    _route(
        _GET, rf"/api/workflows/test-runs/{_SEG}", "registry.read", "workflows.manage", "catalogue"
    ),
    # Pick lists of the step editor, read only; the routes answer a person who reads
    # them through a place with the fields a choice needs, never a definition.
    _route(_GET, r"/api/agents", "registry.manage", "workflows.manage", "catalogue"),
    _route(_GET, r"/api/published-blocks", "registry.manage", "workflows.manage", "catalogue"),
    _route(
        _GET, r"/api/datasets/query-templates", "registry.manage", "workflows.manage", "catalogue"
    ),
)


def place_route(
    method: str, path: str, permission: str | None, held: frozenset[str] | None = None
) -> PlaceRoute | None:
    """The entry for this request and its route permission, or ``None``.

    With ``held`` only an entry whose ``lifted_by`` is among them counts. A path
    holding ``?`` or ``#`` once decoded never matches.
    """
    text = str(path or "")
    if not permission or "?" in text or "#" in text:
        return None
    upper = str(method or "").upper()
    for route in PLACE_ROUTES:
        if held is not None and route.lifted_by not in held:
            continue
        if route.method == upper and route.permission == permission and route.pattern.match(text):
            return route
    return None


__all__ = ["PLACE_ROUTES", "PlaceRoute", "place_route"]
