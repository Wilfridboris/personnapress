"""Settings in tests come from the environment and the defaults, never from a ``.env`` file.

``backend/.env`` holds the live project, and ``app/core/config.py`` reads it
from the folder a process starts in. ``tests/conftest.py`` loads this first,
and puts this folder on PYTHONPATH: Python imports ``sitecustomize`` by itself
when it starts, so processes that a test starts are covered too.
"""
from pydantic_settings import BaseSettings

_init = BaseSettings.__init__


def _init_without_env_file(self, **values):
    _init(self, **{**values, "_env_file": None})


if not getattr(BaseSettings, "_no_env_file", False):
    BaseSettings.__init__ = _init_without_env_file
    BaseSettings._no_env_file = True
