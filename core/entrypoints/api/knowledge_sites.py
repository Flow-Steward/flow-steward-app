"""Company knowledge for a website or an app, and its keys (ADR 0086). The rules live in
core.application.knowledge_base.site_access."""

from __future__ import annotations

from collections.abc import Callable
from typing import Annotated, Any

from fastapi import APIRouter, Query, Request
from pydantic import BaseModel, ConfigDict, Field

from core.application.knowledge_base import site_access
from core.application.knowledge_base.search import DEFAULT_RESULTS
from core.application.management.errors import ServiceForbiddenError

_SITE = "/api/knowledge-site"
#: Browsers add one of these to a script's request, and servers do not.
_BROWSER_HEADERS = ("origin", "sec-fetch-site")


class SiteRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(max_length=500)
    base_ids: list[str] = Field(max_length=100)


class SiteSearchRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    query: str = Field(max_length=2000)
    base_ids: list[str] = Field(default_factory=list, max_length=50)
    type: str = Field(default="", max_length=200)
    category: str = Field(default="", max_length=200)
    tags: list[str] = Field(default_factory=list, max_length=50)
    fields: dict[str, Any] = Field(default_factory=dict, max_length=100)
    limit: int = DEFAULT_RESULTS


def _refuse_browsers(request: Request) -> None:
    """A key in a page can be read by every visitor, so it must not work from there."""
    if any(request.headers.get(name) for name in _BROWSER_HEADERS):
        message = (
            "This request came from a browser. Every visitor can read a key that is in a page. "
            "Keep it on your website's server and send the request from there"
        )
        raise ServiceForbiddenError(
            message, payload={"error": message, "code": "knowledge_site_key_in_browser"}
        )


def register_knowledge_site_routes(
    router: APIRouter,
    *,
    keys: str,
    accounts: Callable[[], Any],
    embed: Any,
    answer: Callable[..., Any],
) -> None:
    @router.get(keys)
    async def list_sites(request: Request):
        return await answer(
            request, lambda session, scope: {"sites": site_access.list_sites(session, scope)}
        )

    @router.post(keys)
    async def create_site(request: Request, body: SiteRequest):
        return await answer(
            request,
            lambda session, scope: site_access.create_site(
                session, scope, accounts(), body.model_dump()
            ),
        )

    @router.delete(keys + "/{site_id}")
    async def delete_site(request: Request, site_id: str):
        return await answer(request, site_access.delete_site, site_id)

    @router.post(_SITE + "/search")
    async def search(request: Request, body: SiteSearchRequest):
        def found(session, scope):
            _refuse_browsers(request)
            return site_access.site_search(
                session,
                scope,
                body.query,
                embed=embed,
                base_ids=body.base_ids,
                filters={
                    "entity_type": body.type,
                    "category": body.category,
                    "tag": body.tags,
                    "fields": body.fields,
                },
                limit=body.limit,
            )

        return await answer(request, found)

    @router.get(_SITE + "/card")
    async def card(
        request: Request,
        base_id: str,
        card_id: str = "",
        card_key: Annotated[str, Query(max_length=200)] = "",
    ):
        def found(session, scope):
            _refuse_browsers(request)
            return site_access.site_card(session, scope, base_id, card_id=card_id, key=card_key)

        return await answer(request, found)


__all__ = ["register_knowledge_site_routes"]
