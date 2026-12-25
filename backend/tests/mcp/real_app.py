"""The whole app with the real rate limiter, whatever other tests did to it.

The router tests swap ``slowapi`` for a stand-in and call the handlers without
a limiter. These tests need the real one, so the modules that hold it are
loaded here as copies of their own and the process is put back as it was: the
two kinds of test then work in any order.
"""
import importlib
import sys
from types import ModuleType

from app.core.config import settings


def _is_private(name: str) -> bool:
    return (
        name in ("slowapi", "app.main", "app.core.rate_limit", "app.routers")
        or name.startswith(("slowapi.", "app.routers."))
    )


def _take_out() -> dict[str, ModuleType]:
    """Remove these modules from the process, and from the packages that hold them."""
    taken = {name: module for name, module in sys.modules.items() if _is_private(name)}
    for name in taken:
        del sys.modules[name]
        parent, _, child = name.rpartition(".")
        if parent and hasattr(sys.modules.get(parent), child):
            delattr(sys.modules[parent], child)
    return taken


def _load(sign_in: bool = False) -> dict[str, ModuleType]:
    """``sign_in``: with the routes ``app.main`` leaves out while the switch is off."""
    before = _take_out()
    try:
        main = importlib.import_module("app.main")
        if sign_in and not settings.MCP_ENABLED:
            main.app.include_router(importlib.import_module("app.routers.oauth").router, prefix=main.API_PREFIX)
    finally:
        loaded = _take_out()
        # Taking a package out also took its parts off it.
        for modules in (loaded, before):
            for name, module in modules.items():
                parent, _, child = name.rpartition(".")
                if parent in modules:
                    setattr(modules[parent], child, module)
        sys.modules.update(before)
        for name, module in before.items():
            parent, _, child = name.rpartition(".")
            if parent and parent not in before:
                setattr(sys.modules[parent], child, module)
    return loaded


_loaded = _load(sign_in=True)
main = _loaded["app.main"]
app = main.app


def router(name: str) -> ModuleType:
    """The router module this app serves, for example ``router("campaigns")``."""
    return _loaded[f"app.routers.{name}"]
