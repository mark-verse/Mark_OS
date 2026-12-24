"""Text out of files, for reading and searching: text files by suffix, and PDFs through pypdf.

PDFs: only the first 50 pages of files up to 20 MB. Anything unreadable, password-protected or broken
gives None, never an exception, so one bad file cannot stop a search. Windows text files saved as UTF-16
(PowerShell 5.1 does this) or with a byte-order mark decode correctly.
"""

from __future__ import annotations

import codecs
import logging
from pathlib import Path

TEXT_SUFFIXES = frozenset({".txt", ".md", ".csv", ".json", ".py", ".js", ".ts", ".html", ".xml", ".log",
                           ".toml", ".yaml", ".yml", ".ini", ".cfg"})
PDF_SUFFIX = ".pdf"
MAX_PDF_BYTES = 20 * 1024 * 1024
MAX_PDF_PAGES = 50
TRUNCATED = "\n[truncated]"

logging.getLogger("pypdf").setLevel(logging.ERROR)  # broken PDFs are expected; don't fill the log


def decode_text(raw: bytes) -> str | None:
    """Bytes of a text file as text, or None when they look binary."""
    if raw.startswith((codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE)):
        return raw.decode("utf-16", errors="replace")
    if b"\x00" in raw:
        return None
    return raw.decode("utf-8-sig", errors="replace")


def extract_text(path: Path, max_chars: int) -> str | None:
    """Up to `max_chars` of the file's text (with a [truncated] note when cut), or None."""
    suffix = path.suffix.lower()
    if suffix == PDF_SUFFIX:
        return _pdf_text(path, max_chars)
    if suffix not in TEXT_SUFFIXES:
        return None
    try:
        with path.open("rb") as handle:
            raw = handle.read(max_chars * 4 + 4)  # a character is at most 4 bytes in UTF-8
    except OSError:
        return None
    text = decode_text(raw)
    return None if text is None else _cut(text, max_chars)


def _cut(text: str, max_chars: int, more: bool = False) -> str:
    if len(text) > max_chars:
        return text[:max_chars] + TRUNCATED
    return text + TRUNCATED if more else text


def _pdf_text(path: Path, max_chars: int) -> str | None:
    try:
        if path.stat().st_size > MAX_PDF_BYTES:
            return None
        from pypdf import PdfReader  # imported here: only PDF reads pay for it

        reader = PdfReader(path)
        if reader.is_encrypted and not reader.decrypt(""):  # many PDFs open with an empty password
            return None
        parts: list[str] = []
        length = 0
        for page in reader.pages[:MAX_PDF_PAGES]:
            text = page.extract_text() or ""
            parts.append(text)
            length += len(text) + 1
            if length > max_chars:
                break
        more = len(reader.pages) > MAX_PDF_PAGES
        return _cut("\n".join(parts).strip(), max_chars, more)
    except Exception:  # pypdf raises many kinds of errors on damaged files; all mean "unreadable"
        return None
