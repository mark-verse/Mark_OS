"""Text extraction for reading and searching: text files by suffix, PDFs through pypdf (temp files)."""

from __future__ import annotations

from pathlib import Path

import pytest

from jarvis.tools import textract
from jarvis.tools.textract import decode_text, extract_text
from tests.fakes import write_minimal_pdf


def test_extract_text_reads_a_pdf(tmp_path: Path) -> None:
    pdf = tmp_path / "lease.pdf"
    write_minimal_pdf(pdf, ["Lease renewal due in March", "Rent is 25000 a month"])
    text = extract_text(pdf, 10_000)
    assert text is not None and "Lease renewal due in March" in text and "Rent is 25000" in text


def test_extract_text_skips_a_broken_pdf(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    broken = tmp_path / "broken.pdf"
    broken.write_bytes(b"%PDF-1.4\nthis is not really a pdf\n")
    assert extract_text(broken, 1000) is None
    big = tmp_path / "big.pdf"
    write_minimal_pdf(big, ["fine"])
    monkeypatch.setattr(textract, "MAX_PDF_BYTES", 100)
    assert extract_text(big, 1000) is None


def test_extract_text_reads_only_the_first_50_pages(tmp_path: Path) -> None:
    pdf = tmp_path / "long.pdf"
    write_minimal_pdf(pdf, [f"Page{n}" for n in range(1, 53)])
    text = extract_text(pdf, 100_000) or ""
    assert "Page50" in text and "Page51" not in text and text.endswith("[truncated]")


def test_extract_text_limits_characters_and_reads_text_files(tmp_path: Path) -> None:
    notes = tmp_path / "notes.md"
    notes.write_text("abcdefghij" * 10, encoding="utf-8")
    assert extract_text(notes, 15) == "abcdefghijabcde\n[truncated]"
    assert extract_text(notes, 1000) == "abcdefghij" * 10
    assert extract_text(tmp_path / "photo.png", 100) is None


def test_decode_text_handles_windows_encodings() -> None:
    assert decode_text("வணக்கம் hi".encode("utf-16")) == "வணக்கம் hi"  # PowerShell 5.1 writes UTF-16
    assert decode_text(b"\xef\xbb\xbfhello") == "hello"
    assert decode_text(b"\x89PNG\r\n\x1a\n\x00\x00") is None
