"""Offline test suite for hf-hub-lint — no network, deterministic."""

import inspect
import json
from collections import defaultdict
from pathlib import Path

import pytest

from hf_hub_lint.checks import CHECKS, Finding, run_checks
from hf_hub_lint.engine import lint_payload
from hf_hub_lint.frontmatter import parse_card as parse_card_result
from hf_hub_lint.report import render_json, render_markdown, render_text

FIX_DIR = Path(__file__).parent.parent / "hf_hub_lint" / "data" / "fixtures"


def load(name: str) -> dict:
    return json.loads((FIX_DIR / name).read_text(encoding="utf-8"))


def good_model() -> dict:
    return {
        "repo_id": "x/y",
        "type": "model",
        "card": "---\nlicense: mit\nlibrary_name: transformers\npipeline_tag: text-classification\nmetrics: [accuracy]\ndatasets: [imdb]\nbase_model: bert-base-uncased\ntags: [nlp, sentiment]\n---\n\n# Model\n\n" + "Detailed card. " * 40,
        "meta": {"license": "mit", "library_name": "transformers", "pipeline_tag": "text-classification", "tags": ["a", "b", "c"]},
        "files": ["README.md", "config.json"],
    }


# ---------------------------------------------------------------- checks


def test_fixture_model_finds_expected_issues():
    """The golden model fixture: no metrics, no base_model, plain-HTTP link."""
    res = lint_payload(load("fixture_model.json"))
    ids = {f.id for f in res.findings}
    assert {"METRICS", "BASE_MODEL", "INSECURE_URL", "DATASETS_FIELD"} <= ids
    assert "LICENSE_MISSING" not in ids
    assert "CARD_MISSING" not in ids
    assert res.errors == 0  # fixture is a *good* card with info-level gaps


def test_fixture_dataset_flags_missing_license():
    res = lint_payload(load("fixture_dataset.json"))
    assert any(f.id == "LICENSE_MISSING" and f.severity == "error" for f in res.findings)
    assert any(f.id == "CARD_SECTIONS" for f in res.findings)
    assert any(f.id == "FRONTMATTER" for f in res.findings)


def test_fixture_space_flags_bad_sdk():
    res = lint_payload(load("fixture_space.json"))
    assert any(f.id == "SDK_UNKNOWN" and f.severity == "error" for f in res.findings)
    # space checks only — model checks never run
    assert not any(f.id == "CONFIG_JSON" for f in res.findings)


def test_good_card_scores_high():
    res = lint_payload(good_model())
    assert res.errors == 0 and res.warnings == 0
    assert res.score >= 85


def test_missing_card_is_error():
    p = good_model()
    p["card"] = ""
    res = lint_payload(p)
    assert any(f.id == "CARD_MISSING" and f.severity == "error" for f in res.findings)


def test_license_unknown_warn():
    p = good_model()
    p["meta"]["license"] = "my-custom-license"
    res = lint_payload(p)
    assert any(f.id == "LICENSE_UNKNOWN" and f.severity == "warn" for f in res.findings)


def test_config_json_missing_flags_config():
    p = good_model()
    p["files"] = ["README.md"]
    res = lint_payload(p)
    assert any(f.id == "CONFIG_JSON" for f in res.findings)


# ---------------------------------------------------------------- frontmatter seam


def test_block_style_list_frontmatter_parses():
    card = "---\nlicense: mit\ntags:\n  - nlp\n  - cv\n---\n\nBody"
    result = parse_card_result(card)
    assert result.success is True
    assert result.data["tags"] == ["nlp", "cv"]


def test_engine_surfaces_frontmatter_parse_error():
    p = good_model()
    p["card"] = "---\nnot a mapping\n- also not a mapping\n---\n\n" + "Detailed card. " * 40
    res = lint_payload(p)
    fm = [f for f in res.findings if f.id == "FRONTMATTER"]
    assert len(fm) == 1
    assert "no valid key: value pairs" in fm[0].detail


def test_malformed_frontmatter_reports_parse_error():
    card = "---\nnot a mapping\n- also not a mapping\n---\n\nBody"
    result = parse_card_result(card)
    assert result.success is False
    assert result.data == {}
    assert result.errors == ["frontmatter block contains no valid key: value pairs"]


def test_mixed_frontmatter_forms_parse():
    card = (
        "---\n"
        "license: apache-2.0\n"
        "tags: [nlp, cv]\n"
        "datasets:\n"
        "  - imdb\n"
        "  - squad\n"
        "private: true\n"
        "metric:\n"
        "---\n\nBody"
    )
    result = parse_card_result(card)
    assert result.success is True
    assert result.data == {
        "license": "apache-2.0",
        "tags": ["nlp", "cv"],
        "datasets": ["imdb", "squad"],
        "private": True,
        "metric": None,
    }


def test_frontmatter_parse():
    card = "---\nlicense: mit\ntags: [a, b]\nmetrics: [accuracy]\n---\n\nBody"
    result = parse_card_result(card)
    assert result.success is True
    assert result.data["license"] == "mit"
    assert result.data["tags"] == ["a", "b"]
    assert result.data["metrics"] == ["accuracy"]
    assert parse_card_result("no frontmatter here").success is False


def test_check_determinism_and_order():
    p = load("fixture_model.json")
    r1, r2 = lint_payload(p), lint_payload(p)
    assert [f.id for f in r1.findings] == [f.id for f in r2.findings]
    # errors sort before warns before infos
    sevs = [f.severity for f in r1.findings]
    assert sevs == sorted(sevs, key={"error": 0, "warn": 1, "info": 2}.get)


def test_score_floor_and_band():
    bad = good_model()
    bad["card"] = ""
    bad["meta"] = {"tags": []}
    res = lint_payload(bad)
    assert res.score >= 5.0
    assert res.score < 90
    assert res.band in {"B (good)", "C (needs work)", "D (poor)"}


# ---------------------------------------------------------------- reports


def test_renderers_contain_core_fields():
    res = lint_payload(load("fixture_model.json"))
    txt, md, js = render_text(res), render_markdown(res), render_json(res)
    assert "acme/starter-model" in txt and "Score:" in txt
    assert "| Severity | ID |" in md
    data = json.loads(js)
    assert data["repo_id"] == "acme/starter-model"
    assert {"score", "band", "counts", "findings"} <= set(data)


def test_clean_payload_no_findings():
    res = lint_payload(good_model())
    assert res.errors == 0 and res.warnings == 0
    # removing the license from BOTH meta and frontmatter must flag it
    p = good_model()
    del p["meta"]["license"]
    p["card"] = p["card"].replace("license: mit\n", "")
    res2 = lint_payload(p)
    assert any(f.id == "LICENSE_MISSING" for f in res2.findings)


# CLI (offline paths only)


def test_cli_fixture_text(capsys):
    from hf_hub_lint.cli import main

    rc = main(["--fixture", str(FIX_DIR / "fixture_model.json")])
    assert rc == 0
    assert "acme/starter-model" in capsys.readouterr().out


def test_cli_strict_exit_code(capsys):
    from hf_hub_lint.cli import main

    rc = main(["--fixture", str(FIX_DIR / "fixture_dataset.json"), "--strict"])
    assert rc == 1  # error-level finding present
    assert "LICENSE_MISSING" in capsys.readouterr().out


def test_cli_json_output(tmp_path):
    from hf_hub_lint.cli import main

    out = tmp_path / "r.json"
    rc = main(["--fixture", str(FIX_DIR / "fixture_model.json"), "--format", "json", "-o", str(out)])
    assert rc == 0
    data = json.loads(out.read_text())
    assert data["score"] >= 0


def test_cli_no_args_usage():
    from hf_hub_lint.cli import main

    assert main([]) == 2


def test_cli_missing_fixture():
    from hf_hub_lint.cli import main

    assert main(["--fixture", "/nonexistent.json"]) == 1


def test_cli_force_type():
    from hf_hub_lint.cli import main

    # A model payload forced to 'space' runs space checks only -> SDK finding.
    rc = main(["--fixture", str(FIX_DIR / "fixture_model.json"), "--type", "space"])
    assert rc == 0


# ---------------------------------------------------------------- run_checks: public seam


def test_run_checks_exists():
    from hf_hub_lint.checks import run_checks

    p = good_model()
    findings = run_checks(p, "model")
    assert isinstance(findings, list)
    assert all(isinstance(f, Finding) for f in findings)


def test_run_checks_parses_frontmatter_from_card_itself():
    """run_checks is the public seam: the card alone must be enough.

    A normalized payload carries the raw card text; nothing else.  If the caller
    forgets to pre-parse the frontmatter, the checks must still read license and
    library_name from the card instead of reporting them as missing.
    """
    p = {
        "repo_id": "x/y",
        "type": "model",
        "card": (
            "---\n"
            "license: mit\n"
            "library_name: transformers\n"
            "---\n"
            "\n"
            "## Model Details\n\n"
            "A sentiment classifier fine-tuned on a small review dataset. "
            "It runs on CPU in a few milliseconds per example and accepts a "
            "single string of text.\n\n"
            "## Uses\n\n"
            "Sentiment analysis for short product reviews in English.\n\n"
            "## Limitations\n\n"
            "Not trained on out-of-domain text; ignore labels outside English."
        ),
        "meta": {},
        "files": ["README.md"],
    }
    assert "frontmatter" not in p
    ids = {f.id for f in run_checks(p, "model")}
    assert "FRONTMATTER" not in ids
    assert "LICENSE_MISSING" not in ids
    assert "LIBRARY_NAME" not in ids


def test_registry_dispatches_exactly_by_applies_to(monkeypatch):
    """A check registered for a repo type is invoked for it, and no others."""
    calls: list = []
    for check in CHECKS:
        original = check.run

        def spy(facts, _original=original, _check=check):
            calls.append(_check)
            return _original(facts)

        monkeypatch.setattr(check, "run", spy)

    for repo_type in ("model", "dataset", "space"):
        calls.clear()
        run_checks({"card": "x" * 300, "meta": {}, "files": []}, repo_type)
        assert calls == [c for c in CHECKS if repo_type in c.applies_to]


def test_check_bodies_contain_no_repo_type_guards():
    """The registry's applies_to is the only repo-type gate: no duplicated guard."""
    for check in CHECKS:
        src = inspect.getsource(check.run)
        assert "repo_type" not in src, check.run.__name__
        assert 'get("type")' not in src, check.run.__name__
        assert '["type"]' not in src, check.run.__name__


def test_run_checks_dispatches_by_repo_type():
    # A model payload without config.json must fire CONFIG_JSON (a model-only
    # check), and must not fire any space-only check.
    model = {
        "repo_id": "x/y",
        "type": "model",
        "card": "---\nlibrary_name: transformers\n--- Body with http://example.com\n",
        "meta": {"license": "mit", "library_name": "transformers"},
        "files": ["README.md"],
    }
    model_f = run_checks(model, "model")
    assert any(f.id == "CONFIG_JSON" for f in model_f)
    assert not any(f.id == "SDK_MISSING" for f in model_f)

    # The same payload forced to "space" now runs space checks only.
    space_f = run_checks(dict(model, type="space"), "space")
    assert any(f.id == "SDK_MISSING" for f in space_f)
    assert not any(f.id == "CONFIG_JSON" for f in space_f)
    assert not any(f.id == "METRICS" for f in space_f)


def test_run_checks_orders_by_severity_then_id():
    p = load("fixture_model.json")
    findings = run_checks(p, "model")
    order = {"error": 0, "warn": 1, "info": 2}
    sevs = [f.severity for f in findings]
    assert sevs == sorted(sevs, key=lambda s: order[s])
    groups = defaultdict(list)
    for f in findings:
        groups[f.severity].append(f.id)
    for ids in groups.values():
        assert ids == sorted(ids)


def test_run_checks_findings_use_single_source_id_severity_title():
    p = good_model()
    findings = run_checks(p, "model")
    assert findings
    f = findings[0]
    assert f.id
    assert f.severity in {"error", "warn", "info"}
    assert f.title
    assert f.detail
    assert f.fix
    # Dispatch is via the check registry, not a per-finding applies_to.
    assert not hasattr(f, "applies_to")


@pytest.fixture(autouse=True)
def _no_network(monkeypatch):
    """Guarantee the suite never touches the network."""
    from hf_hub_lint import fetch

    def boom(*a, **k):
        raise AssertionError("network access in tests")

    monkeypatch.setattr(fetch.HubClient, "_get", boom)