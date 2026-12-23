"""The companies a listed person has, as the viewing administrator may see them.

Users & access shows, per person, the companies they belong to with their role in
each, one company per line. The list stays on the people of the acting company;
this only adds the ``companies`` of each person, read from the memberships the list
already loaded (no request per person).

Which companies are shown (ADR 0085, C3, and its 2026-12-23 amendment):

- an installation administrator (an administrator acting in the installation
  account, in an interactive local session) sees every active company of the person:
  the installation administrator already reaches every company on the person's
  access page and on Companies;
- any other administrator sees only the companies they administer themselves; a
  membership in a company they cannot manage is never revealed.

The acting company comes first. A company where the person holds no role (a kept
membership without a role) is shown only when it is the acting company.

Each line carries the system role and, when a platform module names the person's
role there (the ``account_role_labels`` resolver of the account menu), that label.
The resolver is asked once for the whole page: through its ``for_users`` form when
it has one, else once per person.
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Iterable, Mapping
from typing import Any

_logger = logging.getLogger(__name__)

#: The longest module role label accepted, as in the account menu.
ROLE_LABEL_MAX_LENGTH = 80


def _text(value: Any) -> str:
    return str(value or "").strip()


def _valid_label(value: Any) -> str:
    if (
        not isinstance(value, str)
        or not value.strip()
        or len(value) > ROLE_LABEL_MAX_LENGTH
        or not value.isprintable()
    ):
        return ""
    return value.strip()


def visible_companies(
    memberships: Iterable[Any],
    *,
    visible_account_ids: Iterable[str] | None,
    acting_account_id: str,
) -> list[dict[str, Any]]:
    """The person's companies the viewer may see, acting company first.

    ``visible_account_ids`` ``None`` means every company of the person (the
    installation administrator); otherwise only those accounts are shown.
    """
    visible = None if visible_account_ids is None else {_text(item) for item in visible_account_ids}
    acting = _text(acting_account_id)
    seen: set[str] = set()
    companies: list[dict[str, Any]] = []
    for membership in memberships or ():
        if not isinstance(membership, Mapping):
            continue
        account = _text(membership.get("account_id"))
        if not account or account in seen:
            continue
        if visible is not None and account not in visible:
            continue
        role = _text(membership.get("role"))
        if account != acting and (membership.get("is_active") is False or not role):
            continue
        seen.add(account)
        companies.append(
            {
                "account_id": account,
                "name": _text(membership.get("display_name")) or account,
                "role": role,
                "is_owner": bool(membership.get("is_owner")),
            }
        )
    companies.sort(key=lambda item: (item["account_id"] != acting, item["name"].casefold()))
    return companies


def _labels_of(answer: Any, known: set[str]) -> dict[str, str]:
    if not isinstance(answer, Mapping):
        return {}
    labels: dict[str, str] = {}
    for account, value in answer.items():
        label = _valid_label(value)
        if isinstance(account, str) and account in known and label:
            labels[account] = label
    return labels


def company_role_labels(
    resolver: Callable[..., Any] | None,
    people: Mapping[str, list[dict[str, Any]]],
    *,
    locale: str,
) -> dict[str, dict[str, str]]:
    """``{user_id: {account_id: label}}`` for the shown companies of each person.

    ``people`` maps a person to their shown companies (``visible_companies``); only
    those are given to the resolver, so a module never names a role in a company the
    viewer cannot see. A missing or failing resolver gives no labels.
    """
    if not callable(resolver) or not people:
        return {}
    users = [
        {
            "id": user_id,
            "account_memberships": [
                {"account_id": item["account_id"], "role": item["role"], "is_active": True}
                for item in companies
            ],
        }
        for user_id, companies in people.items()
        if companies
    ]
    if not users:
        return {}
    known = {
        user_id: {item["account_id"] for item in companies} for user_id, companies in people.items()
    }
    many = getattr(resolver, "for_users", None)
    try:
        if callable(many):
            answer = many(users=users, locale=locale)
            if not isinstance(answer, Mapping):
                return {}
            return {
                user_id: labels
                for user_id, labels in (
                    (str(key), _labels_of(value, known.get(str(key), set())))
                    for key, value in answer.items()
                )
                if labels
            }
        result: dict[str, dict[str, str]] = {}
        for user in users:
            labels = _labels_of(resolver(user=user, locale=locale), known[user["id"]])
            if labels:
                result[user["id"]] = labels
        return result
    except Exception as exc:  # a label is a help, never a reason to fail the list
        _logger.warning("Company role labels unavailable: %s", exc)
        return {}


def with_role_labels(
    companies: list[dict[str, Any]], labels: Mapping[str, str]
) -> list[dict[str, Any]]:
    return [
        {**item, "role_label": labels[item["account_id"]]} if item["account_id"] in labels else item
        for item in companies
    ]
