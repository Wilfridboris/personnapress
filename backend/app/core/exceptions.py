import re

# A platform repeats the value it refused in brackets or quotes. That can be the post's own text.
_REPEATED_VALUE = re.compile(r'\[.*\]|"[^"]*"', re.DOTALL)


def refusal_words(parts, post_text: str = "") -> str:
    """What a platform said about a refusal, in one string, without the text of the post."""
    words = []
    for part in parts:
        if not isinstance(part, str):
            continue
        if post_text and post_text.strip():
            part = part.replace(post_text.strip(), " ")
        words.append(_REPEATED_VALUE.sub(" ", part).strip())
    return " ".join(word for word in words if word)


class PlatformError(Exception):
    """``words`` is everything the platform said (``refusal_words``), to tell one refusal from
    another. ``message`` is the short text for the result."""

    def __init__(self, platform: str, status_code: int, message: str, words: str = ""):
        self.platform = platform
        self.status_code = status_code
        self.message = message
        self.words = words
        super().__init__(f"{platform} returned {status_code}")
