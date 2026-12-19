from __future__ import annotations

import pytest

from support_assistant.entrypoints.cli.main import main
from tests.fakes import SAMPLE_DIR


@pytest.fixture(autouse=True)
def _memory_backend(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("STORAGE_BACKEND", "memory")
    monkeypatch.setenv("APP_ENV", "test")
    from support_assistant.config import get_settings

    get_settings.cache_clear()


def test_ingest_reports_every_file(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["ingest", str(SAMPLE_DIR)]) == 0
    output = capsys.readouterr().out
    assert "14 ingested, 0 unchanged, 0 failed, 0 skipped" in output
    assert "warranty-policy.pdf" in output


def test_ingest_rejects_a_missing_directory(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["ingest", "does-not-exist"]) == 2
    assert "not a directory" in capsys.readouterr().err


def test_ingest_fails_the_exit_code_when_a_file_is_corrupt(
    tmp_path: pytest.TempPathFactory, capsys: pytest.CaptureFixture[str]
) -> None:
    (tmp_path / "broken.pdf").write_bytes(b"not a pdf")  # type: ignore[operator]
    (tmp_path / "notes.exe").write_bytes(b"MZ")  # type: ignore[operator]
    assert main(["ingest", str(tmp_path)]) == 1
    output = capsys.readouterr().out
    assert "failed" in output and "skipped" in output and "1 failed, 1 skipped" in output


def test_ask_prints_an_answer(capsys: pytest.CaptureFixture[str]) -> None:
    # A fresh in-memory store is empty, so the assistant must abstain rather than guess.
    assert main(["ask", "How long do I have to return a Hub?"]) == 0
    assert "human agent" in capsys.readouterr().out
