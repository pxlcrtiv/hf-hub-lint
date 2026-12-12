"""Hub API access — small, injectable, and fully optional.

The engine only ever sees the normalized payload dict produced here.
`HubClient` talks to the PUBLIC Hub API (no token) and discovers a repo's
type by probing model, then dataset, then space: the Hub returns 401 for
unknown ids on every type endpoint, so a 401 alone never means "gated".
Tests inject a FakeHub, so the whole suite stays offline.
"""

from __future__ import annotations

import json
import urllib.error
import urllib.request
from dataclasses import dataclass
from typing import Any

from hf_hub_lint.repo_type import detect_repo_type

API = "https://huggingface.co/api"
RAW = "https://huggingface.co"
TIMEOUT = 15

REPO_TYPES = ("model", "dataset", "space")


class FetchError(Exception):
    """Raised when the Hub is unreachable or the repo is not public/available."""


@dataclass(frozen=True)
class RepoSnapshot:
    """A repo resolved to one Hub type, with its card and root file list."""

    repo_id: str
    type: str
    meta: dict[str, Any]
    card: str | None
    files: list[str]

    def to_dict(self) -> dict[str, Any]:
        """The payload dict the engine consumes."""
        return {
            "repo_id": self.repo_id,
            "type": self.type,
            "card": self.card,
            "meta": self.meta,
            "files": self.files,
        }


class FakeHub:
    """In-memory Hub API: exact URL -> (status, body).

    The test double for the HTTP seam. Unknown URLs answer 404, so a test
    that forgets a route fails loudly instead of touching the network.
    """

    def __init__(self, routes: dict[str, tuple[int, str]] | None = None) -> None:
        self.routes = dict(routes or {})
        self.calls: list[str] = []

    def get(self, url: str) -> tuple[int, str]:
        self.calls.append(url)
        return self.routes.get(url, (404, ""))


class HubClient:
    def __init__(
        self,
        api: str = API,
        raw: str = RAW,
        timeout: int = TIMEOUT,
        fake: FakeHub | None = None,
    ) -> None:
        self.api = api
        self.raw = raw
        self.timeout = timeout
        self.fake = fake

    def _request(self, url: str) -> tuple[int, str]:
        """One GET as (status, body); HTTP statuses are values, not exceptions."""
        if self.fake is not None:
            return self.fake.get(url)
        try:
            with urllib.request.urlopen(url, timeout=self.timeout) as resp:
                return resp.status, resp.read().decode("utf-8", errors="replace")
        except urllib.error.HTTPError as e:
            return e.code, e.read().decode("utf-8", errors="replace")
        except OSError as e:
            raise FetchError(f"{url}: {e}") from e

    def _get(self, url: str) -> str:
        status, body = self._request(url)
        if status != 200:
            raise FetchError(self._status_message(status, url))
        return body

    @staticmethod
    def _status_message(status: int, url: str) -> str:
        if status == 401:
            return f"{url}: gated/private repo (401) — public repos only"
        if status == 404:
            return f"{url}: not found (404)"
        return f"{url}: HTTP {status}"

    def fetch(self, repo_id: str) -> RepoSnapshot:
        """Resolve a repo to its real Hub type, then fetch card and file tree.

        Probes model -> dataset -> space; the first 200 wins. 401/404 are
        misses (the Hub returns 401 for unknown ids on every endpoint), while
        any other status is a real failure. If no type answers, one aggregate
        FetchError is raised instead of guessing "gated". The winning endpoint
        is authoritative for routing; detect_repo_type is used only as a
        post-probe sanity check for positive disagreements, because live
        payloads (e.g. /api/datasets) omit the markers it keys on and its
        "model" default is not evidence.
        """
        for repo_type in REPO_TYPES:
            meta = self._probe(repo_id, repo_type)
            if meta is None:
                continue
            self._check_probe_type(repo_id, repo_type, meta)
            return self._snapshot(repo_id, repo_type, meta)
        raise FetchError(
            f"{repo_id}: not found, gated, private, or not a Hub repo (tried model, dataset, space)"
        )

    def _probe(self, repo_id: str, repo_type: str) -> dict[str, Any] | None:
        """Metadata for one type, or None when that type does not exist."""
        url = f"{self.api}/{repo_type}s/{repo_id}"
        status, body = self._request(url)
        if status == 200:
            try:
                meta = json.loads(body)
            except json.JSONDecodeError as e:
                raise FetchError(f"{url}: invalid JSON metadata") from e
            if not isinstance(meta, dict):
                raise FetchError(f"{url}: expected a JSON object")
            return meta
        if status in (401, 404):
            return None
        raise FetchError(f"{url}: HTTP {status}")

    def _check_probe_type(self, repo_id: str, repo_type: str, meta: dict[str, Any]) -> None:
        """Post-probe sanity check against the pure detector.

        Only a *positive* disagreement raises: detect_repo_type defaults to
        "model", and live /api/datasets payloads carry no marker at all, so
        treating the default as evidence would reject valid datasets. If the
        detector positively names dataset/space and the probe said otherwise,
        the Hub answered inconsistently.
        """
        detected = detect_repo_type(meta)
        if detected in ("dataset", "space") and detected != repo_type:
            raise FetchError(
                f"{repo_id}: /api/{repo_type}s/{repo_id} returned metadata "
                f"that detect_repo_type classifies as {detected}"
            )

    def _raw_url(self, repo_id: str, repo_type: str, filename: str) -> str:
        """Type-aware raw file URL.

        Models are served from the bare /<id>/raw/main/... path. Datasets and
        spaces require the type prefix (/datasets/<id>/... or /spaces/<id>/...);
        the bare path returns 401 for non-model repos on the real Hub.
        """
        if repo_type == "model":
            return f"{self.raw}/{repo_id}/raw/main/{filename}"
        return f"{self.raw}/{repo_type}s/{repo_id}/raw/main/{filename}"

    def _snapshot(self, repo_id: str, repo_type: str, meta: dict[str, Any]) -> RepoSnapshot:
        card = self._read_optional(self._raw_url(repo_id, repo_type, "README.md"))
        return RepoSnapshot(
            repo_id=repo_id,
            type=repo_type,
            meta=meta,
            card=card,
            files=self._list_files(repo_id, repo_type),
        )

    def _read_optional(self, url: str) -> str | None:
        try:
            return self._get(url)
        except FetchError:
            return None

    def _list_files(self, repo_id: str, repo_type: str) -> list[str]:
        url = f"{self.api}/{repo_type}s/{repo_id}/tree/main?recursive=false"
        try:
            tree = json.loads(self._get(url))
        except (FetchError, json.JSONDecodeError):
            try:
                if self._get(self._raw_url(repo_id, repo_type, "config.json")):
                    return ["config.json"]
            except FetchError:
                pass
            return []
        if not isinstance(tree, list):
            return []
        return [f.get("path", "") for f in tree if isinstance(f, dict)]

    def normalize(self, repo_id: str) -> dict[str, Any]:
        """Thin alias for :meth:`fetch` for callers that expect a dict."""
        return self.fetch(repo_id).to_dict()
