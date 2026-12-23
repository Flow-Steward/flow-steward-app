"""Files that arrive for a base: by a one-time address, from ChatGPT, or from the page."""

from __future__ import annotations

import io
import json
from dataclasses import replace

import pytest

from core.application.knowledge_base import uploads
from core.application.knowledge_base.bases import create_base
from core.application.management.errors import (
    ServiceConflictError,
    ServiceForbiddenError,
    ServiceNotFoundError,
    ServiceValidationError,
)
from tests.unit.knowledge_base.knowledge_world import World, person

ADMIN, OPERATOR, OTHER, VIEWER = (person(name) for name in ("anna", "oleg", "olga", "vera"))
CARDS = uploads.Upload(uploads.Purpose.CARDS)
CARD = json.dumps({"card_key": "pets", "title": "Pets", "description": "Dogs are welcome."})
ADDRESS = "https://files.oaiusercontent.com/file-1?sig=x"


@pytest.fixture
def world() -> World:
    return World()


@pytest.fixture
def base(world) -> str:
    raw = {"name": "Goods", "language": "en", "audience": "all_employees"}
    return create_base(world.session, ADMIN, raw)["id"]


def token_of(link: dict) -> str:
    return link["path"].removeprefix(uploads.PATH)


def test_a_link_takes_one_file_once_for_whoever_asked(world, base) -> None:
    link = uploads.create_link(world.session, OPERATOR, base, CARDS)
    token = token_of(link)
    assert token not in world.text_everywhere(), "only a hash is stored"
    opened = uploads.open_link(world.session, token)
    assert (opened.base_id, opened.upload) == (base, CARDS)
    assert opened.scope == OPERATOR
    made = uploads.receive(world.session, opened.scope, None, base, opened.upload, CARD.encode())
    assert made["cards"]["new"] == 1 and made["status"] == "open"
    with pytest.raises(ServiceNotFoundError):
        uploads.open_link(world.session, token)


def test_a_link_is_given_only_for_what_the_caller_may_do(world, base) -> None:
    with pytest.raises(ServiceForbiddenError):
        uploads.create_link(world.session, VIEWER, base, CARDS)
    made = uploads.receive(world.session, OPERATOR, None, base, CARDS, CARD.encode())
    theirs = uploads.Upload(uploads.Purpose.CARDS, draft_id=made["draft_id"])
    with pytest.raises(ServiceNotFoundError):
        uploads.create_link(world.session, OTHER, base, theirs)
    # An address for a version nobody looked at is not given, and one that waits gets old.
    with pytest.raises(ServiceValidationError):
        uploads.create_link(world.session, OPERATOR, base, theirs)
    seen = replace(theirs, expected_revision=1)
    token = token_of(uploads.create_link(world.session, OPERATOR, base, seen))
    more = json.dumps({"card_key": "cars", "title": "Cars", "description": "Outside"})
    uploads.receive(world.session, OPERATOR, None, base, seen, more.encode())
    opened = uploads.open_link(world.session, token)
    with pytest.raises(ServiceConflictError):
        uploads.receive(world.session, opened.scope, None, base, opened.upload, CARD.encode())
    with pytest.raises(ServiceConflictError):
        uploads.create_link(world.session, OPERATOR, base, seen)
    with pytest.raises(ServiceValidationError):
        uploads.create_link(world.session, OPERATOR, base, uploads.Upload(uploads.Purpose.ORIGINAL))


def test_the_file_of_a_conversation_is_read_from_chatgpt_only(world, base, monkeypatch) -> None:
    asked = []

    def opened(request, **_options):
        asked.append(request.full_url)
        return io.BytesIO(CARD.encode())

    monkeypatch.setattr(uploads.url_safety, "open_pinned_url", opened)
    made = uploads.receive_remote(world.session, OPERATOR, None, base, CARDS, ADDRESS)
    assert made["cards"]["new"] == 1 and asked == [ADDRESS]
    for wrong in (
        "http://files.oaiusercontent.com/a",
        "https://oaiusercontent.com.example.org/a",
        "https://127.0.0.1/a",
        "https://files.oaiusercontent.com:8443/a",
        "file:///etc/passwd",
    ):
        with pytest.raises(ServiceValidationError):
            uploads.receive_remote(world.session, OPERATOR, None, base, CARDS, wrong)
    assert len(asked) == 1


def test_a_remote_file_is_read_no_further_than_the_limit(monkeypatch) -> None:
    monkeypatch.setattr(
        uploads.url_safety, "open_pinned_url", lambda *_a, **_k: io.BytesIO(b"x" * 100)
    )
    assert len(uploads.fetch_remote(ADDRESS, 100)) == 100
    with pytest.raises(ServiceValidationError):
        uploads.fetch_remote(ADDRESS, 99)
