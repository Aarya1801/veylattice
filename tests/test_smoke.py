"""Foundation smoke tests for Phase 1.

These verify that the package skeleton imports cleanly and exposes the expected
version. No application behaviour exists yet (see docs/DEVELOPMENT_PLAN.md).
"""

import importlib

import veylattice

EXPECTED_MODULES = [
    "config",
    "models",
    "agent",
    "tools",
    "policies",
    "repository",
    "service",
    "approvals",
    "audit",
    "evaluation",
    "ui",
]


def test_version_is_target() -> None:
    assert veylattice.__version__ == "0.1.0"


def test_package_modules_import() -> None:
    for name in EXPECTED_MODULES:
        importlib.import_module(f"veylattice.{name}")
