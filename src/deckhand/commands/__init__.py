"""deckhand's commands, one module per group. cli.App puts them together.
The list itself (names, aliases, options, help lines) lives in registry.py."""

from .registry import ALIASES, COMMANDS  # noqa: F401
