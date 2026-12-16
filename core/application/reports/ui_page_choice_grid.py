"""The ``choice_grid`` control surface: grids of choices a module describes (ADR 0082).

A page declares one to four grids. Each grid reads its columns, rows and cells from
the module (``data_path``, GET) and sends the changed cells back (``save_path``,
PUT). The declaration holds only what must be checked before the browser calls
anything: the paths, the actions that call them, and fallback texts. What the grid
shows (columns, rows, cell kinds, choices, which cells may change, which actions a
column or row offers) is the module's answer, read on every load.

A grid may be a list of items, each opening its own grid: ``list.list_path`` lists
them and ``data_path``/``save_path`` carry an ``{item}`` token. A page may declare a
mode (a toggle with the module's label) that makes the cells the module marks
``mode_gated`` editable.

A list may set ``open_inline``: the open item's grid is then shown below the
list instead of in its place; with ``layout: "side"`` it is shown beside the list.

A grid without a list may set ``item_from_query``: its paths then carry the
``{item}`` token too, filled from the page address's ``item`` parameter, so a page
opens one item directly (another page links to it).

Actions are buttons the renderer shows where the module's answer offers them by
key: on the grid's toolbar (``grid``), on a column (``column``), on a row
(``row``), on an open item (``item``) or above the list of items (``list``). Each
calls its declared ``path`` with POST (the values of its ``fields`` as the body) or
DELETE. A field is ``text``, a single choice (``select``, or ``radio`` drawn as
buttons), several choices (``multi_select``, sent as a list) or a ``reference``
loading its choices from the module; ``visible_when`` shows a field only while
another field of the action holds one of the named values. A path is same-origin, under the page's API prefix, and carries only the
``{column}``, ``{row}`` and ``{item}`` tokens its placement allows, each as a whole
path segment, so a filled-in value can never change which resource is addressed.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable, Mapping
from typing import Any

from core.application.settings.ui_i18n import translate_ui_text

KIND = "choice_grid"

_KEY = re.compile(r"^[a-z][a-z0-9_]{0,63}$")
_TOKEN = re.compile(r"\{([A-Za-z_][A-Za-z0-9_]*)\}")
_GRIDS_MAX = 4
_ACTIONS_MAX = 16
_FIELDS_MAX = 8
_OPTIONS_MAX = 100
_LABEL_MAX = 120
_TEXT_MAX = 1000
_PLACEMENTS = ("grid", "column", "row", "item", "list")
_METHODS = frozenset({"POST", "DELETE"})
_FIELD_TYPES = frozenset({"text", "select", "radio", "multi_select", "reference"})
#: Field types that take their choices from ``options`` (declared or answered).
_OPTION_FIELD_TYPES = frozenset({"select", "radio", "multi_select"})
_SURFACE_KEYS = frozenset({"kind", "description", "description_key", "mode", "grids"})
_MODE_KEYS = frozenset({"label", "label_key", "description", "description_key"})
_GRID_KEYS = frozenset(
    {
        "key",
        "title",
        "title_key",
        "description",
        "description_key",
        "data_path",
        "save_path",
        "children_path",
        "list",
        "actions",
        "item_from_query",
    }
)
_LIST_KEYS = frozenset({"list_path", "empty_text", "empty_text_key", "open_inline", "layout"})
_LIST_LAYOUTS = frozenset({"below", "side"})
_ACTION_KEYS = frozenset(
    {
        "key",
        "label",
        "label_key",
        "placement",
        "method",
        "path",
        "confirm",
        "confirm_key",
        "success_text",
        "success_text_key",
        "mode_gated",
        "fields",
        "opens_item",
    }
)
_FIELD_KEYS = frozenset(
    {
        "key",
        "label",
        "label_key",
        "type",
        "required",
        "options",
        "options_path",
        "search",
        "visible_when",
    }
)
_VISIBLE_WHEN_KEYS = frozenset({"field", "values"})
#: The tokens a path of each placement may carry; ``required`` ones it must carry.
_ACTION_TOKENS: dict[str, tuple[frozenset[str], frozenset[str]]] = {
    "grid": (frozenset({"item"}), frozenset()),
    "column": (frozenset({"column", "item"}), frozenset({"column"})),
    "row": (frozenset({"row", "item"}), frozenset({"row"})),
    "item": (frozenset({"item"}), frozenset({"item"})),
    "list": (frozenset(), frozenset()),
}

ApiPath = Callable[..., str]


def _refuse_unknown(value: Mapping[str, Any], allowed: frozenset[str], *, label: str) -> None:
    unknown = sorted(str(key) for key in set(value) - allowed)
    if unknown:
        raise ValueError(f"{label} has unknown keys {unknown}")


def _text(value: Any, *, label: str, required: bool = False, limit: int = _TEXT_MAX) -> str:
    if value is None:
        text = ""
    elif isinstance(value, str):
        text = value.strip()
    else:
        raise ValueError(f"{label} must be text")
    if required and not text:
        raise ValueError(f"{label} is required")
    if len(text) > limit:
        raise ValueError(f"{label} has at most {limit} characters")
    return text


def _texts(
    source: Mapping[str, Any],
    target: dict[str, Any],
    names: Iterable[str],
    *,
    label: str,
    limit: int = _TEXT_MAX,
) -> None:
    """Copy optional texts and their ``*_key`` catalogue keys when they are set."""
    for name in names:
        for key in (name, f"{name}_key"):
            text = _text(source.get(key), label=f"{label} {key}", limit=limit)
            if text:
                target[key] = text


def _mapping(value: Any, *, label: str) -> Mapping[str, Any]:
    if not isinstance(value, Mapping):
        raise ValueError(f"{label} must be a mapping")
    return value


def _sequence(value: Any, *, label: str, minimum: int, maximum: int) -> list[Any]:
    if isinstance(value, (str, bytes, Mapping)) or not isinstance(value, Iterable):
        raise ValueError(f"{label} must be a list")
    items = list(value)
    if not minimum <= len(items) <= maximum:
        raise ValueError(f"{label} must list {minimum} to {maximum} entries")
    return items


def _key(value: Any, *, label: str) -> str:
    key = value.strip() if isinstance(value, str) else ""
    if not _KEY.fullmatch(key):
        raise ValueError(f"{label} key must match {_KEY.pattern}")
    return key


def _unique(items: list[dict[str, Any]], *, label: str) -> None:
    keys = [item["key"] for item in items]
    if len(set(keys)) != len(keys):
        raise ValueError(f"{label} repeats a key")


def _tokened_path(
    value: Any,
    *,
    label: str,
    api_path: ApiPath,
    api_prefix: str,
    allowed: frozenset[str],
    required: frozenset[str] = frozenset(),
) -> str:
    """A same-origin path whose tokens are whole segments from ``allowed``, each once."""
    path = api_path(value, label=label, allow_tokens=bool(allowed), api_prefix=api_prefix)
    tokens = _TOKEN.findall(path)
    segments = path.split("/")
    for token in tokens:
        if token not in allowed:
            raise ValueError(f"{label} may not carry {{{token}}}, got {path!r}")
        if f"{{{token}}}" not in segments:
            raise ValueError(f"{label} must carry {{{token}}} as a whole path segment")
    if len(set(tokens)) != len(tokens):
        raise ValueError(f"{label} repeats a token, got {path!r}")
    missing = sorted(required - set(tokens))
    if missing:
        raise ValueError(f"{label} must carry {{{missing[0]}}}, got {path!r}")
    return path


def _option(value: Any, *, label: str) -> dict[str, str]:
    if isinstance(value, str):
        text = _text(value, label=f"{label} option", required=True, limit=_LABEL_MAX)
        return {"value": text, "label": text}
    item = _mapping(value, label=f"{label} option")
    _refuse_unknown(item, frozenset({"value", "label", "label_key"}), label=f"{label} option")
    option_value = _text(item.get("value"), label=f"{label} option value", required=True)
    option = {
        "value": option_value,
        "label": _text(item.get("label"), label=f"{label} option label", limit=_LABEL_MAX)
        or option_value,
    }
    label_key = _text(item.get("label_key"), label=f"{label} option label_key")
    if label_key:
        option["label_key"] = label_key
    return option


def _field(value: Any, *, label: str, api_path: ApiPath, api_prefix: str) -> dict[str, Any]:
    item = _mapping(value, label=f"{label} field")
    field_key = _key(item.get("key"), label=f"{label} field")
    field_label = f"{label} field {field_key}"
    _refuse_unknown(item, _FIELD_KEYS, label=field_label)
    field_type = _text(item.get("type"), label=f"{field_label} type") or "text"
    if field_type not in _FIELD_TYPES:
        raise ValueError(f"{field_label} has unknown type {field_type!r}")
    required = item.get("required", False)
    search = item.get("search", False)
    if not isinstance(required, bool) or not isinstance(search, bool):
        raise ValueError(f"{field_label} required and search must be booleans")
    field: dict[str, Any] = {
        "key": field_key,
        "type": field_type,
        "label": _text(
            item.get("label"), label=f"{field_label} label", required=True, limit=_LABEL_MAX
        ),
        "required": required,
    }
    label_key = _text(item.get("label_key"), label=f"{field_label} label_key")
    if label_key:
        field["label_key"] = label_key
    options = item.get("options")
    options_path = item.get("options_path")
    if field_type == "reference":
        if options is not None:
            raise ValueError(f"{field_label} loads its options from options_path")
        field["options_path"] = api_path(
            options_path,
            label=f"{field_label} options_path",
            allow_tokens=False,
            api_prefix=api_prefix,
        )
        field["search"] = search
        return field
    if options_path is not None or search:
        raise ValueError(f"{field_label} takes options_path and search only as a reference")
    if field_type in _OPTION_FIELD_TYPES:
        # The module may also send the options with its answer (``action_texts``).
        raw = (
            []
            if options is None
            else _sequence(options, label=f"{field_label} options", minimum=0, maximum=_OPTIONS_MAX)
        )
        field["options"] = [_option(entry, label=field_label) for entry in raw]
        values = [option["value"] for option in field["options"]]
        if len(set(values)) != len(values):
            raise ValueError(f"{field_label} repeats an option value")
    elif options is not None:
        raise ValueError(f"{field_label} has options but is not a choice")
    return field


def _visible_when(value: Any, *, label: str, earlier: list[str]) -> dict[str, Any]:
    """``{"field", "values"}``: the field is shown while an earlier field holds a value."""
    condition = _mapping(value, label=f"{label} visible_when")
    _refuse_unknown(condition, _VISIBLE_WHEN_KEYS, label=f"{label} visible_when")
    other = _key(condition.get("field"), label=f"{label} visible_when field")
    if other not in earlier:
        raise ValueError(f"{label} visible_when must name an earlier field of the action")
    values = [
        _text(entry, label=f"{label} visible_when value", required=True, limit=_LABEL_MAX)
        for entry in _sequence(
            condition.get("values"),
            label=f"{label} visible_when values",
            minimum=1,
            maximum=_OPTIONS_MAX,
        )
    ]
    return {"field": other, "values": values}


def _action(
    value: Any,
    *,
    grid_key: str,
    has_list: bool,
    api_path: ApiPath,
    api_prefix: str,
    item_token: bool = False,
) -> dict[str, Any]:
    item = _mapping(value, label=f"choice_grid {grid_key} action")
    action_key = _key(item.get("key"), label=f"choice_grid {grid_key} action")
    label = f"choice_grid action {grid_key}.{action_key}"
    _refuse_unknown(item, _ACTION_KEYS, label=label)
    placement = _text(item.get("placement"), label=f"{label} placement") or "grid"
    if placement not in _PLACEMENTS:
        raise ValueError(f"{label} placement must be one of {list(_PLACEMENTS)}")
    if placement in {"item", "list"} and not has_list:
        raise ValueError(f"{label} placement {placement!r} needs a list of items")
    method = (_text(item.get("method"), label=f"{label} method") or "POST").upper()
    if method not in _METHODS:
        raise ValueError(f"{label} method must be POST or DELETE, got {method!r}")
    allowed, required = _ACTION_TOKENS[placement]
    if not has_list and not item_token:
        allowed = allowed - {"item"}
    action: dict[str, Any] = {
        "key": action_key,
        "label": _text(item.get("label"), label=f"{label} label", required=True, limit=_LABEL_MAX),
        "placement": placement,
        "method": method,
        "path": _tokened_path(
            item.get("path"),
            label=f"{label} path",
            api_path=api_path,
            api_prefix=api_prefix,
            allowed=allowed,
            required=required,
        ),
    }
    label_key = _text(item.get("label_key"), label=f"{label} label_key")
    if label_key:
        action["label_key"] = label_key
    _texts(item, action, ("confirm", "success_text"), label=label)
    for flag in ("mode_gated", "opens_item"):
        if flag in item:
            if not isinstance(item[flag], bool):
                raise ValueError(f"{label} {flag} must be a boolean")
            action[flag] = item[flag]
    if action.get("opens_item") and placement != "list":
        raise ValueError(f"{label} opens_item applies only to a list action")
    if item.get("fields") is not None:
        if method == "DELETE":
            raise ValueError(f"{label} sends no fields with DELETE")
        fields: list[dict[str, Any]] = []
        for entry in _sequence(
            item["fields"], label=f"{label} fields", minimum=1, maximum=_FIELDS_MAX
        ):
            field = _field(entry, label=label, api_path=api_path, api_prefix=api_prefix)
            if isinstance(entry, Mapping) and entry.get("visible_when") is not None:
                field["visible_when"] = _visible_when(
                    entry["visible_when"],
                    label=f"{label} field {field['key']}",
                    earlier=[known["key"] for known in fields],
                )
            fields.append(field)
        _unique(fields, label=f"{label} fields")
        action["fields"] = fields
    return action


def _grid(value: Any, *, api_path: ApiPath, api_prefix: str) -> dict[str, Any]:
    item = _mapping(value, label="choice_grid grid")
    grid_key = _key(item.get("key"), label="choice_grid grid")
    label = f"choice_grid grid {grid_key}"
    _refuse_unknown(item, _GRID_KEYS, label=label)
    has_list = item.get("list") is not None
    from_query = item.get("item_from_query", False)
    if not isinstance(from_query, bool):
        raise ValueError(f"{label} item_from_query must be a boolean")
    if from_query and has_list:
        raise ValueError(f"{label} item_from_query applies only to a grid without a list")
    tokens = frozenset({"item"}) if has_list or from_query else frozenset()
    grid: dict[str, Any] = {
        "key": grid_key,
        "title": _text(item.get("title"), label=f"{label} title", required=True, limit=_LABEL_MAX),
    }
    _texts(item, grid, ("description",), label=label)
    title_key = _text(item.get("title_key"), label=f"{label} title_key")
    if title_key:
        grid["title_key"] = title_key
    if from_query:
        grid["item_from_query"] = True
    for name, needed in (("data_path", True), ("save_path", False), ("children_path", False)):
        if item.get(name) is None and not needed:
            continue
        grid[name] = _tokened_path(
            item.get(name),
            label=f"{label} {name}",
            api_path=api_path,
            api_prefix=api_prefix,
            allowed=tokens,
            required=tokens,
        )
    if has_list:
        listing = _mapping(item["list"], label=f"{label} list")
        _refuse_unknown(listing, _LIST_KEYS, label=f"{label} list")
        grid_list: dict[str, Any] = {
            "list_path": api_path(
                listing.get("list_path"),
                label=f"{label} list_path",
                allow_tokens=False,
                api_prefix=api_prefix,
            )
        }
        _texts(listing, grid_list, ("empty_text",), label=f"{label} list")
        if "open_inline" in listing:
            if not isinstance(listing["open_inline"], bool):
                raise ValueError(f"{label} list open_inline must be a boolean")
            grid_list["open_inline"] = listing["open_inline"]
        if "layout" in listing:
            layout = _text(listing.get("layout"), label=f"{label} list layout")
            if layout not in _LIST_LAYOUTS:
                raise ValueError(f"{label} list layout must be one of {sorted(_LIST_LAYOUTS)}")
            grid_list["layout"] = layout
        grid["list"] = grid_list
    actions = [
        _action(
            entry,
            grid_key=grid_key,
            has_list=has_list,
            api_path=api_path,
            api_prefix=api_prefix,
            item_token=from_query,
        )
        for entry in (
            []
            if item.get("actions") is None
            else _sequence(
                item["actions"], label=f"{label} actions", minimum=0, maximum=_ACTIONS_MAX
            )
        )
    ]
    _unique(actions, label=f"{label} actions")
    grid["actions"] = actions
    return grid


def choice_grid_surface(
    surface: Mapping[str, Any], *, api_prefix: str, api_path: ApiPath
) -> dict[str, Any]:
    """Validate a ``choice_grid`` declaration; ``api_path`` checks one same-origin path."""
    _refuse_unknown(surface, _SURFACE_KEYS, label="choice_grid control_surface")
    grids = [
        _grid(entry, api_path=api_path, api_prefix=api_prefix)
        for entry in _sequence(
            surface.get("grids"), label="choice_grid grids", minimum=1, maximum=_GRIDS_MAX
        )
    ]
    _unique(grids, label="choice_grid grids")
    result: dict[str, Any] = {"kind": KIND, "grids": grids}
    _texts(surface, result, ("description",), label="choice_grid")
    if surface.get("mode") is not None:
        mode = _mapping(surface["mode"], label="choice_grid mode")
        _refuse_unknown(mode, _MODE_KEYS, label="choice_grid mode")
        declared: dict[str, Any] = {
            "label": _text(
                mode.get("label"), label="choice_grid mode label", required=True, limit=_LABEL_MAX
            )
        }
        _texts(mode, declared, ("description",), label="choice_grid mode")
        label_key = _text(mode.get("label_key"), label="choice_grid mode label_key")
        if label_key:
            declared["label_key"] = label_key
        result["mode"] = declared
    return result


def localized_choice_grid(surface: Mapping[str, Any], locale: str) -> dict[str, Any]:
    """Translate the declared texts that name a catalogue key into ``locale``."""

    def translated(item: Mapping[str, Any], *names: str) -> dict[str, Any]:
        copy = dict(item)
        for name in names:
            catalogue_key = item.get(f"{name}_key")
            if isinstance(catalogue_key, str) and catalogue_key:
                copy[name] = translate_ui_text(
                    catalogue_key, locale=locale, default=str(item.get(name) or "")
                )
        return copy

    localized = translated(surface, "description")
    if isinstance(surface.get("mode"), Mapping):
        localized["mode"] = translated(surface["mode"], "label", "description")
    grids = []
    for grid in surface.get("grids") or ():
        copy = translated(grid, "title", "description")
        if isinstance(grid.get("list"), Mapping):
            copy["list"] = translated(grid["list"], "empty_text")
        actions = []
        for action in grid.get("actions") or ():
            action_copy = translated(action, "label", "confirm", "success_text")
            if "fields" in action:
                fields = []
                for field in action["fields"]:
                    field_copy = translated(field, "label")
                    if "options" in field:
                        field_copy["options"] = [
                            translated(option, "label") for option in field["options"]
                        ]
                    fields.append(field_copy)
                action_copy["fields"] = fields
            actions.append(action_copy)
        copy["actions"] = actions
        grids.append(copy)
    localized["grids"] = grids
    return localized
