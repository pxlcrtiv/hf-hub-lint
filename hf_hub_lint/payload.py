"""Normalized payload — the single seam between producers and the lint engine.

Public surface
--------------
- Payload              : frozen dataclass with every required key resolved.
- normalize_payload    : high-level entry point → Payload.

Producers hand the engine a raw dict: ``RepoSnapshot.to_dict()`` from the Hub
adapter, fixture files loaded by the CLI, or dicts built directly in tests.
``normalize_payload`` is the one place that answers "which keys does a payload
have, and what does a missing one default to" — the engine and the checks
module read the resulting ``Payload`` instead of re-deriving defaults from the
raw dict. Defaults and coercions are verbatim from the inline logic this
replaces, so moving them changes no behavior.

All normalization is pure, deterministic, and performs no I/O.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Payload:
    """A raw payload dict with every required key resolved."""

    repo_id: str
    type: str
    card: str
    meta: dict
    files: tuple[str, ...]


def normalize_payload(raw: dict) -> Payload:
    """Resolve a raw payload dict into a :class:`Payload`.

    Missing ``repo_id`` defaults to ``"?"``, missing ``type`` to ``"model"``
    (a present-but-``None`` value passes through, as the engine's old
    ``.get(key, default)`` did). Absent, empty or ``None`` ``card``/``meta``/
    ``files`` coerce to ``""``/``{}``/``()``, matching the ``or``-chains this
    replaced. Extra keys are ignored.
    """
    return Payload(
        repo_id=raw.get("repo_id", "?"),
        type=raw.get("type", "model"),
        card=raw.get("card") or "",
        meta=raw.get("meta") or {},
        files=tuple(raw.get("files") or ()),
    )
