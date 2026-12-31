"""Company knowledge bases (ADR 0086). The rules live in core.application.knowledge_base."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from dataclasses import asdict
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Query, Request, Response
from fastapi.encoders import jsonable_encoder
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field

from core.application.knowledge_base import (
    bases,
    computed_relations,
    draft_parts,
    draft_saving,
    drafts,
    export,
    feedback,
    following,
    package_templates,
    proposal_review,
    publication,
    queries,
    relation_kinds,
    removal,
    run_cards,
    system_import,
    taxonomy,
    types,
    work_list,
    workflow_access,
)
from core.application.knowledge_base.draft_saving import MAX_CARDS_PER_DRAFT
from core.application.knowledge_base.postgres import postgres_session
from core.application.knowledge_base.schema import FIELD_PREFIX
from core.application.knowledge_base.search import DEFAULT_RESULTS, search
from core.application.knowledge_base.semantic import SemanticIndex
from core.application.knowledge_base.similar import similar_cards
from core.application.management import ServiceError
from core.entrypoints.api.knowledge_files import register_knowledge_file_routes
from core.entrypoints.api.knowledge_sites import register_knowledge_site_routes
from core.entrypoints.api.knowledge_uploads import register_knowledge_upload_routes

_ROOT = "/api/knowledge-bases"
_KINDS = _ROOT + "/relation-kinds"
_SITES = _ROOT + "/sites"
_BASE = _ROOT + "/{base_id}"
_CARD = _BASE + "/cards/{card_id}"
_DRAFT = _BASE + "/drafts/{draft_id}"


class _Body(BaseModel):
    model_config = ConfigDict(extra="forbid")


class LinkedToRequest(_Body):
    card_id: str = Field(max_length=200)
    #: One kind of link for every step, or one for each; without any, all kinds.
    kinds: list[str] = Field(default_factory=list, max_length=2)
    hops: int = 1


class SearchRequest(_Body):
    query: str = Field(default="", max_length=2000)
    #: The ID of a card: the cards most like it, instead of the answers to a question.
    similar_to: str = Field(default="", max_length=200)
    base_ids: list[str] = Field(default_factory=list, max_length=50)
    #: Only the bases of the company, of the project's workspace and of the project.
    project_id: str = Field(default="", max_length=200)
    #: The same filters as in a list; empty ones do not narrow.
    entity_type: str = Field(default="", max_length=200)
    category: str = Field(default="", max_length=200)
    tags: list[str] = Field(default_factory=list, max_length=50)
    fields: dict[str, Any] = Field(default_factory=dict, max_length=100)
    linked_to: LinkedToRequest | None = None
    limit: int = DEFAULT_RESULTS
    #: The question asks for figures or an action, and no workflow gives them.
    no_workflow: bool = False


class CardsRequest(_Body):
    """Cards as the author wrote them; the service checks every field."""

    cards: list[dict[str, Any]] = Field(max_length=500)
    draft_id: str | None = None
    expected_revision: int | None = None


class DraftRequest(CardsRequest):
    #: What the author proposes to add with the cards, such as a new kind of link.
    proposals: dict[str, Any] | None = None


class SeenDraft(_Body):
    draft_id: str = Field(max_length=200)
    revision: int
    status: str = Field(max_length=20)


class SeenImport(_Body):
    #: The unfinished import that the new draft would replace, or that there was none.
    draft: SeenDraft | Literal["none"]
    changes: str = Field(max_length=200)
    #: What stood in the folder. A page from before the upgrade does not send it, and has
    #: to check the folder again.
    folder: str = Field(default="", max_length=200)


class ImportRequest(_Body):
    """The folder of a system description: its text files by path, or a ZIP file."""

    files: dict[str, str] = Field(default_factory=dict, max_length=2000)
    #: Base64.
    archive: str = Field(default="", max_length=28_000_000)
    save: bool = False
    #: ``seen`` of the check before, as it was answered. Saving needs it.
    seen: SeenImport | None = None


class DraftRevisionRequest(_Body):
    #: The version of the draft the person looked at, so that nobody decides about
    #: cards that somebody else saved into it meanwhile.
    expected_revision: int


class SubmitRequest(DraftRevisionRequest):
    #: Only these cards; the others stay with their author. Without it, all of them.
    card_ids: list[str] | None = Field(default=None, min_length=1, max_length=MAX_CARDS_PER_DRAFT)


class PublishRequest(_Body):
    expected_revision: int
    #: A person says that a file older than the published cards is right.
    older_confirmed: bool = False
    #: Only these cards; the others stay in the draft. Without it, all of them.
    card_ids: list[str] | None = Field(default=None, min_length=1, max_length=MAX_CARDS_PER_DRAFT)


class ReturnRequest(DraftRevisionRequest):
    comment: str = ""


class DecisionRequest(DraftRevisionRequest):
    #: An existing kind or type to use instead of the proposed one; empty confirms the proposal.
    replace_with: str = Field(default="", max_length=200)


class RemoveCardsRequest(DraftRevisionRequest):
    card_ids: list[str] = Field(min_length=1, max_length=MAX_CARDS_PER_DRAFT)


class ComputedLinksRequest(_Body):
    """Links that an assistant counted; they wait for an administrator."""

    #: Rows with from, to, strength and cases; the service checks every one.
    links: list[dict[str, Any]] = Field(max_length=computed_relations.MAX_SENT)
    kind: str = Field(max_length=200)
    #: The base of the other card; empty for the same one.
    to_base_id: str = Field(default="", max_length=200)
    note: str = Field(default="", max_length=computed_relations.MAX_NOTE)


class ReportRequest(_Body):
    message: str = ""


class RestoreRequest(_Body):
    revision: int | None = None


class ArchiveRequest(_Body):
    archived: bool = True


class DismissQuestions(_Body):
    ids: list[Annotated[str, Field(min_length=1, max_length=128)]] = Field(
        min_length=1, max_length=200
    )


class TaxonomyRequest(_Body):
    revision: int = Field(ge=0)
    kind: Literal["category", "tag", "group"]
    operation: Literal["save", "delete"] = "save"
    target_group_id: str = Field(default="", max_length=64)
    name: str = Field(max_length=200)
    old: str = Field(default="", max_length=200)
    group_id: str = Field(default="", max_length=64)
    type_ids: list[str] = Field(default_factory=list, max_length=100)
    #: Every card of this base; types of other bases can be named beside it.
    all_types: bool = Field(default=False, strict=True)
    #: Every card of every base.
    all_bases: bool = Field(default=False, strict=True)


class WorkflowAccessRequest(_Body):
    read: bool
    update: bool
    #: People and assistants cannot change the cards. Left out, it stays as it is.
    only: bool | None = None


class TransferRequest(_Body):
    from_user_id: str | None = None
    to_user_id: str


def create_api_knowledge_base_router(
    *,
    knowledge_store: Callable[[], Any],
    identity_store: Callable[[], Any],
    request_scope: Callable[..., Any],
    service_error_response: Callable[..., JSONResponse],
    api_error_response: Callable[..., JSONResponse],
    artifact_plane: Any = None,
) -> APIRouter:
    router = APIRouter(tags=["api-knowledge-bases"])
    session = postgres_session(knowledge_store)
    semantic = SemanticIndex(knowledge_store)

    async def answer(request: Request, action: Callable[..., Any], *args: Any, **kwargs: Any):
        try:
            result = await asyncio.to_thread(
                action, session, request_scope(request), *args, **kwargs
            )
        except ServiceError as exc:
            return service_error_response(exc)
        except Exception as exc:
            return api_error_response(exc)
        if isinstance(result, Response):
            return result
        return JSONResponse(jsonable_encoder(result), headers={"Cache-Control": "no-store"})

    register_knowledge_site_routes(
        router, keys=_SITES, accounts=identity_store, embed=semantic.query, answer=answer
    )

    # -- the collection ----------------------------------------------------------------

    @router.get(_ROOT)
    async def list_bases(request: Request, archived: bool = False, project_id: str = ""):
        def load(session, scope):
            state = feedback.search_state(session, scope, semantic)
            manager = state["can_manage"]
            return {
                "bases": bases.list_bases(
                    session, scope, archived=archived, project_id=project_id or None
                ),
                "people": bases.list_people(session, scope) if manager else [],
                "places": bases.list_places(session, scope)
                if manager
                else {"workspace": [], "project": []},
                "search": state,
            }

        return await answer(request, load)

    @router.post(_ROOT)
    async def create_base(request: Request, body: dict[str, Any]):
        return await answer(request, bases.create_base, body)

    @router.get(_ROOT + "/templates")
    async def list_templates(request: Request):
        return await answer(
            request,
            lambda session, scope: {"templates": package_templates.list_templates(session, scope)},
        )

    @router.post(_ROOT + "/search")
    async def search_bases(request: Request, body: SearchRequest):
        filters = {
            "entity_type": body.entity_type,
            "category": body.category,
            "tag": body.tags,
            "fields": body.fields,
        }
        if body.similar_to:
            return await answer(
                request,
                similar_cards,
                body.similar_to,
                base_ids=body.base_ids,
                project_id=body.project_id,
                filters=filters,
                limit=body.limit,
            )
        return await answer(
            request,
            search,
            body.query,
            embed=semantic.query,
            base_ids=body.base_ids or None,
            project_id=body.project_id,
            filters=filters,
            linked_to=body.linked_to.model_dump() if body.linked_to else None,
            limit=body.limit,
            no_workflow=body.no_workflow,
        )

    @router.get(_ROOT + "/about-workflow")
    async def about_workflow(request: Request, workflow_id: str):
        return await answer(request, queries.cards_about_workflow, workflow_id)

    @router.get(_ROOT + "/structure")
    async def structures(request: Request):
        return await answer(request, queries.list_structures)

    @router.get(_ROOT + "/queue-counts")
    async def queue_counts(request: Request):
        return await answer(request, feedback.queue_counts)

    @router.get(_ROOT + "/review")
    async def review(request: Request):
        return await answer(request, feedback.review)

    @router.get(_ROOT + "/unanswered")
    async def unanswered(
        request: Request,
        page: int = Query(1, ge=1, le=2147483647),
        per_page: int = Query(20, ge=1, le=200),
        search: str = Query("", max_length=500),
        frequency: Literal["", "once", "repeated"] = "",
    ):
        return await answer(
            request,
            feedback.unanswered,
            page=page,
            per_page=per_page,
            search=search,
            frequency=frequency,
        )

    @router.post(_ROOT + "/unanswered/dismiss")
    async def dismiss_questions(request: Request, body: DismissQuestions):
        return await answer(request, feedback.dismiss_questions, body.ids)

    @router.delete(_ROOT + "/unanswered/{question_id}")
    async def forget_unanswered(request: Request, question_id: str):
        return await answer(request, feedback.forget_unanswered, question_id)

    # -- kinds of links ------------------------------------------------------------------

    @router.get(_KINDS)
    async def list_relation_kinds(request: Request):
        return await answer(request, computed_relations.kinds_with_computed)

    @router.post(_KINDS)
    async def create_relation_kind(request: Request, body: dict[str, Any]):
        return await answer(request, relation_kinds.create_kind, body)

    @router.patch(_KINDS + "/{kind_id}")
    async def update_relation_kind(request: Request, kind_id: str, body: dict[str, Any]):
        return await answer(request, relation_kinds.update_kind, kind_id, body)

    @router.delete(_KINDS + "/{kind_id}")
    async def delete_relation_kind(request: Request, kind_id: str):
        return await answer(request, relation_kinds.delete_kind, kind_id)

    @router.post(_ROOT + "/computed-links/{set_id}/confirm")
    async def confirm_computed_links(request: Request, set_id: str):
        return await answer(request, computed_relations.confirm_links, set_id)

    @router.delete(_ROOT + "/computed-links/{set_id}")
    async def delete_computed_links(request: Request, set_id: str):
        return await answer(request, computed_relations.delete_links, set_id)

    # -- one base ----------------------------------------------------------------------

    @router.get(_BASE)
    async def get_base(request: Request, base_id: str):
        return await answer(request, queries.describe_base, base_id)

    @router.patch(_BASE + "/taxonomy")
    async def change_taxonomy(request: Request, base_id: str, body: TaxonomyRequest):
        return await answer(request, taxonomy.change_taxonomy, base_id, **body.model_dump())

    @router.get(_BASE + "/tags")
    async def find_tags(request: Request, base_id: str, text: str = Query("", max_length=100)):
        return await answer(request, queries.find_tags, base_id, text)

    @router.patch(_BASE)
    async def update_base(request: Request, base_id: str, body: dict[str, Any]):
        return await answer(request, workflow_access.save_settings, base_id, body)

    @router.get(_BASE + "/workflow-access")
    async def workflow_access_of(request: Request, base_id: str):
        return await answer(request, workflow_access.workflow_access, base_id)

    @router.put(_BASE + "/workflow-access")
    async def change_workflow_access(request: Request, base_id: str, body: WorkflowAccessRequest):
        return await answer(
            request, workflow_access.change_workflow_access, base_id, **body.model_dump()
        )

    @router.post(_BASE + "/computed-links")
    async def propose_computed_links(request: Request, base_id: str, body: ComputedLinksRequest):
        return await answer(request, computed_relations.propose_links, base_id, **body.model_dump())

    @router.delete(_BASE)
    async def delete_base(request: Request, base_id: str):
        return await answer(request, removal.trash_base, base_id)

    @router.post(_BASE + "/archive")
    async def archive_base(request: Request, base_id: str, body: ArchiveRequest):
        return await answer(request, removal.archive_base, base_id, archived=body.archived)

    @router.post(_BASE + "/transfer")
    async def transfer_cards(request: Request, base_id: str, body: TransferRequest):
        def transfer(session, scope):
            moved = bases.transfer_cards(session, scope, base_id, **body.model_dump())
            return {"transferred": moved}

        return await answer(request, transfer)

    @router.get(_BASE + "/export")
    async def export_base(request: Request, base_id: str, format: str = "csv"):
        def download(session, scope):
            name, media_type, content = export.export_base(session, scope, base_id, format)
            headers = {
                "Content-Disposition": f'attachment; filename="{name}"',
                "Cache-Control": "no-store",
            }
            return Response(content, media_type=media_type, headers=headers)

        return await answer(request, download)

    @router.post(_BASE + "/import")
    async def import_system(request: Request, base_id: str, body: ImportRequest):
        """What a folder would change; with ``save`` it becomes a draft."""
        return await answer(request, system_import.import_system, base_id, **body.model_dump())

    # -- types of cards ------------------------------------------------------------------

    @router.post(_BASE + "/types")
    async def create_type(request: Request, base_id: str, body: dict[str, Any]):
        return await answer(request, types.create_type, base_id, body)

    @router.patch(_BASE + "/types/{type_id}")
    async def update_type(request: Request, base_id: str, type_id: str, body: dict[str, Any]):
        return await answer(request, types.update_type, base_id, type_id, body)

    @router.delete(_BASE + "/types/{type_id}")
    async def delete_type(request: Request, base_id: str, type_id: str):
        return await answer(request, types.delete_type, base_id, type_id)

    @router.get(_BASE + "/link-targets")
    async def link_targets(request: Request, base_id: str, kind: str = "", text: str = ""):
        return await answer(request, following.link_targets, base_id, kind, text[:300])

    # -- cards -------------------------------------------------------------------------

    @router.get(_BASE + "/cards")
    async def list_cards(
        request: Request,
        base_id: str,
        category: str = "",
        tag: Annotated[list[str] | None, Query()] = None,
        entity_type: str = "",
        owner: str = "",
        text: str = "",
        review: str = "",
        linked_to: str = "",
        link_kind: Annotated[list[str] | None, Query()] = None,
        link_hops: int = 1,
        sort: str = "",
        cursor: str = "",
        page: int = Query(0, ge=0, le=1_000_000),
        limit: int = queries.DEFAULT_PAGE,
        withdrawn: bool = False,
        state: str = "",
        upload: str = "",
        select: bool = False,
    ):
        """The published cards. With ``state`` those that wait in drafts are among them, and
        ``select`` names all that wait, for a person who selects them at once."""
        if withdrawn:
            return await answer(
                request,
                lambda session, scope: {"cards": queries.list_withdrawn(session, scope, base_id)},
            )
        filters = {
            "category": category,
            "tag": tag or [],
            "entity_type": entity_type,
            # The fields of the type, as in ``f.city=Rome``; a repeated one is a choice.
            "fields": {
                name.removeprefix(FIELD_PREFIX): values if len(values) > 1 else values[0]
                for name in request.query_params
                if name.startswith(FIELD_PREFIX) and (values := request.query_params.getlist(name))
            },
            "owner_user_id": owner,
            "text": text,
            "review": review,
        }
        start = {"card_id": linked_to, "kinds": link_kind, "hops": link_hops} if linked_to else None
        if state:
            wanted = {"state": state, "upload": upload, "filters": filters, "linked_to": start}
            if select:
                return await answer(request, work_list.waiting_cards, base_id, **wanted)
            return await answer(
                request,
                work_list.list_with_drafts,
                base_id,
                sort=sort,
                page=page,
                limit=limit,
                **wanted,
            )
        return await answer(
            request,
            queries.list_records,
            base_id,
            filters=filters,
            linked_to=start,
            sort=sort,
            cursor=cursor or None,
            page=page,
            limit=limit,
        )

    @router.get(_CARD)
    async def get_card(request: Request, base_id: str, card_id: str, revision: int | None = None):
        return await answer(request, queries.get_card, base_id, card_id, revision=revision)

    @router.get(_CARD + "/revisions")
    async def card_history(request: Request, base_id: str, card_id: str):
        return await answer(request, queries.card_history, base_id, card_id)

    @router.get(_CARD + "/runs")
    async def runs_of_card(request: Request, base_id: str, card_id: str):
        return await answer(request, run_cards.runs_of_card, base_id, card_id)

    @router.post(_CARD + "/report")
    async def report_card(request: Request, base_id: str, card_id: str, body: ReportRequest):
        return await answer(request, feedback.report_card, base_id, card_id, body.message)

    @router.delete(_CARD + "/report")
    async def resolve_reports(
        request: Request, base_id: str, card_id: str, report: Annotated[list[str], Query()]
    ):
        return await answer(request, feedback.resolve_reports, base_id, card_id, report)

    @router.post(_CARD + "/unpublish")
    async def unpublish_card(request: Request, base_id: str, card_id: str):
        return await answer(request, publication.unpublish, base_id, card_id)

    @router.post(_CARD + "/restore")
    async def restore_card(request: Request, base_id: str, card_id: str, body: RestoreRequest):
        return await answer(request, publication.restore, base_id, card_id, body.revision)

    @router.delete(_CARD)
    async def delete_card(
        request: Request, base_id: str, card_id: str, revision: int, with_files: bool = False
    ):
        """To the trash. ``revision`` is the last one the person saw."""
        return await answer(
            request,
            removal.trash_card,
            base_id,
            card_id,
            with_files=with_files,
            expected_revision=revision,
        )

    @router.get(_CARD + "/files")
    async def files_of_card(request: Request, base_id: str, card_id: str):
        return await answer(
            request,
            lambda session, scope: {"files": removal.card_files(session, scope, base_id, card_id)},
        )

    register_knowledge_file_routes(
        router,
        root=_BASE + "/files",
        session=session,
        plane=artifact_plane,
        answer=answer,
        request_scope=request_scope,
        service_error_response=service_error_response,
        api_error_response=api_error_response,
    )

    register_knowledge_upload_routes(
        router,
        base=_BASE,
        session=session,
        plane=artifact_plane,
        answer=answer,
        service_error_response=service_error_response,
        api_error_response=api_error_response,
    )

    # -- drafts and publication --------------------------------------------------------

    @router.post(_BASE + "/publish")
    async def publish_cards(request: Request, base_id: str, body: CardsRequest):
        return await answer(
            request,
            lambda session, scope: asdict(
                publication.publish_cards(
                    session,
                    scope,
                    base_id,
                    body.cards,
                    draft_id=body.draft_id,
                    expected_revision=body.expected_revision,
                )
            ),
        )

    @router.get(_BASE + "/drafts")
    async def list_drafts(request: Request, base_id: str):
        return await answer(
            request,
            lambda session, scope: {"drafts": drafts.list_drafts(session, scope, base_id)},
        )

    @router.post(_BASE + "/drafts")
    async def save_draft(request: Request, base_id: str, body: DraftRequest):
        return await answer(
            request,
            lambda session, scope: asdict(
                draft_saving.save_draft(
                    session,
                    scope,
                    base_id,
                    body.cards,
                    draft_id=body.draft_id,
                    expected_revision=body.expected_revision,
                    idempotency_key=request.headers.get("Idempotency-Key", "")[:200] or None,
                    proposals=body.proposals,
                )
            ),
        )

    @router.get(_DRAFT)
    async def get_draft(
        request: Request,
        base_id: str,
        draft_id: str,
        after: int = 0,
        limit: int = drafts.DRAFT_PAGE,
        card: str = "",
    ):
        return await answer(
            request, drafts.get_draft, base_id, draft_id, after=after, limit=limit, card_id=card
        )

    @router.post(_DRAFT + "/submit")
    async def submit_draft(request: Request, base_id: str, draft_id: str, body: SubmitRequest):
        if body.card_ids:
            return await answer(
                request,
                draft_parts.submit_cards,
                base_id,
                draft_id,
                body.card_ids,
                expected_revision=body.expected_revision,
            )
        return await answer(
            request,
            drafts.submit_draft,
            base_id,
            draft_id,
            expected_revision=body.expected_revision,
        )

    @router.post(_DRAFT + "/discard")
    async def discard_draft(
        request: Request, base_id: str, draft_id: str, body: DraftRevisionRequest
    ):
        return await answer(
            request,
            drafts.discard_draft,
            base_id,
            draft_id,
            expected_revision=body.expected_revision,
        )

    @router.post(_DRAFT + "/remove-cards")
    async def remove_cards(request: Request, base_id: str, draft_id: str, body: RemoveCardsRequest):
        return await answer(
            request,
            drafts.remove_from_draft,
            base_id,
            draft_id,
            body.card_ids,
            expected_revision=body.expected_revision,
        )

    @router.post(_DRAFT + "/relation-kinds/{kind_id}")
    async def decide_kind(
        request: Request, base_id: str, draft_id: str, kind_id: str, body: DecisionRequest
    ):
        return await answer(
            request,
            proposal_review.decide_kind,
            base_id,
            draft_id,
            kind_id,
            replace_with=body.replace_with,
            expected_revision=body.expected_revision,
        )

    @router.post(_DRAFT + "/types/{type_id}")
    async def decide_type(
        request: Request, base_id: str, draft_id: str, type_id: str, body: DecisionRequest
    ):
        return await answer(
            request,
            proposal_review.decide_type,
            base_id,
            draft_id,
            type_id,
            replace_with=body.replace_with,
            expected_revision=body.expected_revision,
        )

    @router.post(_DRAFT + "/return")
    async def return_draft(request: Request, base_id: str, draft_id: str, body: ReturnRequest):
        return await answer(
            request,
            drafts.return_draft,
            base_id,
            draft_id,
            comment=body.comment,
            expected_revision=body.expected_revision,
        )

    @router.post(_DRAFT + "/publish")
    async def publish_draft(request: Request, base_id: str, draft_id: str, body: PublishRequest):
        return await answer(
            request,
            lambda session, scope: asdict(
                publication.publish(
                    session,
                    scope,
                    base_id,
                    draft_id,
                    body.expected_revision,
                    older_confirmed=body.older_confirmed,
                    card_ids=body.card_ids,
                )
            ),
        )

    return router


__all__ = ["create_api_knowledge_base_router"]
