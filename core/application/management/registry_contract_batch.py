"""Read contract badges through the catalog's existing scoped validators."""

from __future__ import annotations

import logging
from collections.abc import Callable, Iterable, Mapping
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from core.application.management.errors import ServiceForbiddenError, ServiceNotFoundError

_logger = logging.getLogger(__name__)

RegistryContractStatus = Literal["ok", "error"]
_RegistryEntityId = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]


class RegistryContractBatchRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    ids: list[_RegistryEntityId] = Field(examples=[["catalog_item"]])


class RegistryContractBatchView(BaseModel):
    statuses: dict[str, RegistryContractStatus] = Field(examples=[{"catalog_item": "ok"}])


def registry_contract_statuses(
    ids: Iterable[str], *, validate: Callable[[str], Mapping[str, Any]]
) -> RegistryContractBatchView:
    """Project readiness for each requested item visible to the caller."""
    statuses: dict[str, RegistryContractStatus] = {}
    for entity_id in dict.fromkeys(ids):
        try:
            errors = validate(entity_id)["validation"].get("errors")
        except (ServiceForbiddenError, ServiceNotFoundError):
            continue
        except Exception:
            _logger.exception("Registry contract validation failed")
            statuses[entity_id] = "error"
        else:
            statuses[entity_id] = "error" if isinstance(errors, list) and errors else "ok"
    return RegistryContractBatchView(statuses=statuses)
