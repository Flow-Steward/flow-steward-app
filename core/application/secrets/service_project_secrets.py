"""A project's own stored secrets (ADR 0076 section 8c).

Every catalog secret belongs to the company unless ``catalog_secrets.project_id``
names the project that owns it. A person limited to places may, through a role of a
place holding ``secrets.project.manage``:

* create, replace and delete the secrets of a project where they hold it;
* choose such a secret for a secret input of a workflow, or remove that choice, only
  when the chosen (or removed) secret belongs to a project where they hold it and the
  workflow is linked only to projects where they hold it (the workflow's places,
  checked under its places lock in the same transaction as the write).

A secret of the company, or of another project, stays with the person's own role
(``secrets.bind``, ``secrets.value.write``, ``secrets.delete``). Approving the use of
any secret stays ``secrets.approve``. Without a limit the person's own role decides;
a person limited to places holds ``secrets.project.manage`` only where a place gives
it. No operation here ever returns a value.

A trashed project's secrets stay its own; deleting the project for good hands them to
the company (the foreign key's ``ON DELETE SET NULL (project_id)``), so a secret that
is bound elsewhere is never left dangling or deleted with the project.
"""

from __future__ import annotations

from typing import Any

from core.application.auth.principal import is_token_scoped_principal
from core.application.auth.workflow_places import (
    WORKFLOW_SHARED_MESSAGE,
    projects_holding,
    workflow_within_places,
)
from core.application.management.errors import (
    ServiceConflictError,
    ServiceForbiddenError,
    ServiceNotFoundError,
    ServiceValidationError,
)
from core.application.management.scope import ScopeContext
from core.application.secrets import backend_repository, repository
from core.application.secrets.authority import (
    SECRET_PROJECT_MANAGE_PERMISSION,
    actor_identity,
    holds_secret_permission,
    require_project_secret_manage,
    require_secret_read_metadata,
)
from core.infrastructure.security.secret_backends import invalidate_cached_secret

#: A secret of the company or of another project chosen through a role of a place.
FOREIGN_SECRET_MESSAGE = "Only a stored secret of one of your projects can be chosen here"
#: A project's secret also used where the person holds no role of a place.
SECRET_USED_ELSEWHERE_MESSAGE = (
    "This secret is also used outside your places; only an administrator can change its value"
)
#: A limited person whose places do not give ``secrets.project.manage`` in the project.
PROJECT_SECRETS_REFUSAL_MESSAGE = "Your role in this project does not allow this action"
_NOT_FOUND_MESSAGE = "Secret not found"


def _text(value: Any) -> str:
    return str(value or "").strip()


def place_secret_projects(scope: Any, workflow_id: str = "") -> frozenset[str]:
    """Projects where a limited person holds ``secrets.project.manage`` (for a workflow).

    Empty for everybody else: their own role decides.
    """
    if getattr(scope, "project_permissions", None) is None:
        return frozenset()
    return projects_holding(
        scope.project_permissions,
        getattr(scope, "workflow_permissions", None),
        getattr(scope, "project_workflow_ids", None),
        _text(workflow_id),
        SECRET_PROJECT_MANAGE_PERMISSION,
    )


class ProjectSecretsMixin:
    """Mixed into ``SecretCatalogService``."""

    def _require_project_secrets(self, scope: ScopeContext, project_id: Any) -> None:
        """``secrets.project.manage`` in this project.

        A person limited to places (``scope.project_permissions`` set) must hold it in
        the project itself, whatever their own role holds; a token of theirs also
        needs its scope. Everybody else needs it from their own role.
        """
        if getattr(scope, "project_permissions", None) is None:
            require_project_secret_manage(scope)
            return
        if _text(project_id) not in place_secret_projects(scope):
            raise ServiceForbiddenError(PROJECT_SECRETS_REFUSAL_MESSAGE)
        if is_token_scoped_principal(scope):
            require_project_secret_manage(scope)

    def _project_secret(
        self, cur: Any, scope: ScopeContext, project_id: str, secret_id: Any
    ) -> dict[str, Any]:
        """A secret the project owns, locked; another project's or the company's is 404."""
        secret = self._secret_in_scope(cur, scope, secret_id, lock=True)  # type: ignore[attr-defined]
        owner = repository.secret_owner_project(
            cur, account_id=scope.account_id, secret_id=secret["id"]
        )
        if owner != project_id:
            raise ServiceNotFoundError(_NOT_FOUND_MESSAGE)
        return secret

    @staticmethod
    def _require_used_only_within_places(cur: Any, scope: ScopeContext, secret_id: Any) -> None:
        """Through a role of a place, a value changes only where every use is theirs.

        An administrator may bind a project's secret elsewhere (another project's
        connection, a workflow shared with other projects, an account-wide consumer);
        a new value would then reach places the person does not hold, so it is refused.
        The secret row is locked by the caller, so no binding is added meanwhile (a new
        binding's foreign key waits for it). Nothing is checked without a limit.
        """
        if getattr(scope, "project_permissions", None) is None:
            return
        held = place_secret_projects(scope)
        for usage in repository.bindings_for_secret(
            cur, account_id=scope.account_id, secret_id=secret_id
        ):
            kind = usage.get("consumer_kind")
            if kind == "project_connection" and _text(usage.get("project_id")) in held:
                continue
            workflow_id = _text(usage.get("workflow_id"))
            if kind == "workflow_input" and workflow_within_places(
                cur,
                scope.account_id,
                workflow_id,
                place_secret_projects(scope, workflow_id),
            ):
                continue
            raise ServiceForbiddenError(SECRET_USED_ELSEWHERE_MESSAGE)

    def list_project_secrets(self, project_id: Any, scope: ScopeContext) -> list[dict[str, Any]]:
        from core.application.secrets.service import public_secret

        require_secret_read_metadata(scope)
        with self._transaction() as (_conn, cur):  # type: ignore[attr-defined]
            project = self._project_in_scope(cur, scope, project_id)  # type: ignore[attr-defined]
            rows = repository.list_project_secrets(
                cur, account_id=scope.account_id, project_id=project
            )
        return [
            {**public_secret(row, usage_count=row.get("usage_count")), "project_id": project}
            for row in rows
        ]

    def create_project_secret(
        self, project_id: Any, scope: ScopeContext, *, name: Any, value: Any, description: Any = ""
    ) -> dict[str, Any]:
        from core.application.secrets.service import (
            _validated_description,
            _validated_name,
            _validated_value,
            public_secret,
        )

        self._require_project_secrets(scope, project_id)
        validated_name = _validated_name(name)
        validated_value = _validated_value(value)
        validated_description = _validated_description(description)
        _kind, actor = actor_identity(scope)
        with self._transaction() as (conn, cur):  # type: ignore[attr-defined]
            project = self._project_in_scope(cur, scope, project_id)  # type: ignore[attr-defined]
            secret = repository.insert_secret(
                cur,
                account_id=scope.account_id,
                name=validated_name,
                description=validated_description,
                actor=actor,
                project_id=project,
            )
            self._store_value(  # type: ignore[attr-defined]
                conn,
                account_id=scope.account_id,
                storage_ref_key=secret["storage_ref_key"],
                value=validated_value,
            )
            self._audit(  # type: ignore[attr-defined]
                cur, scope, "create", {"secret_id": secret["id"], "project_id": project}
            )
        return {**public_secret(secret, usage_count=0), "project_id": project}

    def replace_project_secret_value(
        self, project_id: Any, secret_id: Any, scope: ScopeContext, *, value: Any
    ) -> dict[str, Any]:
        from core.application.secrets.service import _validated_value, public_secret

        self._require_project_secrets(scope, project_id)
        validated_value = _validated_value(value)
        _kind, actor = actor_identity(scope)
        with self._transaction() as (conn, cur):  # type: ignore[attr-defined]
            project = self._project_in_scope(cur, scope, project_id)  # type: ignore[attr-defined]
            secret = self._project_secret(cur, scope, project, secret_id)
            self._require_used_only_within_places(cur, scope, secret["id"])
            if backend_repository.get_locator(
                cur, account_id=scope.account_id, ref_key=secret["storage_ref_key"]
            ):
                raise ServiceValidationError(
                    "This secret is kept by an external secret backend; an administrator "
                    "changes its value"
                )
            self._store_value(  # type: ignore[attr-defined]
                conn,
                account_id=scope.account_id,
                storage_ref_key=secret["storage_ref_key"],
                value=validated_value,
            )
            repository.touch_value(
                cur, account_id=scope.account_id, secret_id=secret["id"], actor=actor
            )
            self._audit(  # type: ignore[attr-defined]
                cur, scope, "replace_value", {"secret_id": secret["id"], "project_id": project}
            )
        return {**public_secret(secret), "project_id": project}

    def delete_project_secret(
        self, project_id: Any, secret_id: Any, scope: ScopeContext
    ) -> dict[str, Any]:
        """Delete a project's secret nothing uses; a used one is refused."""
        self._require_project_secrets(scope, project_id)
        with self._transaction() as (_conn, cur):  # type: ignore[attr-defined]
            project = self._project_in_scope(cur, scope, project_id)  # type: ignore[attr-defined]
            secret = self._project_secret(cur, scope, project, secret_id)
            usages = repository.bindings_for_secret(
                cur, account_id=scope.account_id, secret_id=secret["id"]
            )
            if usages:
                raise ServiceConflictError(
                    f"Secret is used by {len(usages)} consumer(s); remove those bindings first"
                )
            # The FK on bindings still refuses a binding created concurrently after the
            # check above; the transaction then fails as a whole.
            repository.delete_secret(
                cur,
                account_id=scope.account_id,
                secret_id=secret["id"],
                storage_ref_key=secret["storage_ref_key"],
            )
            # Forget where an external backend keeps it, as the company delete does.
            backend_repository.delete_locator(
                cur, account_id=scope.account_id, ref_key=secret["storage_ref_key"]
            )
            self._audit(  # type: ignore[attr-defined]
                cur, scope, "delete", {"secret_id": secret["id"], "project_id": project}
            )
        invalidate_cached_secret(scope.account_id, secret["storage_ref_key"])
        return {"deleted": True, "id": str(secret["id"])}

    # -- choosing a secret for a workflow's input through a role of a place -------------

    def _place_choice(
        self, scope: ScopeContext, project_id: Any, workflow_id: Any
    ) -> frozenset[str] | None:
        """``None`` when ``secrets.bind`` decides; else the places of a place-role choice.

        Without a limit the own role decides (``None``). A limited person choosing with
        ``secrets.bind`` needs it from the own role and from the place of the workflow
        in this project. Otherwise the choice is a place-role one: the places are the
        projects where the person holds ``secrets.project.manage`` for this workflow,
        and the request's own project must be one of them, or it is refused.
        """
        if getattr(scope, "project_permissions", None) is None:
            return None
        from core.application.management.guards import scoped_place_permissions

        held = scoped_place_permissions(scope, _text(project_id), _text(workflow_id) or None)
        if (
            held is not None
            and "secrets.bind" in held
            and holds_secret_permission(scope, "secrets.bind")
        ):
            return None
        places = place_secret_projects(scope, _text(workflow_id))
        if _text(project_id) not in places:
            raise ServiceForbiddenError(PROJECT_SECRETS_REFUSAL_MESSAGE)
        if is_token_scoped_principal(scope):
            require_project_secret_manage(scope)
        return places

    def _check_place_choice(
        self,
        cur: Any,
        scope: ScopeContext,
        places: frozenset[str],
        workflow_id: Any,
        secret_id: Any,
    ) -> None:
        """In the write's transaction: the workflow within the places, the secret theirs."""
        if not workflow_within_places(cur, scope.account_id, _text(workflow_id), places):
            raise ServiceForbiddenError(WORKFLOW_SHARED_MESSAGE)
        owner = repository.secret_owner_project(
            cur, account_id=scope.account_id, secret_id=_text(secret_id)
        )
        if not owner or owner not in place_secret_projects(scope):
            raise ServiceForbiddenError(FOREIGN_SECRET_MESSAGE)


__all__ = [
    "FOREIGN_SECRET_MESSAGE",
    "PROJECT_SECRETS_REFUSAL_MESSAGE",
    "SECRET_USED_ELSEWHERE_MESSAGE",
    "ProjectSecretsMixin",
    "place_secret_projects",
]
