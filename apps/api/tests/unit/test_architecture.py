"""The dependency rule is enforced by import-linter; this makes it part of the test suite."""

from __future__ import annotations

import os
from pathlib import Path

from importlinter.cli import lint_imports

API_ROOT = Path(__file__).resolve().parents[2]


def test_import_contracts_hold(monkeypatch: object) -> None:
    previous = Path.cwd()
    os.chdir(API_ROOT)
    try:
        assert lint_imports(config_filename=str(API_ROOT / "pyproject.toml")) == 0
    finally:
        os.chdir(previous)
