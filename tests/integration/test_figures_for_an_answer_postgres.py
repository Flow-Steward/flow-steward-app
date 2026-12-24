"""ADR 0059 decision 11: where an assistant finds the figures it may answer with.

A finished run read rows, corrected them and returned a report of the corrected ones. The
rows it read stand in the messages of its steps. The figures of an answer are the declared
output beside the report: the same for everybody who may read the run, however small the
window of messages and logs is, and never the rows on the way.
"""

from __future__ import annotations

import json
from copy import deepcopy
from uuid import uuid4

import httpx
import pytest
from psycopg.types.json import Jsonb

from core.application.orchestration.template_step_runtime import execute_template_step
from core.application.orchestration.transform_step_runtime import execute_transform_step
from core.application.registry.workflow_contract import WorkflowInterface
from core.application.registry.workflow_contract_service import WorkflowInterfaceService
from core.application.workflow_documents.report_examples import (
    FIGURES_INTERFACE_EXAMPLE,
    FIGURES_STEPS_EXAMPLE,
)
from tests.integration import test_hidden_result_surfaces_postgres as hiding
from tests.integration import test_restricted_run_surfaces_postgres as runs
from tests.integration._inbound_oauth_world import ORIGIN
from tests.integration.test_mcp_caller_identity_transport import call_tool
from tests.integration.test_restricted_run_surfaces_postgres import (  # noqa: F401
    require_audit_database,
    world,
)

pytestmark = pytest.mark.integration

#: What the query returned, and what is left after the returned goods are taken off.
READ, FINAL = 9134.5, 7801.25
ABOUT = {
    "measure": "Paid orders without returned goods",
    "period": "Seven days from the first day of the week",
    "time_zone": "Europe/Berlin",
    "exclusions": "Cancelled orders",
    "calculated_at": "2026-12-23T10:00:00+00:00",
}
WINDOWS = [(1, 1), (50, 50)]


def _finish(state: dict) -> dict:
    """The steps after the query, as the example for authors has them."""
    state["outputs"] = {}
    for step in FIGURES_STEPS_EXAMPLE:
        kind = step["step_kind"]
        run = {"transform": execute_transform_step, "template": execute_template_step}.get(kind)
        if run is None:
            continue
        config = deepcopy(step["override"][kind])
        done = run(config=config, state=state)
        assert done["ok"], done
        name = config["result_target"].removeprefix("state.outputs.")
        state["outputs"][name] = done["output"] if kind == "transform" else done["report"]
    interface = WorkflowInterface.from_settings({"callable": FIGURES_INTERFACE_EXAMPLE})
    result = WorkflowInterfaceService().validate_outputs(interface, state)
    assert result.ok, result.errors
    return result.dump()


def _returned(rows: list[dict], **query) -> dict:
    sales = {"rows": rows, "about": ABOUT, **query}
    return _finish(
        {
            "inputs": {"week_start": "2026-12-14"},
            "answer": {"week_start": "2026-12-14", "sales": sales},
        }
    )


def _message(world, job: str, summary: str, artifacts: dict) -> None:  # noqa: F811
    world.sql(
        """INSERT INTO platform_agent_messages (id, job_id, correlation_id, from_agent, to_agent,
                  step_id, skill, status, summary, envelope)
           SELECT %s, job_id, correlation_id, from_agent, to_agent, step_id, skill, status, %s,
                  envelope || %s FROM platform_agent_messages WHERE job_id = %s LIMIT 1""",
        (str(uuid4()), summary, Jsonb({"summary": summary, "artifacts": artifacts}), job),
    )


@pytest.fixture
def answered(world):  # noqa: F811
    hiding._give_tokens(world)
    job = world.plain["job_id"]
    read = {"dataset_query": {"result": {"rows": [{"region": "North", "revenue": READ}]}}}
    _message(world, job, "Read the sales", read)
    for number in range(3):
        _message(world, job, f"Step {number}", {"note": "ok"})
    _store(world, _returned([{"region": "North", "revenue": FINAL}]))
    return world


def _store(world, outputs: dict) -> None:  # noqa: F811
    world.sql(
        "UPDATE jobs SET status = 'completed', meta = meta || %s WHERE id = %s",
        (Jsonb({"workflow_outputs": outputs}), world.plain["job_id"]),
    )


def _rest(world, who: str, messages: int, logs: int, *, view: str = "model") -> dict:  # noqa: F811
    answer = hiding._client(world, who).get(
        f"/api/jobs/{world.plain['job_id']}/result",
        params={"include_messages_limit": messages, "include_logs_limit": logs, "view": view},
    )
    assert answer.status_code == 200, answer.text
    return answer.json()


@pytest.fixture
def ask(answered, monkeypatch):
    """The tool as an assistant calls it: over the transport, with the person's own token."""
    from fastapi.testclient import TestClient
    from mcp.server import MCPServer
    from mcp.server.transport_security import TransportSecuritySettings

    monkeypatch.setenv("FS_MCP_AUTH_DISABLED", "1")
    from core.entrypoints.mcp import server_api_tool
    from core.entrypoints.mcp.server_api_client import AppApiClient
    from core.entrypoints.mcp.server_caller_identity import McpCallerIdentityMiddleware
    from core.entrypoints.mcp.server_job_tools import job_result

    application = TestClient(answered.app, base_url=ORIGIN)

    def forward(request: httpx.Request) -> httpx.Response:
        path = request.url.raw_path.decode()
        answer = application.request(request.method, path, headers=dict(request.headers))
        return httpx.Response(answer.status_code, json=answer.json())

    monkeypatch.setattr(
        server_api_tool,
        "AppApiClient",
        lambda: AppApiClient(base_url=ORIGIN, transport=httpx.MockTransport(forward)),
    )
    server = MCPServer(name="figures", middleware=[McpCallerIdentityMiddleware(auth_enabled=False)])
    server.tool(name="job_result")(job_result)
    app = server.streamable_http_app(
        json_response=True,
        stateless_http=True,
        transport_security=TransportSecuritySettings(allowed_hosts=["localhost"]),
    )
    with TestClient(app, base_url="http://localhost") as client:

        def call(who: str, messages: int, logs: int) -> dict:
            limits = {"include_messages_limit": messages, "include_logs_limit": logs}
            result = call_tool(
                client,
                "job_result",
                {"job_id": answered.plain["job_id"], **limits},
                bearer=answered.tokens[who],
            )["result"]
            assert result["isError"] is False, result
            text = next(item["text"] for item in result["content"] if item["type"] == "text")
            assert json.loads(text) == result["structuredContent"]
            return result["structuredContent"]["data"]

        yield call


@pytest.mark.parametrize("who", ["admin", "operator"])
def test_the_figures_are_the_same_everywhere_and_equal_to_the_report(answered, ask, who) -> None:
    whole = _rest(answered, who, 50, 50, view="full")["workflow_result"]["outputs"]
    figures = whole["figures"]
    assert figures == {
        **ABOUT,
        "week_start": "2026-12-14",
        "units": {"revenue": "EUR"},
        "rows": [{"region": "North", "revenue": FINAL}],
        "truncated": False,
    }
    [table] = whole["sales_report"]["datasets"]
    assert [dict(zip(table["fields"], row, strict=True)) for row in table["rows"]] == figures[
        "rows"
    ]

    for window in WINDOWS:
        for bundle in (_rest(answered, f"{who} token", *window), ask(who, *window)):
            outputs = bundle["workflow_result"]["outputs"]
            assert outputs["figures"] == figures
            assert (
                "datasets" in outputs["sales_report"]
                and "components" not in (outputs["sales_report"])
            )
            assert outputs["sales_report"]["datasets"] == [{"id": "regions", "row_count": 1}]
            assert str(READ) not in json.dumps(bundle["workflow_result"])
            # The rows on the way come and go with the window: no source for an answer.
            on_the_way = json.dumps([bundle["artifacts"], bundle["raw"]["messages"]])
            assert (str(READ) in on_the_way) is (window == (50, 50))


@pytest.mark.parametrize("who", ["admin", "operator"])
def test_a_report_alone_gives_an_assistant_no_figure(answered, ask, who) -> None:
    outputs = _returned([{"region": "North", "revenue": FINAL}])
    del outputs["outputs"]["figures"]
    _store(answered, outputs)
    assert str(FINAL) in json.dumps(_rest(answered, who, 1, 1, view="full")["workflow_result"])
    for window in WINDOWS:
        result = ask(who, *window)["workflow_result"]
        assert set(result["outputs"]) == {"sales_report"}
        assert "1 rows" in result["outputs"]["sales_report"]["summary_text"]
        assert not {str(READ), str(FINAL)} & set(json.dumps(result).replace(",", " ").split())
        assert str(READ) not in json.dumps(result) and str(FINAL) not in json.dumps(result)


ROUNDED = [
    {"region": "North", "revenue": 0.1 + 0.2},
    {"region": "South", "revenue": 2.675},
    {"region": "East", "revenue": 1234567.005},
    {"region": "West", "revenue": -0.005},
]


@pytest.mark.parametrize("truncated", [False, True], ids=["whole list", "cut list"])
@pytest.mark.parametrize("order", [1, -1], ids=["as read", "other order"])
def test_the_table_and_the_figures_stay_equal(answered, ask, order, truncated) -> None:
    """Row by row and to the last digit, also when the query returned only a part."""
    rows = ROUNDED[::order]
    _store(answered, _returned(rows, truncated=truncated))
    whole = _rest(answered, "operator", 50, 50, view="full")["workflow_result"]["outputs"]
    [table] = whole["sales_report"]["datasets"]
    shown = [dict(zip(table["fields"], row, strict=True)) for row in table["rows"]]
    for window in WINDOWS:
        figures = ask("operator", *window)["workflow_result"]["outputs"]["figures"]
        assert figures["rows"] == shown == rows
        assert figures["truncated"] is truncated


def test_a_long_output_is_not_cut(answered, ask) -> None:
    rows = [{"region": f"Region {number}", "revenue": number + 0.5} for number in range(1000)]
    _store(answered, _returned(rows))
    assert ask("operator", 1, 1)["workflow_result"]["outputs"]["figures"]["rows"] == rows


def test_figures_an_administrator_hid_are_hidden_from_the_assistant_as_well(answered, ask) -> None:
    hiding._hide(answered, "figures")
    for window in WINDOWS:
        told = ask("operator", *window)
        assert set(told["workflow_result"]["outputs"]) == {"sales_report"}
        assert str(FINAL) not in json.dumps(told) and str(READ) not in json.dumps(told)
        assert ask("admin", *window)["workflow_result"]["outputs"]["figures"]["rows"]


def test_the_report_and_the_figures_have_one_source() -> None:
    assert runs.WORKFLOW and [step["step_id"] for step in FIGURES_STEPS_EXAMPLE][-2:] == [
        "figures",
        "report",
    ]
    report = FIGURES_STEPS_EXAMPLE[-1]["override"]["template"]
    assert {row["source"] for row in report["inputs"]} == {
        "state.outputs.figures",
        "state.outputs.figures.rows",
    }
