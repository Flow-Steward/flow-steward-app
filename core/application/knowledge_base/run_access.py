"""What a running workflow may do with a knowledge base (ADR 0086 §3), and the scopes of
callers that only reach the bases named for them.

A run has no person behind it. Three things decide, asked again at every call: the
administrator's switch of the base for reading or for updating, the bases the step names,
and the policies that may only take away. The right of whoever launched the workflow is
neither asked for nor passed on.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable
from dataclasses import dataclass

from pydantic import ConfigDict

from core.application.management.scope import ScopeContext


@dataclass(frozen=True, slots=True)
class WorkflowRun:
    """The run as its stored record says, never as its input or its state does."""

    job_id: str
    account_id: str
    project_id: str
    workflow_id: str
    #: The workflows that invoked this one, the outermost first. They get its result and
    #: no access to its bases.
    invoked_by: tuple[str, ...] = ()
    #: A Test Run reads as usual and shows what it would write.
    test_run: bool = False
    #: It is marked as restricted, so it may use a base that not everybody can read (§4).
    restricted: bool = False


#: (run, base ID, "read" or "update") -> whether it stays allowed.
RunPolicy = Callable[[WorkflowRun, str, str], bool]
_policies: list[RunPolicy] = []


def add_run_policy(policy: RunPolicy) -> Callable[[], None]:
    """Let ``policy`` refuse what the switches allow. It cannot allow anything itself.
    Returns the call that removes it."""
    _policies.append(policy)
    return lambda: _policies.remove(policy)


def policies_allow(run: WorkflowRun, base_id: str, use: str) -> bool:
    return all(policy(run, base_id, use) for policy in tuple(_policies))


class NamedBasesScope(ScopeContext):
    """A caller for whom only the named bases exist: nothing else is opened, listed or
    mentioned."""

    base_ids: frozenset[str]


class RunScope(NamedBasesScope):
    """A run in the place of a caller, with the bases its step names: every command checks
    it like a person."""

    model_config = ConfigDict(extra="forbid", arbitrary_types_allowed=True)

    run: WorkflowRun


class SiteScope(NamedBasesScope):
    """The company's website or another system, with the bases an administrator chose for
    its key."""

    site_id: str
    #: A system that only employees use, such as a CRM. It decides itself who sees what, so
    #: a base that not all employees can read may be chosen for it.
    internal: bool = False


def run_scope(run: WorkflowRun, base_ids: Iterable[str]) -> RunScope:
    return RunScope(
        account_id=run.account_id,
        project_id=run.project_id,
        workflow_id=run.workflow_id,
        actor_id=f"workflow:{run.workflow_id}",
        principal_type="workflow",
        run=run,
        base_ids=frozenset(str(item) for item in base_ids),
    )


__all__ = [
    "NamedBasesScope",
    "RunPolicy",
    "RunScope",
    "SiteScope",
    "WorkflowRun",
    "add_run_policy",
    "policies_allow",
    "run_scope",
]
