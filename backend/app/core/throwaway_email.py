"""Tells an address of a temporary email service, which nobody reads after a few minutes."""
from functools import lru_cache
from pathlib import Path

_LIST = Path(__file__).resolve().parent.parent / "assets" / "email" / "throwaway_domains.txt"


@lru_cache(maxsize=1)
def throwaway_domains() -> frozenset[str]:
    lines = _LIST.read_text(encoding="utf-8").splitlines()
    return frozenset(line.strip().lower() for line in lines if line.strip() and not line.startswith("#"))


def is_throwaway(email: str) -> bool:
    """True for a listed domain and for every domain below it."""
    labels = email.rpartition("@")[2].strip().rstrip(".").lower().split(".")
    return any(".".join(labels[start:]) in throwaway_domains() for start in range(len(labels) - 1))
