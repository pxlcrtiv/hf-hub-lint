"""Offline tests for the payload normalization seam.

``normalize_payload`` is the single home of the payload key defaults that
used to be spread over engine.py, checks.py and cli.py, so these tests pin
the exact defaults and coercions — the existing engine/checks/CLI suites
then prove the move changed no behavior.
"""

from hf_hub_lint.engine import lint_payload
from hf_hub_lint.payload import Payload, normalize_payload


def test_missing_keys_get_documented_defaults():
    p = normalize_payload({})
    assert p == Payload(repo_id="?", type="model", card="", meta={}, files=())


def test_none_card_meta_files_coerce_like_the_or_chains():
    # Absent and None must behave identically: run_checks historically used
    # ``payload.get(k) or default`` for these three keys.
    p = normalize_payload({"card": None, "meta": None, "files": None})
    assert p.card == ""
    assert p.meta == {}
    assert p.files == ()


def test_present_values_pass_through_and_files_become_tuple():
    raw = {
        "repo_id": "acme/starter-model",
        "type": "space",
        "card": "---\nlicense: mit\n---\n\nBody",
        "meta": {"license": "mit"},
        "files": ["README.md", "config.json"],
    }
    p = normalize_payload(raw)
    assert p.repo_id == "acme/starter-model"
    assert p.type == "space"
    assert p.card == raw["card"]
    assert p.meta is raw["meta"]
    assert p.files == ("README.md", "config.json")


def test_present_none_identity_keys_pass_through():
    # Preserved verbatim from the engine's old ``.get(key, default)``: a
    # present-but-None repo_id/type is NOT coerced, only a missing one.
    p = normalize_payload({"repo_id": None, "type": None})
    assert p.repo_id is None
    assert p.type is None


def test_extra_keys_are_ignored():
    # e.g. a stale pre-parsed "frontmatter" entry a caller might inject.
    p = normalize_payload({"card": "x" * 300, "frontmatter": {"license": "mit"}})
    assert p == Payload(repo_id="?", type="model", card="x" * 300, meta={}, files=())


def test_normalize_is_idempotent_on_normalized_form():
    once = normalize_payload({"repo_id": "a/b", "card": "text", "files": ["f"]})
    assert normalize_payload(once.__dict__) == once


def test_engine_identity_defaults_come_from_the_seam():
    # lint_payload must answer repo_id/type exactly like normalize_payload.
    res = lint_payload({"card": "x" * 300})
    assert res.repo_id == normalize_payload({}).repo_id == "?"
    assert res.repo_type == normalize_payload({}).type == "model"


def test_run_checks_normalizes_missing_keys_itself():
    # run_checks is a public seam taking a raw dict: an empty payload must
    # flow through the same defaults instead of crashing on meta/files.
    from hf_hub_lint.checks import run_checks

    ids = {f.id for f in run_checks({}, "model")}
    assert "CARD_MISSING" in ids
    assert "LICENSE_MISSING" in ids
