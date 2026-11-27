"""Extension catalog contracts the management CLI needs without the catalog itself.

The CLI image carries command specs and the exit-code mapping, but not the catalog
reader, the installer or their fetch stack; both need these two types.
"""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, ConfigDict, Field


class CatalogSecretUpdateTrustRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    repository: str = Field(max_length=250)
    install_id: str = Field(min_length=1, max_length=250)
    release_id: str = Field(min_length=1, max_length=250)
    descriptor_sha256: str = Field(min_length=1, max_length=80)


class ExtensionCatalogInstallCommand(BaseModel):
    """The pinned release and browser authority approval accepted by the install command."""

    model_config = ConfigDict(extra="forbid")

    extension_id: str = Field(min_length=1, max_length=200)
    version: str = Field(min_length=1, max_length=64)
    release_sha256: str = Field(pattern=r"^[a-f0-9]{64}$")
    approved_browser_authority_impact_hash: str = Field(
        default="", max_length=64, pattern=r"^(?:|[a-f0-9]{64})$"
    )


class ExtensionCatalogInstallRequest(ExtensionCatalogInstallCommand):
    """The catalog API also accepts the trust decision for the installed release."""

    secret_update_trust: CatalogSecretUpdateTrustRequest | None = None


class ExtensionCatalogError(RuntimeError):
    """The configured extension catalog cannot be served."""

    def __init__(self, message: str, *, code: str, status_code: int = 503) -> None:
        super().__init__(message)
        self.code = code
        self.status_code = status_code

    def detail(self) -> dict[str, Any]:
        # `message` is where the frontend HTTP client reads a reason, as it does for
        # the workflow import errors; without it the operator saw only the status.
        return {"error": str(self), "code": self.code, "message": str(self)}
