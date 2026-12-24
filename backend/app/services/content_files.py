"""Names of a Client's content files, and the storage keys they are kept under (Story 35-1).

Supabase Storage refuses an object key with a character outside
``A-Za-z0-9_/!.*'() &$@=;:+,?-``, so a file called "Café 50%.md" cannot be
stored under its own name. ``key_for_name`` writes every other character, and
"=" itself, as "=XX" per UTF-8 byte; ``name_for_key`` turns a listed key back
into the exact name. A name of plain characters is its own key.

Files stored before this rule keep their key. A key with "=" that
``key_for_name`` cannot have produced ("a=b.txt", "report=2024.txt") is such an
older file and is its own name. An older file that happens to look encoded
("a=3D.txt") is listed as "a=.txt", and read and deleted under that name.
"""

import re
import unicodedata
from typing import Optional

MAX_NAME_LENGTH = 200
# Object stores allow 1024 bytes for the whole key, folders and version included.
_MAX_KEY_LENGTH = 850

# Control, format (invisible), line and paragraph separators, lone surrogates.
_HIDDEN_CATEGORIES = {"Cc", "Cf", "Zl", "Zp", "Cs"}
_NOT_KEPT = re.compile(rb"[^A-Za-z0-9_!.*'() &$@;:+,?-]")
_ENCODED_BYTE = re.compile(rb"=([0-9A-F]{2})")

_NO_NAME = "This file has no usable name. Rename the file and try again."
_SLASH = "A file name cannot contain a slash or a backslash. Rename the file and try again."
_HIDDEN = "This file name contains a hidden character. Rename the file and try again."
_TOO_LONG = "This file name is too long. Shorten it and try again."


def _is_hidden(char: str) -> bool:
    return unicodedata.category(char) in _HIDDEN_CATEGORIES


def clean_name(filename: str) -> str:
    """The name a file is kept under: composed letters (NFC), no spaces around it."""
    return unicodedata.normalize("NFC", filename).strip(" ")


def unsafe_reason(name: str) -> Optional[str]:
    """Why ``name`` is not one plain file name, or None. Such a name never reaches Storage."""
    if not name.strip(". "):
        return _NO_NAME
    if "/" in name or "\\" in name:
        return _SLASH
    if any(_is_hidden(c) for c in name):
        return _HIDDEN
    return None


def refusal_reason(name: str) -> Optional[str]:
    """Why a new file cannot be stored as ``name``, in plain words, or None."""
    reason = unsafe_reason(name)
    if reason is None and (len(name) > MAX_NAME_LENGTH or len(key_for_name(name)) > _MAX_KEY_LENGTH):
        return _TOO_LONG
    return reason


def printable_name(filename: str) -> str:
    """``filename`` for an error answer: without hidden characters, cut to a readable length."""
    return "".join(c for c in filename if not _is_hidden(c))[:MAX_NAME_LENGTH]


def key_for_name(name: str) -> str:
    """The storage key of ``name`` (one path segment)."""
    return _NOT_KEPT.sub(lambda m: b"=%02X" % m.group()[0], name.encode("utf-8")).decode("ascii")


def name_for_key(key: str) -> str:
    """The file name behind a listed key."""
    try:
        name = _ENCODED_BYTE.sub(lambda m: bytes([int(m.group(1), 16)]), key.encode("utf-8")).decode("utf-8")
        encoded = unsafe_reason(name) is None and key_for_name(name) == key
    except UnicodeError:
        encoded = False
    return name if encoded else key
