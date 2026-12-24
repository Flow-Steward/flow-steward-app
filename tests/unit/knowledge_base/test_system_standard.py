"""The standard of a system description and its checker (ADR 0086 §5)."""

from __future__ import annotations

import ast
import json
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest
import yaml

from core.application.knowledge_base import system_standard
from core.application.knowledge_base.system_standard import (
    STANDARDS_FOLDER,
    YamlError,
    latest_standard,
    read_description,
    read_folder,
    read_yaml,
    write_description,
    write_yaml,
)
from tests.unit.knowledge_base.system_example import (
    CUSTOMER,
    EXAMPLE_FOLDER,
    MANIFEST,
    ORDER,
    SYSTEM,
    changed,
    example,
)


def _found(files: dict[str, str]) -> list[tuple[str, str, str]]:
    return [(item.file, item.field, item.code) for item in read_description(files).problems]


# -- the standard ------------------------------------------------------------------------


def test_the_standard_has_the_five_card_types_and_what_each_must_say() -> None:
    standard = latest_standard()

    required = {
        item.key: {entry.key for entry in item.fields if entry.required} - standard.evidence
        for item in standard.types
    }
    assert required == {
        "system": {"environments", "connection", "dataset"},
        "entity": {"stored_in", "key_fields", "statuses"},
        "relation": {"from", "to", "fields", "multiplicity", "double_counting"},
        "rule": {"unit", "exclusions", "time_zone", "example"},
        "operation": {"effect", "through", "call"},
    }
    assert all(item.text.required for item in standard.types)
    assert {item.key for item in standard.manifest if item.required} >= {
        "standard",
        "revision",
        "covered",
        "not_covered",
    }


def test_the_matching_fields_stand_before_the_details_of_an_exchange() -> None:
    """A page shows the columns in this order, and the last ones only after scrolling."""
    system = next(kind for kind in latest_standard().types if kind.key == "system")
    exchanges = next(field for field in system.fields if field.key == "exchanges")
    assert [column.key for column in exchanges.fields] == [
        "system",
        "name",
        "what",
        "field_here",
        "field_there",
        "right_value",
        "direction",
        "through",
        "how_often",
    ]


def test_any_yaml_reader_sees_the_same_standard() -> None:
    def as_text(value: object) -> object:
        if isinstance(value, dict):
            return {str(key): as_text(item) for key, item in value.items()}
        if isinstance(value, list):
            return [as_text(item) for item in value]
        return {True: "true", False: "false"}.get(value, str(value))  # type: ignore[arg-type]

    for path in STANDARDS_FOLDER.glob("*.yaml"):
        text = path.read_text(encoding="utf-8")
        assert read_yaml(text) == as_text(yaml.safe_load(text))


def test_the_checker_needs_nothing_but_python() -> None:
    tree = ast.parse(Path(system_standard.__file__).read_text(encoding="utf-8"))
    imported = {
        alias.name.split(".")[0]
        for node in ast.walk(tree)
        if isinstance(node, ast.Import)
        for alias in node.names
    } | {
        str(node.module).split(".")[0]
        for node in ast.walk(tree)
        if isinstance(node, ast.ImportFrom)
    }
    assert imported <= set(sys.stdlib_module_names)


def test_every_version_is_in_the_images_that_read_it() -> None:
    root = Path(__file__).resolve().parents[3]
    versions = {path.relative_to(root).as_posix() for path in STANDARDS_FOLDER.glob("*.yaml")}
    for role in ("app", "compact", "worker"):
        manifest = root / f"infra/docker/source-slices/{role}.json"
        files = json.loads(manifest.read_text(encoding="utf-8"))["package_data_paths"]
        assert versions <= {item["path"] for item in files}, role


# -- the folder --------------------------------------------------------------------------


def test_the_example_is_a_complete_description() -> None:
    description = read_description(example())

    assert description.problems == ()
    assert description.upgrade == ()
    assert description.manifest["system"] == "system.quillmere-shop"
    assert [card.key for card in description.cards] == [
        "system.quillmere-shop",
        "entity.customer",
        "entity.order",
        "relation.order-customer",
        "rule.weekly-sales",
        "operation.weekly-orders-export",
    ]
    order = description.cards[2]
    assert order.values["statuses"][0]["value"] == "10"
    assert order.text.startswith("One order of one customer")
    assert description.cards[4].values["entities"] == [
        {"entity": "entity.order"},
        {"entity": "entity.customer"},
    ]


def test_writing_a_description_and_reading_it_changes_nothing() -> None:
    first = read_description(example())
    files = write_description(first.standard, first.manifest, first.cards)
    second = read_description(files)

    assert (second.manifest, second.cards, second.problems) == (first.manifest, first.cards, ())
    assert write_description(second.standard, second.manifest, second.cards) == files
    # Another tool reads the same file as the same texts.
    head = files[ORDER].split("---\n")[1]
    assert yaml.safe_load(head) == read_yaml(head)


def test_the_folder_may_lie_deeper_and_nothing_else_in_it_is_read() -> None:
    files = {f"work\\shop\\{path}": text for path, text in example().items()}
    files["work/shop/notes.md"] = "not a card"
    files["work/shop/cards/old/entity.order.md"] = "not a card either"

    description = read_description(files)

    assert description.problems == ()
    assert len(description.cards) == 6


@pytest.mark.parametrize(
    ("file", "old", "new", "expected"),
    [
        # A required field is missing, and the file, the field and the reason are named.
        (ORDER, "stored_in: shop_reports, table orders\n", "", (ORDER, "stored_in", "required")),
        (ORDER, "    meaning: Who ordered\n", "", (ORDER, "key_fields[1].meaning", "required")),
        (MANIFEST, "revision: shop-folder of 2026-12-14\n", "", (MANIFEST, "revision", "required")),
        # The standard fixes the fields.
        (ORDER, "watch_out: |", "remarks: |", (ORDER, "remarks", "unknown_field")),
        (ORDER, "    field: status\n  - value: 20", "    column: status\n  - value: 20",
         (ORDER, "statuses[0].column", "unknown_field")),
        # Every statement has a source.
        (ORDER, "[key_fields, statuses, watch_out]", "[key_fields, watch_out]",
         (ORDER, "statuses", "no_source")),
        (ORDER, "[meaning, stored_in, key_fields]", "[stored_in, key_fields]",
         (ORDER, "meaning", "no_source")),
        (CUSTOMER, "not_applicable: [statuses]\n", "not_applicable: [statuses, stored_in]\n",
         (CUSTOMER, "not_applicable", "contradiction")),
        # Names of cards lead to cards of the folder.
        ("cards/relation.order-customer.md", "from: entity.order\n", "from: entity.basket\n",
         ("cards/relation.order-customer.md", "from", "not_found")),
        ("cards/relation.order-customer.md", "from: entity.order\n", "from: orders\n",
         ("cards/relation.order-customer.md", "from", "invalid")),
        ("cards/relation.order-customer.md", "many to one", "several",
         ("cards/relation.order-customer.md", "multiplicity", "invalid")),
        (MANIFEST, "system: system.quillmere-shop", "system: system.other",
         (MANIFEST, "system", "not_found")),
        (MANIFEST, "studied_on: 2026-12-21", "studied_on: last week",
         (MANIFEST, "studied_on", "invalid")),
        (ORDER, "key: entity.order\n", "key: entity.orders\n", (ORDER, "key", "invalid")),
        (ORDER, "key: entity.order\n", "key: table.order\n", (ORDER, "key", "invalid")),
        (ORDER, "title: Order\n", "", (ORDER, "title", "required")),
        # Another system is named by its key, and every place to look at has an address.
        (SYSTEM, "system: system.brindle-books", "system: Brindle Books",
         (SYSTEM, "exchanges[0].system", "invalid")),
        (SYSTEM, "    what: Every paid order, which becomes an invoice there\n", "",
         (SYSTEM, "exchanges[0].what", "required")),
        (MANIFEST, "    place: The folder shop-folder, from the online shop team\n", "",
         (MANIFEST, "studied_from[0].place", "required")),
        (MANIFEST, "https://docs.quillmere.example/", "https://reader" + ":pw@docs.quillmere.example/",
         (MANIFEST, "studied_from[1].place", "secret")),
        (MANIFEST, "/order-statuses", "/order-statuses?sig=bXlzaWduYXR1cmU",
         (MANIFEST, "studied_from[1].place", "secret")),
    ],
)  # fmt: skip
def test_a_mistake_is_named_by_file_and_field(
    file: str, old: str, new: str, expected: tuple[str, str, str]
) -> None:
    assert expected in _found(changed(example(), file, old, new))


def test_an_operation_lists_its_inputs_and_results_as_rows() -> None:
    export = "cards/operation.weekly-orders-export.md"
    rows = (
        "inputs:\n"
        "  - {name: week, place: query, type: date, required: yes, meaning: The first day}\n"
        "  - name: Accept-Language\n    place: header\n    required: no\n"
        "    meaning: One of en and lt\nreturns:\n"
    )
    files = changed(example(), export, "returns:\n", rows)
    files = changed(files, export, "[purpose, effect,", "[purpose, effect, inputs,")

    description = read_description(files)

    assert description.problems == ()
    card = next(card for card in description.cards if card.file == export)
    assert card.values["inputs"] == [
        {
            "name": "week",
            "place": "query",
            "type": "date",
            "required": "yes",
            "meaning": "The first day",
        },
        {
            "name": "Accept-Language",
            "place": "header",
            "required": "no",
            "meaning": "One of en and lt",
        },
    ]
    written = write_description(description.standard, description.manifest, description.cards)
    assert read_description(written).cards == description.cards


def test_what_is_not_known_is_a_question_and_not_an_error() -> None:
    files = changed(example(), ORDER, "stored_in: shop_reports, table orders\n", "")
    files = changed(
        files,
        ORDER,
        "sources:\n",
        "unknown:\n  - field: stored_in\n    question: Which table holds the orders?\nsources:\n",
    )

    assert read_description(files).problems == ()


def test_a_card_without_any_source_is_refused() -> None:
    files = example()
    head, _sources = files[CUSTOMER].split("sources:\n")
    files[CUSTOMER] = f"{head}---\n\nA person or a company with an account.\n"

    assert (CUSTOMER, "sources", "required") in _found(files)


def test_an_unreadable_card_is_one_error_and_not_a_missing_card() -> None:
    files = changed(example(), ORDER, "title: Order\n", "title: Order: of a customer\n")

    problems = read_description(files).problems

    assert [(item.file, item.code) for item in problems] == [(ORDER, "unreadable")]
    assert problems[0].message.startswith("Line 3:")


@pytest.mark.parametrize(
    ("text", "code", "level"),
    [
        ("pass" + "word: hunter2024", "secret", "error"),
        ("postgres" + "://shop:s3cret@db.example/shop", "secret", "error"),
        ("AK" + "IA" + "ABCDEFGHIJKLMNOP", "secret", "error"),
        ("Ask anna" + "@quillmere.example", "personal_data", "warning"),
        ("```sql\n" + "SELECT 1;\n" * 20 + "```", "source_code", "warning"),
    ],
)
def test_secrets_stop_the_check_and_people_and_code_are_pointed_at(
    text: str, code: str, level: str
) -> None:
    files = example()
    files[ORDER] += f"\n{text}\n"

    problems = read_description(files).problems

    assert [(item.field, item.code, item.level) for item in problems] == [("meaning", code, level)]
    assert "hunter" not in problems[0].message


@pytest.mark.parametrize("text", ["The password field is empty", "token: a number of the visit"])
def test_words_about_passwords_are_no_secret(text: str) -> None:
    files = example()
    files[ORDER] += f"\n{text}\n"

    assert read_description(files).problems == ()


def test_a_folder_without_a_manifest_or_with_an_unknown_version_says_so() -> None:
    files = example()
    without = {path: text for path, text in files.items() if path != MANIFEST}
    assert _found(without) == [(MANIFEST, "", "not_found")]

    newer = changed(files, MANIFEST, "system-knowledge/v1", "system-knowledge/v9")
    [problem] = read_description(newer).problems
    assert (problem.field, problem.code) == ("standard", "unknown_standard")
    assert "system-knowledge/v1" in problem.message


def test_a_text_where_rows_belong_is_named_with_the_form_to_write() -> None:
    """Found in a description of an earlier trial, where these two were one text each."""
    files = example()
    name = "cards/operation.weekly-orders-export.md"
    rows = files[name]
    start = rows.index("returns:\n")
    end = rows.index("limits:")
    files[name] = rows[:start] + "inputs: Nothing\nreturns: The orders\n" + rows[end:]

    problems = [item for item in read_description(files).problems if item.level == "error"]

    assert [(item.file, item.field) for item in problems] == [(name, "inputs"), (name, "returns")]
    assert problems[1].message == (
        "One text is written here. “returns” is a list of rows. Begin every row with "
        "“- name: …” on its own line below “returns:”. The fields of a row are: "
        "name (required), type, meaning (required). When there is nothing to list, leave "
        "“returns” out"
    )


# -- the released version ----------------------------------------------------------------

FROZEN = Path(__file__).resolve().parents[2] / "fixtures/system_knowledge/v1"


def _structure(value: Any) -> Any:
    """What a description has to match. How a field is named and explained may still change."""
    if isinstance(value, list):
        return [_structure(item) for item in value]
    if not isinstance(value, dict):
        return value
    return {key: _structure(item) for key, item in value.items() if key not in ("label", "hint")}


def test_the_structure_of_v1_is_frozen() -> None:
    """Descriptions that follow v1 are in the knowledge bases and repositories of companies.

    When this fails: once a released Flow Steward has this file, leave v1.yaml alone and write the
    change as v2.yaml ("A New Version" in docs/standards/system-knowledge-standard.md). Before
    that first release, change the fixture on purpose and in the same commit, and raise the
    version of the Developer plugin, because its earlier copy checks by the earlier fields.
    """
    now = _structure(read_yaml((STANDARDS_FOLDER / "v1.yaml").read_text(encoding="utf-8")))
    frozen = json.loads((FROZEN / "structure.json").read_text(encoding="utf-8"))
    assert now == frozen, "The structure of system-knowledge/v1 changed. See the text of this test"


def test_a_description_of_the_first_release_still_reads_without_a_remark() -> None:
    """The copy never changes with the example of the skill, which may."""
    description = read_description(read_folder(FROZEN / "example"))
    assert (description.ok, description.problems) == (True, ())
    assert description.standard.id == "system-knowledge/v1"
    assert len(description.cards) == 6


# -- the next version --------------------------------------------------------------------


@pytest.fixture
def with_next_version(tmp_path: Path) -> Path:
    """An invented second version: an entity also says how many records there are."""
    text = (STANDARDS_FOLDER / "v1.yaml").read_text(encoding="utf-8")
    (tmp_path / "v1.yaml").write_text(text, encoding="utf-8")
    marker = "      - key: watch_out\n"
    assert text.count(marker) == 1
    added = (
        "      - key: volume\n        label: Volume\n        kind: text\n        required: true\n"
    )
    newer = text.replace("system-knowledge/v1", "system-knowledge/v2").replace(
        marker, added + marker
    )
    (tmp_path / "v2.yaml").write_text(newer, encoding="utf-8")
    return tmp_path


def test_previous_standard_still_reads(with_next_version: Path) -> None:
    description = read_description(example(), with_next_version)

    assert description.ok
    assert description.problems == ()
    assert description.standard.id == "system-knowledge/v1"
    # What to add to move to the new version, by card.
    assert [(item.file, item.field, item.code) for item in description.upgrade] == [
        (MANIFEST, "standard", "newer_standard"),
        (CUSTOMER, "volume", "required"),
        (ORDER, "volume", "required"),
    ]


# -- the small YAML ----------------------------------------------------------------------


@pytest.mark.parametrize(
    "text",
    [
        "a: one\nb: 'it''s'\nc: \"two\\nlines\"\n",
        "a:\n  - x\n  - y z\nb:\n- one\n- two\n",
        "rows:\n  - name: one\n    more:\n      - a\n  -\n    name: two\n",
        "a: |\n  first\n\n    deeper\n  last\nb: next\n",
        "a: >\n  one\n  two\n\n  three\nb: next\n",
        "a: a text\n  that goes on\nb: x # a comment\n# another\n",
        "a: [one, 'two, three', {b: c}]\nd: {e: f, g: 'h'}\n",
        "a: [one,\n  two]\n",
        '"quoted key": value\nurl: https://quillmere.example/a#b\n',
        "a: c#d\nb: 'x # y'\n",
    ],
)
def test_the_small_yaml_reads_like_any_other(text: str) -> None:
    value = read_yaml(text)
    expected = yaml.safe_load(text)
    assert json.dumps(value).replace('\\n"', '"') == json.dumps(expected).replace('\\n"', '"')


def test_values_stay_the_texts_that_were_written() -> None:
    assert read_yaml("a: no\nb: 010\nc: 1.10\nd: 2027-01-31\ne:\nf: ~\n") == {
        "a": "no",
        "b": "010",
        "c": "1.10",
        "d": "2027-01-31",
        "e": "",
        "f": "",
    }


@pytest.mark.parametrize(
    ("text", "line"),
    [
        ("a: one\na: two\n", 2),
        ("a: one: two\n", 1),
        ("a: 'open\n", 1),
        ("a: *anchor\n", 1),
        ("a: one\n\tb: two\n", 2),
        ("a:\n  - one\n b: two\n", 3),
        ("a: one\njust words\n", 2),
        ("a: [one\n", 1),
    ],
)
def test_what_cannot_be_read_names_its_line(text: str, line: int) -> None:
    with pytest.raises(YamlError) as error:
        read_yaml(text)
    assert error.value.line == line


@pytest.mark.parametrize(
    "value",
    ["no", "10", "", "- a", "a: b", "# a", "'q'", '"', "one\ntwo", " x", "tab\there", "x\n", "ą ž"],
)
def test_any_text_survives_writing_and_reading(value: str) -> None:
    written = write_yaml({"a": value, "rows": [{"b": value, "c": "x"}], "list": [value, "y"]})

    assert read_yaml(written) == {
        "a": value,
        "rows": [{"b": value, "c": "x"}],
        "list": [value, "y"],
    }
    assert yaml.safe_load(written) == read_yaml(written)


# -- the command -------------------------------------------------------------------------


def _run(*arguments: str) -> subprocess.CompletedProcess[str]:
    script = str(system_standard.__file__)
    return subprocess.run(
        [sys.executable, "-I", script, *arguments], capture_output=True, text=True, check=False
    )


def test_the_command_reports_and_prints_the_cards(tmp_path: Path) -> None:
    report = _run(str(EXAMPLE_FOLDER))
    assert report.returncode == 0, report.stderr
    assert "6 cards. Ready" in report.stdout
    assert "entity.customer.md · key_fields: What does a blocked customer" in report.stdout

    cards = json.loads(_run(str(EXAMPLE_FOLDER), "--json").stdout)
    assert [card["card_key"] for card in cards][:2] == ["system.quillmere-shop", "entity.customer"]
    assert cards[0]["standard"]["manifest"]["environment"] == "production"
    assert "manifest" not in cards[1]["standard"]

    broken = changed(example(), SYSTEM, "title: Quillmere online shop\n", "")
    (tmp_path / "cards").mkdir()
    for path, text in broken.items():
        (tmp_path / path).write_text(text, encoding="utf-8")
    failed = _run(str(tmp_path), "--json")
    assert failed.returncode == 1
    assert failed.stdout == ""
    assert "cards/system.quillmere-shop.md · title" in failed.stderr
    assert _run().returncode == 2
