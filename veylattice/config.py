"""Application configuration: filesystem paths and runtime settings.

Only the application loads configuration. Secrets are never logged or echoed;
the API key is read from the environment but is unused in the domain/data layer
(Phase 2) and is only passed explicitly to the SDK in later phases.
"""

from __future__ import annotations

import hashlib
import os
from collections.abc import Iterable
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict

# Canonical fixture file names (immutable business data).
REQUESTS_FILE = "requests.json"
FINANCE_FILE = "finance.json"
IDENTITY_FILE = "identity.json"
POLICIES_FILE = "policies.json"
EXPECTED_RESULTS_FILE = "expected_results.json"

# Fixtures that make up the "fixture version" hash (the agent-visible data).
# expected_results.json is deliberately excluded — it is evaluation-only.
FIXTURE_FILES: tuple[str, ...] = (REQUESTS_FILE, FINANCE_FILE, IDENTITY_FILE)

# v1.2 discovery (extension) filesystem layout. The seeded synthetic dataset and
# its independent truth manifest live under ``data/synthetic/`` — a namespace that
# is entirely separate from the eight immutable v1.1 fixtures above. The manifest
# (ground truth) is isolated exactly like ``expected_results.json`` and is never a
# scan input, tool output, prompt or UI value.
SYNTHETIC_DATA_SUBDIR = "synthetic"
SYNTHETIC_DATASET_FILE = "dataset.json"  # scan input (agent/scanner-visible)
SYNTHETIC_MANIFEST_FILE = "manifest.json"  # ground-truth labels (isolated like the oracle)

# v1.2 generated-case namespace (ARCHITECTURE §4.1): discovery-generated request ids
# start with this prefix, which no fixture id uses. Evidence for such a request is
# served from the synthetic dataset, so its retrieval provenance label names that file
# (relative to the data directory, like the legacy ``finance.json:*`` labels).
GENERATED_REQUEST_PREFIX = "DSC-"
SYNTHETIC_SOURCE_LABEL = f"{SYNTHETIC_DATA_SUBDIR}/{SYNTHETIC_DATASET_FILE}"


def find_repo_root(start: Path | None = None) -> Path:
    """Ascend from ``start`` (or this file) until a directory with pyproject.toml."""
    here = (start or Path(__file__)).resolve()
    for candidate in (here, *here.parents):
        if (candidate / "pyproject.toml").is_file():
            return candidate
    raise RuntimeError("could not locate repository root (no pyproject.toml found)")


def data_dir() -> Path:
    """Directory holding the canonical JSON fixtures.

    Overridable via ``VEYLATTICE_DATA_DIR`` for tests or alternate layouts.
    """
    override = os.environ.get("VEYLATTICE_DATA_DIR")
    if override:
        return Path(override).resolve()
    return find_repo_root() / "data"


def synthetic_data_dir() -> Path:
    """Directory holding the seeded synthetic discovery dataset and its manifest.

    Overridable via ``VEYLATTICE_SYNTHETIC_DIR`` for tests or alternate layouts.
    This is a v1.2 extension path only; nothing here is read when the discovery
    feature flag is off.
    """
    override = os.environ.get("VEYLATTICE_SYNTHETIC_DIR")
    if override:
        return Path(override).resolve()
    return data_dir() / SYNTHETIC_DATA_SUBDIR


class Settings(BaseModel):
    """Runtime settings loaded from the environment with documented defaults."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    # The documented run modes (docs/ARCHITECTURE.md). Neither replay nor sample
    # claims fresh model execution; live inference is owner-triggered only.
    mode: Literal["sample", "replay", "live"] = "sample"
    anthropic_model: str = "claude-haiku-5-5"
    db_path: Path = Path(".runtime/veylattice.db")
    has_api_key: bool = False

    # v1.2 extension. ``discovery_enabled`` gates ONLY the discovery feature
    # surface (scanner, findings/scan store, discovery DB, generated-case path and
    # the Discovery view). It defaults to False, so an app built from these
    # settings behaves exactly as v1.1 (ARCHITECTURE §4.9). It deliberately does
    # NOT gate the privacy projection + outbound gate (a separate, always-on live
    # property introduced in later checkpoints). Discovery-only state lives in a
    # separate database file, never the v1.1 runtime DB.
    discovery_enabled: bool = False
    discovery_db_path: Path = Path(".runtime/veylattice_discovery.db")


def load_settings(environ: dict[str, str] | None = None) -> Settings:
    """Build Settings from environment variables (never storing the raw key)."""
    env = os.environ if environ is None else environ
    return Settings(
        mode=env.get("VEYLATTICE_MODE", "sample"),
        anthropic_model=env.get("ANTHROPIC_MODEL", "claude-haiku-5-5"),
        db_path=Path(env.get("VEYLATTICE_DB_PATH", ".runtime/veylattice.db")),
        has_api_key=bool(env.get("ANTHROPIC_API_KEY")),
        discovery_enabled=_env_flag(env.get("VEYLATTICE_DISCOVERY_ENABLED")),
        discovery_db_path=Path(
            env.get("VEYLATTICE_DISCOVERY_DB_PATH", ".runtime/veylattice_discovery.db")
        ),
    )


def _env_flag(value: str | None) -> bool:
    """Parse a boolean feature flag from an environment string.

    Only the explicit, unambiguous truthy tokens enable the flag; anything else
    (including unset, empty or an unrecognised value) leaves the feature off, so
    the safe v1.1 default is never enabled by accident.
    """
    if value is None:
        return False
    return value.strip().lower() in {"1", "true", "yes", "on"}


def read_env_file(path: Path | str | None = None) -> dict[str, str]:
    """Read application-local ``.env`` credentials into a dict (never logged).

    Only the application reads ``.env`` (git-ignored); the value is used solely to
    pass the key explicitly to the SDK and is never stored in :class:`Settings`,
    echoed, or committed. Returns an empty dict when no file is present. The raw
    key is deliberately not returned by ``load_settings`` — callers that need it
    (e.g. the owner-triggered live smoke test) read it from here and pass it
    straight to the transport.
    """
    from dotenv import dotenv_values

    if path is not None:
        target = Path(path)
    else:
        # ``VEYLATTICE_ENV_FILE`` overrides the .env location (tests point it at an
        # isolated path so the real .env never leaks into a test); default repo .env.
        override = os.environ.get("VEYLATTICE_ENV_FILE")
        target = Path(override) if override else (find_repo_root() / ".env")
    if not target.is_file():
        return {}
    return {key: value for key, value in dotenv_values(target).items() if value is not None}


def resolve_api_key(
    environ: dict[str, str] | None = None,
    *,
    env_file_path: Path | str | None = None,
) -> str | None:
    """Resolve the Anthropic API key through one authoritative mechanism.

    Documented precedence: the **process environment** takes priority over the
    application-local ``.env`` file. Returns the key string, or ``None`` when no
    non-empty key is configured in either source.

    This is the single resolver used by *both* the live-availability check and
    live-transport construction, so the two can never disagree (H1). The key is
    never logged, echoed, or stored in :class:`Settings`; callers pass it straight
    to the SDK transport.
    """
    env = os.environ if environ is None else environ
    env_key = env.get("ANTHROPIC_API_KEY")
    if env_key:
        return env_key
    file_key = read_env_file(env_file_path).get("ANTHROPIC_API_KEY")
    return file_key or None


def api_key_available(
    environ: dict[str, str] | None = None,
    *,
    env_file_path: Path | str | None = None,
) -> bool:
    """Whether a live API key is resolvable, via the one :func:`resolve_api_key`
    mechanism (so availability always matches what the transport would use)."""
    return resolve_api_key(environ, env_file_path=env_file_path) is not None


def content_hash(parts: Iterable[tuple[str, bytes]]) -> str:
    """Short, stable hash of named byte contents that were *actually loaded*.

    Callers pass the exact bytes they parsed (never a path to re-read later), so
    the resulting identifier describes the real snapshot and cannot go stale if
    the underlying file changes afterwards.
    """
    digest = hashlib.sha256()
    for name, data in parts:
        digest.update(name.encode("utf-8"))
        digest.update(b"\0")
        digest.update(data)
        digest.update(b"\0")
    return digest.hexdigest()[:16]
