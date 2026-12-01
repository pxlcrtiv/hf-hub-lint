"""Offline tests for the pure repo_type detection module.

Repo-type detection is a pure, deterministic function over the Hub API
metadata dict, so every case is self-contained -- no network, no FakeClient
(substitute for the old substring-based routing that lived inside
``HubClient.normalize``).
"""

import json
from pathlib import Path

from hf_hub_lint.repo_type import detect_repo_type

FIX_DIR = Path(__file__).parent.parent / "hf_hub_lint" / "data" / "fixtures"


def load_fixture_meta(name: str) -> dict:
    """Return the ``meta`` object of a fixture JSON file."""
    return json.loads((FIX_DIR / name).read_text(encoding="utf-8"))["meta"]


def test_model_with_model_id_is_model():
    # The signature case: a real HF model always carries modelId.
    assert detect_repo_type({"modelId": "acme/starter-model"}) == "model"


def test_fixture_dataset_meta_is_dataset():
    # The dataset fixture: tags contain the exact "dataset" tag, no modelId.
    assert detect_repo_type(load_fixture_meta("fixture_dataset.json")) == "dataset"


def test_fixture_space_meta_is_space():
    # A Space: sdk present, no modelId; its tags must not re-route it later.
    assert detect_repo_type(load_fixture_meta("fixture_space.json")) == "space"


def test_model_tagged_datasets_not_misrouted_to_dataset():
    # BUG-FIX: the old substring test (``"dataset" in str(tags).lower()``)
    # misrouted a model whose tags include "datasets" to repo_type
    # "dataset". Exact membership keeps the model routing intact.
    meta = {"tags": ["datasets"], "library_name": "transformers"}
    assert detect_repo_type(meta) == "model"


def test_dataset_exact_tag_still_routes_to_dataset():
    # The pre-existing exact-tag behaviour that the old substring test broke:
    # a dataset whose tags list "dataset" exactly must still be a dataset.
    meta = {"tags": ["dataset"], "license": "mit"}
    assert detect_repo_type(meta) == "dataset"


def test_defaults_to_model_without_markers():
    # Anything without modelId / sdk / "dataset" tag keeps the old default.
    assert detect_repo_type({"license": "mit"}) == "model"
