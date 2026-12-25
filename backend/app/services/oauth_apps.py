"""What an AI app may tell us about itself when it asks for sign-in (Story 35-5).

Registration is open, so a name and an address are claims by a stranger. The
address decides who gets the code: only forms that lead to one clear place are
accepted, and the consent page shows that place.
"""
import re
import unicodedata
from typing import Literal, NotRequired, Optional, TypedDict
from urllib.parse import parse_qsl, quote, urlencode, urlsplit, urlunsplit

from pydantic import AnyUrl, TypeAdapter, ValidationError

MAX_NAME = 80
MAX_REDIRECT_URIS = 10
MAX_REDIRECT_URI = 2000
#: The consent page shows an app link whole, so nothing in it can hide behind a long beginning.
MAX_APP_LINK = 200

_ANY_URL = TypeAdapter(AnyUrl)
_LOOPBACK = ("localhost", "127.0.0.1", "[::1]")
#: What our own answer adds to the address. An app's address may not carry them already.
_OUR_PARAMETERS = {"code", "state", "error", "error_description", "error_uri", "iss"}
_APP_SCHEME = re.compile(r"[a-z][a-z0-9+.-]{1,49}", re.ASCII)
#: Schemes that run code, read files, open a system tool or belong to a browser. Never an AI app's own link.
#: A browser's scheme can open any website, and the page would then not name the place the code goes to.
_NOT_AN_APP = re.compile(
    r"javascript|vbscript|livescript|mocha|data|file|blob|about|filesystem|jar|resource|view-source|wyciwyg|intent|"
    r".*https?|x-web.*|.*browser.*|google-?chrome.*|firefox.*|vivaldi.*|ddg.*|duckduckgo.*|"
    r"(microsoft)?edge(-.*)?|opera(-.*|gx.*|mini.*|touch.*)?|brave(-.*)?|"
    r"ftps?|sftp|wss?|mailto|tel|sms|smsto|mms|facetime.*|geo|maps?|news|nntp|gopher|telnet|ssh|smb|afp|nfs|"
    r"ldaps?|dav|webcal|magnet|shell|help|hcp|res|mk|mhtml|mhtml-.*|cid|mid|urn|ms-.*|microsoft-.*|search|search-ms|"
    r"chrome.*|moz-.*|(x-)?safari.*|.*-extension|x-apple.*|x-callback.*|itms.*|"
    r"applescript|prefs|app-prefs|settings|market|android-app|ios-app|x-man-page|vnd\..*",
    re.ASCII,
)


def clean_app_name(name: Optional[str]) -> Optional[str]:
    """The name as plain text: one line, no control, direction or invisible characters, at most 80 long.

    The consent page puts it in quotation marks, so it cannot hold any, nor two
    apostrophes that look like one. None also for a name with ours in it: the
    page then says "an AI app", as for an app that gave no name.

    Claude Code adds what the person called the server: "Claude Code (personpress)"
    with the command of our own guide. That part is left out, the app keeps its name.
    """
    kept = []
    for char in unicodedata.normalize("NFC", name or ""):
        category = unicodedata.category(char)
        if char.isspace() or category in ("Zl", "Zp"):
            kept.append(" ")
        elif char in "\"\u201c\u201d\u201e\u201f\u00ab\u00bb\u2033\u2036\u301d\u301e\u301f\u3003\u2e42\u02dd\u02f6\uff02\u02ba\u02ee\u05f4\u275d\u275e":
            kept.append("'")
        elif category[0] != "C" and char not in _INVISIBLE and not (category == "Mn" and _marks(kept) >= 2):
            kept.append(char)
    shown = _APOSTROPHES.sub("'", " ".join("".join(kept).split()))
    server = _LAST_BRACKETS.search(shown)
    if server and _claims_to_be_us(server[0]):
        shown = shown[:server.start()]
    shown = shown[:MAX_NAME].strip()
    return None if _claims_to_be_us(shown) else shown or None


#: Two or more in a row, also with spaces between, look like a quotation mark.
_APOSTROPHES = re.compile("['`\u00b4\u2018-\u201b\u2032\u2035\u02b9\u02bb-\u02bd\u02c8\u05f3\uff07](?: ?['`\u00b4\u2018-\u201b\u2032\u2035\u02b9\u02bb-\u02bd\u02c8\u05f3\uff07])+")
_LAST_BRACKETS = re.compile(r" ?\([^()]*\)$")
#: Letters and digits that look like those of our name: Cyrillic, Greek, Armenian and small capitals.
_LOOK_ALIKES = str.maketrans(
    "\u0440\u0435\u0455\u043e\u0433\u043f\u0430" "\u03c1\u03b5\u03bf\u03bd\u03b1" "\u0578"
    "\u1d18\u1d07\u0280\ua731\u1d0f\u0274\u1d00" "053",
    "pesorna" "peona" "n" "persona" "ose",
)


def _claims_to_be_us(name: str) -> bool:
    """PersonPress, or PersonnaPress as it was called, in any spelling a person would read as that."""
    plain = unicodedata.normalize("NFKD", name).casefold().translate(_LOOK_ALIKES)
    return re.search("personn?a?press", re.sub(r"[\W_]", "", plain)) is not None


#: Letters and marks without a shape, which Unicode does not count as control characters.
_INVISIBLE = "\u115f\u1160\u3164\uffa0\u034f\u17b4\u17b5\u2800" + "".join(map(chr, range(0xFE00, 0xFE10)))


def _marks(chars: list[str]) -> int:
    """How many marks are already stacked on the last letter."""
    count = 0
    while count < len(chars) and unicodedata.category(chars[-1 - count]) == "Mn":
        count += 1
    return count


def redirect_problem(address: str) -> Optional[str]:
    """Why an app may not register this address, or None. ``address`` is already in its normal form."""
    if len(address) > MAX_REDIRECT_URI:
        return "too long"
    if "#" in address:
        return "it must have no fragment"
    try:
        parts = urlsplit(address)
        host, _port = parts.hostname or "", parts.port
    except ValueError:
        return "not a valid address"
    if "@" in parts.netloc:
        return "it must have no user name or password"
    if {key.lower() for key, _ in parse_qsl(parts.query, keep_blank_values=True)} & _OUR_PARAMETERS:
        return "its query must not use a name of the answer, such as code or state"
    if parts.scheme in ("https", "http"):
        if not host or host.endswith("."):
            return "not a valid host"
        if parts.scheme == "http" and not is_loopback(address):
            return "http is only for localhost, 127.0.0.1 and [::1]; use https"
        return None
    if not _APP_SCHEME.fullmatch(parts.scheme) or _NOT_AN_APP.fullmatch(parts.scheme):
        return "this kind of address is not allowed"
    if _claims_to_be_us(parts.scheme):
        return "it uses the name of PersonPress"
    if len(address) > MAX_APP_LINK:
        return f"an app link can have {MAX_APP_LINK} characters"
    if not parts.netloc and "." not in parts.scheme:
        return "an app link needs the form name://place or com.example.app:/place"
    return None


def is_loopback(address: str) -> bool:
    parts = urlsplit(address)
    return parts.scheme in ("http", "https") and re.sub(r":\d*$", "", parts.netloc) in _LOOPBACK


def with_path(address: str) -> str:
    """A web address without a path is the same place as with ``/`` (RFC 3986, 6.2.3)."""
    parts = urlsplit(address)
    if parts.scheme not in ("http", "https") or parts.path or "#" in address:
        return address
    return urlunsplit(parts._replace(path="/"))


def same_redirect(registered: str, sent: str) -> bool:
    """An exact match, except for the port of a plain http address on this computer (RFC 8252, 7.3)."""
    registered, sent = with_path(registered), with_path(sent)
    if registered == sent:
        return True
    ours, theirs = urlsplit(registered), urlsplit(sent)
    if ours.scheme != "http" or theirs.scheme != "http" or not is_loopback(registered) or not is_loopback(sent):
        return False
    return "#" not in sent and (ours.hostname, ours.path, ours.query) == (theirs.hostname, theirs.path, theirs.query)


def normal_address(value: str) -> Optional[str]:
    """The address as the SDK writes it: lower-case host, international names as ``xn--``."""
    try:
        return str(_ANY_URL.validate_python(value))
    except ValidationError:
        return None


def with_answer(address: str, **answer: Optional[str]) -> str:
    """The address with our answer added. What the app registered stays as it is."""
    query = urlencode({key: value for key, value in answer.items() if value is not None})
    joiner = "&" if urlsplit(address).query else "" if address.endswith("?") else "?"
    return f"{address}{joiner}{query}"


class RedirectPlace(TypedDict):
    """Where an app is sent back to, for a person to read."""

    kind: Literal["web", "computer", "app"]
    #: The host, with its port unless it is the usual one. For ``app``, the link's scheme.
    host: str
    #: Only for ``app``: what follows the scheme, when a person can read something in it.
    path: NotRequired[str]


def redirect_place(address: str) -> RedirectPlace:
    parts = urlsplit(address)
    if parts.scheme not in ("http", "https"):
        place: RedirectPlace = {"kind": "app", "host": parts.scheme}
        # As it was registered and not decoded, so nothing in it can hide or turn around. ``quote`` for the rest.
        rest = quote(address[len(parts.scheme) + 1:].lstrip("/"), safe="%/:?&=+$,;@!'()*[]~#")
        if re.search("[A-Za-z0-9]", rest):
            place["path"] = rest
        return place
    return {"kind": "computer" if is_loopback(address) else "web", "host": parts.netloc}
