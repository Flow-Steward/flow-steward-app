"""Messages about a person's own access to a company (ADR 0085 §4, 2026-12-22)."""

from __future__ import annotations

import json
from typing import Any

from core.application.auth.access_notices import (
    ACCESS_GRANTED_KIND,
    ACCESS_REMOVED_KIND,
    notify_access_granted,
    notify_access_removed,
)
from core.application.notifications.in_app import notify_in_transaction

USER = "11111111-1111-4111-8111-111111111111"
COMPANY_D = "22222222-2222-4222-8222-222222222222"
MAIN = "33333333-3333-4333-8333-333333333333"


class FakeCursor:
    """Answers the company name and the person's language; records every statement."""

    def __init__(self, *, fail_insert: bool = False, locale: str = "en") -> None:
        self.statements: list[tuple[str, tuple[Any, ...]]] = []
        self.fail_insert = fail_insert
        self.locale = locale
        self._row: Any = None
        self.rowcount = 0

    def execute(self, sql: str, params: tuple[Any, ...] = ()) -> None:
        self.statements.append((" ".join(sql.split()), params))
        if "FROM accounts" in sql:
            self._row = {"display_name": "company D" if params[0] == COMPANY_D else "Main"}
        elif "FROM users" in sql:
            self._row = {"locale": self.locale}
        elif "INSERT INTO notification_delivery_logs" in sql:
            if self.fail_insert:
                raise RuntimeError("insert failed")
            self.rowcount = len(params[3])

    def fetchone(self) -> Any:
        return self._row


def _inserts(cur: FakeCursor) -> list[tuple[Any, ...]]:
    return [params for sql, params in cur.statements if sql.startswith("INSERT INTO notification")]


def test_a_removal_is_told_in_the_company_the_person_moved_to() -> None:
    cur = FakeCursor()

    written = notify_access_removed(
        cur, user_id=USER, removed_account_id=COMPANY_D, deliver_in_account_id=MAIN
    )

    assert written == 1
    (insert,) = _inserts(cur)
    assert insert[0] == MAIN
    assert insert[1] == ACCESS_REMOVED_KIND
    assert json.loads(insert[2])["title"] == (
        "Your access to company D was removed. If this is a mistake, contact your administrator."
    )
    assert insert[3] == [USER]


def test_a_granted_role_is_told_in_the_persons_language() -> None:
    cur = FakeCursor(locale="lt")

    notify_access_granted(cur, user_id=USER, account_id=COMPANY_D, role="operator")

    (insert,) = _inserts(cur)
    assert insert[0] == COMPANY_D
    assert insert[1] == ACCESS_GRANTED_KIND
    assert json.loads(insert[2])["title"] == (
        "Dabar turite prieigą prie company D kaip Operatorius."
    )


def test_a_failed_message_is_rolled_back_alone() -> None:
    cur = FakeCursor(fail_insert=True)

    written = notify_in_transaction(
        cur, user_ids=[USER], account_id=MAIN, kind=ACCESS_REMOVED_KIND, title="x"
    )

    assert written == 0
    sqls = [sql for sql, _ in cur.statements]
    assert sqls[0] == "SAVEPOINT fs_in_app_notify"
    assert sqls[-1] == "ROLLBACK TO SAVEPOINT fs_in_app_notify"
