"""Errors of the SQL migration runner (Core and platform-module migrations).

``migration_runner`` re-exports every class, so callers keep importing them from
there.
"""

from __future__ import annotations


class MigrationError(RuntimeError):
    """Base class for migration runner failures."""


class CanonicalMigrationHistoryMissingError(MigrationError):
    """A database with an installed catalog cannot recreate its history from scratch."""


class InvalidMigrationFilenameError(MigrationError, ValueError):
    """A migration filename does not match ``YYYYMMDDHHMMSS_slug.sql``."""


class EmptyMigrationError(MigrationError):
    """A migration file has no executable SQL (empty or template-only)."""


class MigrationChecksumError(MigrationError):
    """An already-applied migration's on-disk checksum no longer matches."""


class MigrationTransactionControlError(MigrationError):
    """A migration file contains explicit transaction-control statements."""


class MigrationInProgressError(MigrationError):
    """A non-transactional migration has an unknown durable outcome."""


class ModuleMigrationError(MigrationError, ValueError):
    """A platform module's migration source is invalid (id, schema name, duplicates)."""


class ModuleMigrationGuardError(MigrationError):
    """A platform module's migration reaches outside the module's own schema."""


class ModuleMigrationDowngradeError(MigrationError):
    """A prepared module's ledger records migrations its files no longer carry."""


class ModuleSchemaOwnershipError(ModuleMigrationError):
    """A module's schema exists but the runner did not create it for that module."""


class ModuleSchemaMissingError(ModuleMigrationError):
    """The ledger records a module's migrations as applied but its schema is gone."""
