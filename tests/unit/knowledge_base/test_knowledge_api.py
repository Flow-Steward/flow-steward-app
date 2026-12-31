"""The HTTP surface: routes reach the right command and refusals keep their code."""

from __future__ import annotations

import asyncio
import base64
import csv
import io
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from fastapi import FastAPI
from fastapi.responses import JSONResponse
from fastapi.testclient import TestClient
from mcp import Client

from core.application.extensions.artifact_dataset_plane_v2 import ArtifactDatasetPlane
from core.application.extensions.artifact_storage import create_storage_adapter
from core.application.knowledge_base import uploads
from core.application.knowledge_base.package_format import base_snapshot
from core.application.knowledge_base.packages import (
    Package,
    base_id_of,
    card_id_of,
    install_bases,
)
from core.application.knowledge_base.semantic import SemanticIndex, SemanticState
from core.entrypoints.api import knowledge_base
from core.entrypoints.mcp import server_knowledge_tools, server_maintenance
from core.entrypoints.mcp.server import mcp
from core.entrypoints.mcp.server_api_client import AppApiError
from tests.support.knowledge_packages import base_files
from tests.unit.knowledge_base.knowledge_world import ACCOUNT, USERS, World, person
from tests.unit.knowledge_base.system_example import ORDER, example

ROOT = "/api/knowledge-bases"


@pytest.fixture
def world(monkeypatch) -> World:
    world = World()
    monkeypatch.setattr(knowledge_base, "postgres_session", lambda _store: world.session)
    monkeypatch.setattr(SemanticIndex, "_key", lambda _self, _account: None)
    monkeypatch.setattr(SemanticIndex, "state", lambda _self, _account: SemanticState.OFF)
    return world


@pytest.fixture
def call(world: World):
    who = {"name": "anna"}
    app = FastAPI()
    app.include_router(
        knowledge_base.create_api_knowledge_base_router(
            knowledge_store=lambda: None,
            identity_store=lambda: None,
            request_scope=lambda _request: person(who["name"]),
            service_error_response=lambda exc: JSONResponse(exc.payload, exc.status_code),
            api_error_response=lambda exc: JSONResponse({"error": str(exc)}, 500),
            artifact_plane=ArtifactDatasetPlane(
                storage=create_storage_adapter({"backend": "memory"})
            ),
        )
    )
    client = TestClient(app)

    def send(name: str, method: str, path: str, body=None, expect: int = 200, **form):
        who["name"] = name
        response = client.request(method, ROOT + path, json=body, **form)
        assert response.status_code == expect, response.text
        return response if path.find("/export") > 0 else response.json()

    return send


def test_from_an_empty_account_to_a_published_card(call) -> None:
    empty = call("anna", "GET", "")
    assert empty["bases"] == [] and len(empty["people"]) == len(USERS)
    assert empty["search"] == {
        "state": "off",
        "waiting": 0,
        "languages": empty["search"]["languages"],
        "can_manage": True,
    }
    base = call("anna", "POST", "", {"name": "Services", "audience": "all_employees"})["id"]
    draft = call("oleg", "POST", f"/{base}/drafts", {"cards": [{"title": "Pets"}]})
    where = f"/{base}/drafts/{draft['draft_id']}"
    call("oleg", "POST", f"{where}/submit", {"expected_revision": 1})
    assert [row["id"] for row in call("anna", "GET", "/review")["drafts"]] == [draft["draft_id"]]
    assert call("anna", "GET", "/queue-counts") == {"review": 1, "unanswered": 0}
    call("oleg", "GET", "/queue-counts", expect=403)
    refused = call("anna", "POST", f"{where}/publish", {"expected_revision": 1}, 400)
    assert refused["code"] == "knowledge_card_incomplete"
    call(
        "anna", "POST", f"{where}/return", {"comment": "Describe the rule", "expected_revision": 1}
    )
    [mine] = call("oleg", "GET", f"/{base}/drafts")["drafts"]
    assert (mine["status"], mine["comment"]) == ("returned", "Describe the rule")
    card = {"title": "Pets", "description": "Dogs stay free"}
    done = call("anna", "POST", f"/{base}/publish", {"cards": [card]})
    card_id = done["cards"][0]["card_id"]
    assert call("vera", "GET", f"/{base}/cards")["total"] == 1
    assert call("vera", "GET", f"/{base}/cards/{card_id}")["description"] == "Dogs stay free"
    found = call("vera", "POST", "/search", {"query": "dogs"})
    assert (found["status"], found["warnings"][0]["code"]) == ("found", "semantic_off")
    assert "people" not in repr(call("vera", "GET", "")["people"])


def test_the_list_of_a_base_holds_what_waits_when_it_is_asked_for(call) -> None:
    base = call("anna", "POST", "", {"name": "Services", "audience": "all_employees"})["id"]
    cards = [{"title": title, "description": "Text"} for title in ("Parking", "Pool")]
    draft = call("oleg", "POST", f"/{base}/drafts", {"cards": cards})
    where, first = f"/{base}/drafts/{draft['draft_id']}", draft["cards"][0]["card_id"]
    assert call("oleg", "GET", f"/{base}/cards")["total"] == 0
    listed = call("oleg", "GET", f"/{base}/cards?state=all&text=park")
    assert [(card["title"], card["state"]) for card in listed["cards"]] == [("Parking", "draft")]
    named = call("oleg", "GET", f"/{base}/cards?state=all&select=true&upload={draft['draft_id']}")
    assert len(named["cards"]) == 2
    assert len(call("oleg", "GET", f"{where}?card={first}")["cards"]) == 1
    body = {"expected_revision": 1, "card_ids": [first]}
    assert call("oleg", "POST", f"{where}/submit", body)["status"] == "submitted"
    left = call("oleg", "GET", f"/{base}/drafts")["drafts"]
    assert sorted((row["status"], row["whole"], row["questions"]) for row in left) == [
        ("open", False, 0),
        ("submitted", False, 0),
    ]


def test_a_wrong_argument_of_an_assistant_never_widens_the_search(call, monkeypatch) -> None:
    """A real tools/call as an operator, down to the search itself: two open bases with
    similar cards and one that only administrators open."""
    bases = {}
    for name, audience in (
        ("Shop", "all_employees"),
        ("Rent", "all_employees"),
        ("Pay", "administrators"),
    ):
        bases[name] = call("anna", "POST", "", {"name": name, "audience": audience})["id"]
        text = "The deposit is 50 EUR" + (" for a drill" if name == "Rent" else "")
        card = {"title": f"Deposit {name}", "description": text}
        call("anna", "POST", f"/{bases[name]}/publish", {"cards": [card]})

    class Direct:
        expect = 200

        def request(self, method: str, path: str, **sent):
            answer = call("oleg", method, path.removeprefix(ROOT), sent["json_body"], self.expect)
            if self.expect != 200:
                raise AppApiError(self.expect, answer)
            return answer

    monkeypatch.setattr(server_knowledge_tools, "AppApiClient", Direct)
    monkeypatch.setattr(server_knowledge_tools, "current_caller_bearer", lambda: "caller-token")
    monkeypatch.setattr(server_knowledge_tools, "_origin", lambda: "https://steward.example.com")
    monkeypatch.setattr(
        server_maintenance.AppApiClient,
        "request_async",
        AsyncMock(return_value={"status": "disabled"}),
    )
    monkeypatch.setattr(
        "mcp.server.auth.middleware.auth_context.get_access_token",
        lambda: SimpleNamespace(scopes=["admin:all"], token="caller-token"),
    )

    def tool(**arguments):
        async def run():
            async with Client(mcp) as client:
                return await client.call_tool("knowledge_search", arguments)

        answer = asyncio.run(run())
        return answer.is_error, answer.content[0].text

    def titles(query: str = "deposit", **arguments) -> list[str]:
        refused, text = tool(query=query, **arguments)
        assert not refused, text
        return sorted(hit["title"] for hit in json.loads(text)["data"]["results"])

    assert titles() == ["Deposit Rent", "Deposit Shop"]
    assert titles(base_ids=[bases["Shop"]]) == ["Deposit Shop"]
    refused, text = tool(query="deposit", base_id=bases["Shop"])
    assert refused and "“base_id”" in text and "base_ids" in text
    assert "Deposit" not in text, "no answer from a base nobody asked for"
    # The chosen base stays chosen when nothing in it fits, and a closed one says nothing.
    assert titles("drill") == ["Deposit Rent"]
    assert titles("drill", base_ids=[bases["Shop"]]) == []
    monkeypatch.setattr(Direct, "expect", 404)
    refused, text = tool(query="deposit", base_ids=[bases["Pay"]])
    assert refused and "knowledge_base_not_found" in text and "Deposit" not in text


def test_a_removal_names_what_the_person_saw(call) -> None:
    base = call("anna", "POST", "", {"name": "Services", "audience": "all_employees"})["id"]
    draft = call("oleg", "POST", f"/{base}/drafts", {"cards": [{"title": "Pets"}]})["draft_id"]
    where = f"/{base}/drafts/{draft}"
    more = {"draft_id": draft, "expected_revision": 1, "cards": [{"title": "An hour of work"}]}
    call("oleg", "POST", f"/{base}/drafts", more)
    call("anna", "POST", f"{where}/discard", expect=422)
    refused = call("anna", "POST", f"{where}/discard", {"expected_revision": 1}, 409)
    assert (refused["code"], refused["revision"]) == ("knowledge_draft_changed", 2)
    assert call("oleg", "GET", where)["card_count"] == 2
    call("anna", "POST", f"{where}/discard", {"expected_revision": 2})

    done = call("anna", "POST", f"/{base}/publish", {"cards": [{"title": "A", "description": "B"}]})
    card = f"/{base}/cards/{done['cards'][0]['card_id']}"
    call("anna", "DELETE", card, expect=422)
    assert call("anna", "DELETE", f"{card}?revision=7", expect=409)["code"] == (
        "knowledge_card_changed"
    )
    call("anna", "DELETE", f"{card}?revision=1")


def test_taxonomy_changes_are_local_and_only_managers_edit_them(call) -> None:
    base, other = [
        call("anna", "POST", "", {"name": name, "audience": "all_employees"})["id"]
        for name in ("Products", "Services")
    ]
    url = f"/{base}/taxonomy"
    body = {"kind": "tag", "name": "Summer", "revision": 0}
    for user in ("vera", "oleg"):
        call(user, "GET", "/structure", None, 403)
        call(user, "PATCH", url, body, 403)
    assert call("anna", "PATCH", url, body)["revision"] == 1
    assert call("anna", "PATCH", url, body, 409)["code"] == "knowledge_taxonomy_changed"
    rows = {b["id"]: b for b in call("anna", "GET", "/structure")["bases"]}
    assert rows[base]["taxonomy"]["tags"] == ["Summer"]
    assert rows[other]["taxonomy"]["tags"] == []
    assert call("vera", "GET", f"/{base}")["taxonomy"]["tags"] == ["Summer"]
    assert call("vera", "GET", f"/{other}")["taxonomy"]["tags"] == []
    call("oleg", "POST", f"/{base}/drafts", {"cards": [{"title": "Trip", "tags": ["Typo"]}]}, 400)
    call("oleg", "POST", f"/{base}/drafts", {"cards": [{"title": "Trip", "tags": ["Summer"]}]})
    remove = {**body, "revision": 1, "operation": "delete"}
    call("oleg", "PATCH", url, remove, 403)
    assert call("anna", "PATCH", url, remove, 409)["code"] == "knowledge_taxonomy_in_use"
    assert call("anna", "GET", f"/{base}")["taxonomy"]["tags"] == ["Summer"]
    call("anna", "POST", f"/{base}/archive", {})
    assert [b["id"] for b in call("anna", "GET", "/structure")["bases"]] == [other]
    call("anna", "PATCH", url, {**body, "revision": 1, "name": "Winter"}, 409)


def test_a_viewer_reads_and_reports_but_changes_nothing(call) -> None:
    base = call("anna", "POST", "", {"name": "Services", "audience": "all_employees"})["id"]
    card = {"title": "Pets", "description": "Dogs"}
    done = call("anna", "POST", f"/{base}/publish", {"cards": [card]})
    card_id = done["cards"][0]["card_id"]
    for method, path, body in (
        ("POST", "", {"name": "Mine"}),
        ("PATCH", f"/{base}", {"name": "Mine"}),
        ("DELETE", f"/{base}", None),
        ("POST", f"/{base}/archive", {}),
        ("POST", f"/{base}/transfer", {"to_user_id": USERS["vera"][0]}),
        ("POST", f"/{base}/publish", {"cards": [card]}),
        ("POST", f"/{base}/drafts", {"cards": [card]}),
        ("POST", f"/{base}/cards/{card_id}/unpublish", None),
        ("DELETE", f"/{base}/cards/{card_id}?revision=1", None),
        ("DELETE", f"/{base}/cards/{card_id}/report?report={card_id}", None),
        ("GET", "/review", None),
        ("GET", "/unanswered", None),
        ("GET", f"/{base}/cards?withdrawn=true", None),
    ):
        call("vera", method, path, body, 403)
    call("vera", "POST", f"/{base}/cards/{card_id}/report", {"message": "Cats too"})
    [report] = call("anna", "GET", "/review")["reports"]
    assert (report["message"], report["reported_by"]) == ("Cats too", "vera")
    call("vera", "POST", f"/{base}/cards/{card_id}/report", {"message": "And birds"})
    call("anna", "DELETE", f"/{base}/cards/{card_id}/report", expect=422)
    call("anna", "DELETE", f"/{base}/cards/{card_id}/report?report={report['id']}")
    [later] = call("anna", "GET", "/review")["reports"]
    assert later["message"] == "And birds"
    call("anna", "DELETE", f"/{base}/cards/{card_id}/report?report={later['id']}")
    assert call("anna", "GET", "/review")["reports"] == []


def test_dismiss_selected_questions_only(call):
    for query in ("parking", "lake", "museum"):
        call("vera", "POST", "/search", {"query": query})
    questions = call("anna", "GET", "/unanswered")["questions"]
    ids = [row["id"] for row in questions[:2]]
    url = "/unanswered/dismiss"
    call("oleg", "POST", url, {"ids": ids}, 403)
    call("anna", "POST", url, {"ids": []}, 422)
    assert call("anna", "POST", url, {"ids": ids}) == {"dismissed": 2}
    assert call("anna", "GET", "/unanswered")["questions"] == questions[2:]


def test_unanswered_questions_can_be_dismissed(call) -> None:
    call("vera", "POST", "/search", {"query": "Is there parking?"})
    [question] = call("anna", "GET", "/unanswered")["questions"]
    assert question["question"] == "Is there parking?"
    page = call("anna", "GET", "/unanswered?search=PARK&per_page=5&frequency=once")
    assert page == {"total": 1, "questions": [question], "page": 1, "per_page": 5}
    assert call("anna", "GET", "/unanswered?frequency=repeated")["total"] == 0
    for invalid in ("page=0", "per_page=201", "frequency=bad"):
        call("anna", "GET", f"/unanswered?{invalid}", expect=422)
    call("anna", "DELETE", f"/unanswered/{question['id']}")
    assert call("anna", "GET", "/unanswered")["questions"] == []


def test_export_is_plain_text_a_spreadsheet_does_not_run(call) -> None:
    base = call("anna", "POST", "", {"name": "Services", "audience": "all_employees"})["id"]
    source = {"title": "Rules", "url": "https://example.com/r"}
    cards = [
        {"title": "=1+1", "description": "Dogs", "tags": ["a", "b"], "sources": [source]},
        {"title": "Alpha", "description": "# Text"},
    ]
    call("anna", "POST", f"/{base}/publish", {"cards": cards})
    sheet = call("vera", "GET", f"/{base}/export?format=csv")
    assert "attachment" in sheet.headers["content-disposition"]
    rows = list(csv.DictReader(io.StringIO(sheet.content.decode("utf-8-sig"))))
    assert [row["title"] for row in rows] == ["'=1+1", "Alpha"]
    assert (rows[0]["tags"], rows[0]["sources"]) == ("a; b", "Rules (https://example.com/r)")
    text = call("vera", "GET", f"/{base}/export?format=markdown").text
    assert text.startswith("# Services\n\n## =1+1") and "- Rules (https://example.com/r)" in text
    call("vera", "GET", f"/{base}/export?format=pdf", expect=400)


def test_a_kind_of_link_from_its_name_to_a_list(call) -> None:
    raw = {"name": "Suits", "reverse_name": "Suitable", "meaning": "An easy choice"}
    kind = call("anna", "POST", "/relation-kinds", raw)
    assert call("oleg", "POST", "/relation-kinds", {**raw, "name": "X"}, 403)["code"]
    base = call("anna", "POST", "", {"name": "Tours", "audience": "all_employees"})["id"]
    cards = [
        {"title": "Pensioners", "description": "A group", "card_key": "group"},
        {
            "title": "Promenade walk",
            "description": "Flat and short",
            "relations": [{"kind": "Suits", "card_key": "group"}],
        },
    ]
    call("anna", "POST", f"/{base}/publish", {"cards": cards})
    listed = call("vera", "GET", f"/{base}/cards")["cards"]
    group = next(card["card_id"] for card in listed if card["title"] == "Pensioners")
    offered = call("oleg", "GET", f"/{base}/link-targets?kind={kind['kind']}&text=pens")
    assert [card["card_id"] for card in offered["cards"]] == [group]
    query = f"linked_to={group}&link_kind={kind['kind']}:in"
    page = call("vera", "GET", f"/{base}/cards?{query}")
    assert [card["title"] for card in page["cards"]] == ["Promenade walk"]
    assert page["linked_to"]["title"] == "Pensioners"
    assert call("vera", "GET", f"/{base}/cards?{query}&link_hops=2")["total"] == 0
    linked = {"card_id": group, "kinds": ["Suits"], "hops": 1}
    found = call("vera", "POST", "/search", {"query": "walk", "linked_to": linked})
    assert [hit["title"] for hit in found["results"]] == ["Promenade walk"]
    refused = call("vera", "GET", f"/{base}/cards?linked_to={group}&link_hops=5", expect=400)
    assert refused["code"] == "knowledge_filter_invalid"
    change = {"revision": kind["revision"], "hidden": True}
    assert call("anna", "PATCH", f"/relation-kinds/{kind['kind']}", change)["hidden"]
    refused = call("anna", "DELETE", f"/relation-kinds/{kind['kind']}", expect=409)
    assert (refused["code"], refused["cards"]) == ("knowledge_relation_kind_in_use", 1)
    assert len(call("vera", "GET", "/relation-kinds")["kinds"]) == 5


def test_links_an_assistant_counted_wait_for_an_administrator(call) -> None:
    base = call("anna", "POST", "", {"name": "Paints", "audience": "all_employees"})["id"]
    cards = [
        {"title": name, "card_key": name, "description": "Stock"} for name in ("Enamel", "Brush")
    ]
    call("anna", "POST", f"/{base}/publish", {"cards": cards})
    pair = {"from": "Enamel", "to": "Brush", "strength": 2.1, "cases": 12}
    body = {"kind": "related", "links": [pair], "note": "Orders of November"}
    call("vera", "POST", f"/{base}/computed-links", body, 403)
    call("oleg", "POST", f"/{base}/computed-links", {**body, "rows": []}, 422)
    set_id = call("oleg", "POST", f"/{base}/computed-links", body)["set_id"]
    [waiting] = call("anna", "GET", "/review")["computed_links"]
    assert (waiting["id"], waiting["note"]) == (set_id, "Orders of November")
    call("oleg", "POST", f"/computed-links/{set_id}/confirm", expect=403)
    call("anna", "POST", f"/computed-links/{set_id}/confirm")
    listed = call("vera", "GET", f"/{base}/cards")["cards"]
    brush = next(card["card_id"] for card in listed if card["title"] == "Brush")
    [group] = call("vera", "GET", f"/{base}/cards/{brush}")["computed_relations"]
    assert [(link["title"], link["cases"]) for link in group["cards"]] == [("Enamel", 12)]
    call("anna", "DELETE", f"/computed-links/{set_id}")
    assert call("anna", "GET", "/relation-kinds")["computed_links"] == []


def test_a_proposed_kind_is_confirmed_with_its_draft(call) -> None:
    base = call("anna", "POST", "", {"name": "Tours", "audience": "all_employees"})["id"]
    body = {
        "cards": [
            {"title": "Pensioners", "card_key": "group"},
            {"title": "Walk", "relations": [{"kind": "Suits", "card_key": "group"}]},
        ],
        "proposals": {"relation_kinds": [{"name": "Suits", "meaning": "A good choice"}]},
    }
    draft = call("oleg", "POST", f"/{base}/drafts", body)
    [proposal] = draft["proposals"]["relation_kinds"]
    path = f"/{base}/drafts/{draft['draft_id']}/relation-kinds/{proposal['kind']}"
    call("oleg", "POST", path, {"expected_revision": 1}, 403)
    call("anna", "POST", path, {"expected_revision": 1})
    names = [kind["name"] for kind in call("vera", "GET", "/relation-kinds")["kinds"]]
    assert names[-1] == "Suits"


def test_a_proposed_type_is_confirmed_with_its_draft(call) -> None:
    base = call("anna", "POST", "", {"name": "Tours", "audience": "all_employees"})["id"]
    fields = [{"label": "Price", "kind": "number", "required": True}]
    body = {
        "cards": [{"title": "Walk", "entity_type": "Tour", "fields": {"price": 30}}],
        "proposals": {"types": [{"name": "Tour", "fields": fields}]},
    }
    draft = call("oleg", "POST", f"/{base}/drafts", body)
    [proposal] = draft["proposals"]["types"]
    path = f"/{base}/drafts/{draft['draft_id']}/types/{proposal['type_id']}"
    call("oleg", "POST", path, {"expected_revision": 1}, 403)
    call("anna", "POST", path, {"expected_revision": 1})
    assert [item["name"] for item in call("vera", "GET", f"/{base}")["types"]] == ["Tour"]


def test_a_file_arrives_from_the_page_and_through_a_one_time_address(call, monkeypatch) -> None:
    base = call("anna", "POST", "", {"name": "Rules", "audience": "all_employees"})["id"]
    lines = [{"card_key": "pets", "title": "Pets", "description": "Welcome"}, {"card_key": "cars"}]
    body = "\n".join(json.dumps(item) for item in lines).encode()
    form = {"files": {"file": ("cards.jsonl", body, "text/plain")}, "data": {"draft_id": ""}}
    page = call("oleg", "POST", f"/{base}/batches", None, **form)
    assert (page["cards"]["new"], [item["line"] for item in page["errors"]]) == (1, [2])
    where = f"/{base}/drafts/{page['draft_id']}"
    call("oleg", "POST", f"{where}/leave-out", {"lines": [2], "expected_revision": 1})
    view = call("oleg", "GET", f"{where}?limit=1")
    assert view["batch"]["problems"] == [] and view["revision"] == 2

    again = {**form, "data": {"draft_id": page["draft_id"], "expected_revision": "1"}}
    refused = call("oleg", "POST", f"/{base}/batches", None, 409, **again)
    assert refused["code"] == "knowledge_draft_changed"
    asked = {"purpose": "cards", "draft_id": page["draft_id"], "expected_revision": 2}
    path = call("oleg", "POST", f"/{base}/upload-links", asked)["path"]
    fixed = json.dumps({**lines[1], "title": "Cars", "description": "Park outside"}).encode()
    # The address has no session of its own; the caller of the request plays no part.
    other = "/.." + path.removeprefix("/api")
    sent = call("vera", "PUT", other, None, content=fixed)
    assert sent["draft_id"] == page["draft_id"] and sent["cards"]["new"] == 2
    assert call("vera", "PUT", other, None, 404, content=fixed)["code"] == (
        "knowledge_upload_link_gone"
    )
    call("vera", "POST", f"/{base}/upload-links", {"purpose": "cards"}, 403)

    monkeypatch.setattr(uploads, "max_bytes", lambda _purpose: 10)
    path = call("oleg", "POST", f"/{base}/upload-links", {"purpose": "cards"})["path"]
    refused = call("vera", "PUT", "/.." + path.removeprefix("/api"), None, 400, content=fixed)
    assert refused["code"] == "knowledge_file_too_large"


def test_a_system_description_is_imported_and_exported_as_its_folder(call) -> None:
    raw = {"name": "The shop", "audience": "all_employees", "kind": "system"}
    base = call("anna", "POST", "", raw)["id"]
    files = example()
    shown = call("anna", "POST", f"/{base}/import", {"files": files})
    assert shown["ready"] and shown["to_save"] == len(files) - 1 and shown["draft_id"] is None
    assert call("anna", "GET", f"/{base}/drafts")["drafts"] == []

    broken = {name: text for name, text in files.items() if name != ORDER}
    refused = call("anna", "POST", f"/{base}/import", {"files": broken, "save": True}, 400)
    assert refused["code"] == "knowledge_import_invalid"
    # An operator prepares the draft, an administrator publishes it, and a viewer does neither.
    call("vera", "POST", f"/{base}/import", {"files": files}, 403)
    call("oleg", "POST", f"/{base}/import", {"files": files, "save": True}, 400)
    seen = {"files": files, "save": True, "seen": shown["seen"]}
    # Another folder with the same cards, and a page that does not say which one it checked.
    other = {**files, ORDER: files[ORDER].replace("title: Order\n", "title: Orders\n")}
    assert other != files
    old_page = {name: value for name, value in shown["seen"].items() if name != "folder"}
    for body, changed in (
        ({**seen, "files": other}, "folder"),
        ({**seen, "seen": old_page}, "cards"),
    ):
        refused = call("oleg", "POST", f"/{base}/import", body, 409)
        assert (refused["code"], refused["changed"]) == ("knowledge_import_changed", changed)
    draft = call("oleg", "POST", f"/{base}/import", seen)["draft_id"]
    assert call("oleg", "POST", f"/{base}/import", seen, 409)["code"] == "knowledge_import_changed"
    call("anna", "POST", f"/{base}/drafts/{draft}/publish", {"expected_revision": 1})

    system = call("vera", "GET", f"/{base}")["system"]
    assert system["manifest"]["environment"] == "production" and system["card_id"]
    exported = call("vera", "GET", f"/{base}/export?format=folder")
    assert exported.headers["content-type"] == "application/zip"
    assert 'filename="quillmere-shop.zip"' in exported.headers["content-disposition"]
    archive = base64.b64encode(exported.content).decode()
    again = call("anna", "POST", f"/{base}/import", {"archive": archive})
    assert {card["change"] for card in again["cards"]} == {"unchanged"} and not again["to_save"]


@pytest.mark.parametrize("caller", ["page", "assistant"])
def test_an_upload_for_administrators_closes_the_stored_file_or_is_refused(call, caller) -> None:
    base = call("anna", "POST", "", {"name": "Tools", "audience": "all_employees"})["id"]

    def upload(name: str, closed: bool, expect: int = 200) -> dict:
        if caller == "page":
            form = {
                "data": {"admins_only": str(closed).lower()},
                "files": {"file": ("prices.txt", b"Drill 12", "text/plain")},
            }
            return call(name, "POST", f"/{base}/files", None, expect, **form)
        body = {"filename": "prices.txt", "admins_only": closed}
        body["content_base64"] = base64.b64encode(b"Drill 12").decode()
        return call(name, "POST", f"/{base}/files/encoded", body, expect)

    stored = upload("anna", False)
    assert (stored["repeated"], stored["admins_only"]) == (False, False)
    refused = upload("oleg", True, 403)
    assert refused["code"] == "knowledge_file_close_forbidden"
    assert "“prices.txt”" in refused["error"]
    closed = upload("anna", True)
    assert (closed["file_id"], closed["closed_now"]) == (stored["file_id"], True)
    kept = upload("oleg", False)
    assert (kept["admins_only"], kept["closed_now"]) == (True, False)
    assert "Only administrators can open it" in kept["notice"]


def test_a_website_key_works_from_a_server_and_not_from_a_page(world, call) -> None:
    base = call("anna", "POST", "", {"name": "Goods", "audience": "all_employees"})["id"]
    call("anna", "POST", f"/{base}/publish", {"cards": [{"title": "Larch", "description": "A"}]})
    assert call("anna", "GET", "/sites") == {"sites": []}
    with world.session() as storage:
        storage.insert_site(person("anna").account_id, "vera", [base])
    key = person("vera").model_copy(
        update={"principal_type": "service_account", "auth_source": "machine"}
    )
    app = FastAPI()
    app.include_router(
        knowledge_base.create_api_knowledge_base_router(
            knowledge_store=lambda: None,
            identity_store=lambda: None,
            request_scope=lambda _request: key,
            service_error_response=lambda exc: JSONResponse(exc.payload, exc.status_code),
            api_error_response=lambda exc: JSONResponse({"error": str(exc)}, 500),
        )
    )
    site = TestClient(app)
    found = site.post("/api/knowledge-site/search", json={"query": "larch"}).json()["results"]
    where = {"base_id": base, "card_key": found[0]["card_key"]}
    assert site.get("/api/knowledge-site/structure").json()["bases"][0]["name"] == "Goods"
    like = site.post("/api/knowledge-site/similar", json=where).json()
    assert like == {"results": [], "semantic_search": "unavailable"}
    # What Node.js adds to a request of a server is not taken for a browser.
    card = site.get("/api/knowledge-site/card", params=where, headers={"Sec-Fetch-Mode": "cors"})
    assert card.json() == {**found[0], "related": []}
    for header in ({"Origin": "https://shop.example"}, {"Sec-Fetch-Site": "same-origin"}):
        refused = site.get("/api/knowledge-site/card", params=where, headers=header)
        assert refused.status_code == 403
        assert refused.json()["code"] == "knowledge_site_key_in_browser"


def test_every_change_of_a_publishers_base_is_refused_to_everyone(world, call) -> None:
    base = base_id_of(ACCOUNT, "acme.field-guide", "guide")
    snapshot, problems = base_snapshot("guide", base_files(), {})
    assert problems == []
    with world.session() as storage:
        install_bases(
            storage,
            Package(ACCOUNT, "acme.field-guide", "1.0.0", "Acme"),
            {"guide": snapshot},
        )
    card = f"/{base}/cards/{card_id_of(base, 'no-signal')}"
    mine = {"cards": [{"title": "Mine", "description": "Text"}]}
    for method, path, body in (
        ("POST", f"/{base}/drafts", mine),
        ("POST", f"/{base}/publish", mine),
        ("POST", f"/{base}/archive", {}),
        ("POST", f"/{base}/types", {"name": "Mine"}),
        ("POST", f"{card}/unpublish", None),
        ("POST", f"{card}/restore", {"revision": 1}),
        ("DELETE", f"{card}?revision=1", None),
        ("DELETE", f"/{base}", None),
        ("PUT", f"/{base}/workflow-access", {"read": True, "update": True}),
        ("PATCH", f"/{base}", {"workflow_access": {"read": True, "update": True}}),
    ):
        assert call("anna", method, path, body, 403)["code"] == "knowledge_base_read_only"
    assert call("anna", "GET", f"/{base}/cards")["total"] == 2
    assert call("anna", "GET", f"/{base}")["publisher"] == "Acme"
    # Who reads it stays the choice of the administrator.
    call("anna", "PATCH", f"/{base}", {"audience": "all_employees"})
    assert call("vera", "GET", card)["applies_to"] == "Field kit 2"
    assert call("anna", "GET", "/templates") == {"templates": []}
    call("oleg", "GET", "/templates", expect=403)


def test_taxonomy_scope_is_explicit_and_editable_from_either_side(call):
    base = call("anna", "POST", "", {"name": "Travel", "audience": "all_employees"})["id"]
    url = f"/{base}/taxonomy"
    types = f"/{base}/types"
    create = {"kind": "group", "name": "Places", "revision": 0}
    assert call("anna", "PATCH", url, create, 400)["code"] == "knowledge_taxonomy_invalid"
    group = call("anna", "PATCH", url, {**create, "all_types": True})["groups"][-1]
    assert group["type_ids"] == []
    hotel = call("anna", "POST", types, {"name": "Hotel"})
    edit = {**create, "group_id": group["id"], "revision": 1, "type_ids": [hotel["id"]]}
    call("anna", "PATCH", url, {**edit, "all_types": True}, 400)
    call("anna", "PATCH", url, edit)
    tour = call(
        "anna", "POST", types, {"name": "Tour", "taxonomies": {"ids": [group["id"]], "revision": 2}}
    )
    assert call("anna", "GET", "/structure")["bases"][0]["taxonomy"]["groups"][-1]["type_ids"] == [
        hotel["id"],
        tour["id"],
    ]
    call(
        "anna",
        "PATCH",
        f"{types}/{tour['id']}",
        {"revision": tour["revision"], "taxonomies": {"ids": [], "revision": 3}},
    )
    assert call("anna", "GET", f"/{base}")["taxonomy"]["groups"][-1]["type_ids"] == [hotel["id"]]


def test_first_type_can_take_an_explicitly_selected_shared_taxonomy(call):
    base = call("anna", "POST", "", {"name": "Services", "audience": "all_employees"})["id"]
    url = f"/{base}/taxonomy"
    types = f"/{base}/types"

    def change(rev, name, **options):
        return call(
            "anna", "PATCH", url, {"kind": "group", "name": name, "revision": rev, **options}
        )

    tree = change(0, "Service categories", all_types=True)["groups"][-1]
    change(1, "Local", kind="category", group_id=tree["id"])
    change(2, "Shared", all_types=True)
    choice = {"revision": 3, "ids": [tree["id"]]}
    for invalid in [
        choice,
        {**choice, "restrict_ids": ["other"]},
        {**choice, "restrict_ids": "bad"},
    ]:
        call("anna", "POST", types, {"name": "Service", "taxonomies": invalid}, 400)
    assert call("anna", "GET", f"/{base}")["types"] == []
    a = call(
        "anna",
        "POST",
        types,
        {"name": "Service", "taxonomies": {**choice, "restrict_ids": choice["ids"]}},
    )
    restricted, shared = call("anna", "GET", f"/{base}")["taxonomy"]["groups"][-2:]
    assert restricted["type_ids"] == [a["id"]] and restricted["terms"] == ["Local"]
    assert shared["type_ids"] == []
    b = call("anna", "POST", types, {"name": "Tour"})
    change(4, "Service categories", group_id=tree["id"], type_ids=[a["id"], b["id"]])
    call(
        "anna",
        "PATCH",
        f"{types}/{a['id']}",
        {"revision": a["revision"], "taxonomies": {"revision": 5, "ids": []}},
    )
    assert call("anna", "GET", f"/{base}")["taxonomy"]["groups"][-2]["type_ids"] == [b["id"]]
