"""Repo-type detection (pure, offline).

This module concentrates the routing rule that used to be scattered over the
multi-branch inline logic in ``HubClient.normalize``.  It is a pure function
of the Hub API metadata dict -- no I/O, no network -- so every caller and
every test exercises the same decision through a single seam.

Interface
---------
detect_repo_type(meta: dict) -> Literal["model", "dataset", "space"]
"""


from __future__ import annotations

from typing import Literal


def detect_repo_type(meta: dict) -> Literal["model", "dataset", "space"]:
    """Return the Hub repo type for a normalized metadata dict.

    Deterministic and offline: only the metadata dict is inspected; the
    network is never touched and nothing is written.
    """
    if not isinstance(meta, dict):
        return "model"
    if "modelId" in meta:
        return "model"
    if "sdk" in meta:
        return "space"
    tags = meta.get("tags")
    if isinstance(tags, list) and "dataset" in tags:
        return "dataset"
    return "model"
