"""Hub adapter tests: type resolution, 401 ambiguity, and fallbacks.

FakeHub maps full URLs to (status, body), so every test runs offline and
exercises the real status handling inside HubClient.
"""

import json
from typing import Any

import pytest

from hf_hub_lint.fetch import FakeHub, FetchError, HubClient, RepoSnapshot
from hf_hub_lint.repo_type import detect_repo_type

API = "https://huggingface.co/api"
RAW = "https://huggingface.co"
REPO = "acme/repo"

MODEL_META = {"modelId": REPO, "tags": ["nlp"], "pipeline_tag": "text-classification"}
DATASET_META = {"id": REPO, "tags": ["dataset"], "description": "rows of data"}
SPACE_META = {"sdk": "gradio", "tags": ["spaces"]}

TREE = json.dumps([{"path": "README.md"}, {"path": "config.json"}])

MetaArg = dict[str, Any] | int | None
BodyArg = str | int | None


def build(
    *,
    model: MetaArg = None,
    dataset: MetaArg = None,
    space: MetaArg = None,
    readme: BodyArg = "# Card\n\nbody",
    tree: BodyArg = TREE,
    config: BodyArg = None,
) -> FakeHub:
    """Route table for REPO.

    Meta args are metadata dicts (200) or HTTP statuses (miss); tree/config
    are bodies (200) or statuses. Missing routes answer 404.
    """

    def meta(value: MetaArg) -> tuple[int, str]:
        if value is None:
            return (404, "")
        if isinstance(value, int):
            return (value, "")
        return (200, json.dumps(value))

    def body(value: BodyArg) -> tuple[int, str]:
        if value is None:
            return (404, "")
        if isinstance(value, int):
            return (value, "")
        return (200, value)

    routes = {
        f"{API}/models/{REPO}": meta(model),
        f"{API}/datasets/{REPO}": meta(dataset),
        f"{API}/spaces/{REPO}": meta(space),
        # Bare raw URL (used by model repos).
        f"{RAW}/{REPO}/raw/main/README.md": body(readme),
        f"{RAW}/{REPO}/raw/main/config.json": body(config),
    }
    # Type-prefixed raw URLs (used by dataset/space repos on the real Hub).
    for repo_type in ("dataset", "space"):
        routes[f"{RAW}/{repo_type}s/{REPO}/raw/main/README.md"] = body(readme)
        routes[f"{RAW}/{repo_type}s/{REPO}/raw/main/config.json"] = body(config)
    for repo_type in ("model", "dataset", "space"):
        routes[f"{API}/{repo_type}s/{REPO}/tree/main?recursive=false"] = body(tree)
    return FakeHub(routes)


def test_fetch_dataset_hit_after_model_401():
    """A public dataset is not a model: fall through the 401 model probe and
    hit /api/datasets before concluding the repo does not exist."""
    fake = build(model=401, dataset=DATASET_META, space=404)
    client = HubClient(fake=fake)
    snap = client.fetch(REPO)
    assert isinstance(snap, RepoSnapshot)
    assert snap.type == "dataset"
    assert snap.meta == DATASET_META
    assert snap.card == "# Card\n\nbody"
    assert snap.files == ["README.md", "config.json"]
    assert fake.calls == [
        f"{API}/models/{REPO}",
        f"{API}/datasets/{REPO}",
        f"{RAW}/datasets/{REPO}/raw/main/README.md",
        f"{API}/datasets/{REPO}/tree/main?recursive=false",
    ]


def test_fetch_space_hit_after_model_and_dataset_misses():
    """A Space is neither: model 401 and dataset 404 must fall through to /api/spaces."""
    fake = build(model=401, dataset=404, space=SPACE_META)
    client = HubClient(fake=fake)
    snap = client.fetch(REPO)
    assert snap.type == "space"
    assert snap.meta == SPACE_META
    assert snap.files == ["README.md", "config.json"]
    assert fake.calls == [
        f"{API}/models/{REPO}",
        f"{API}/datasets/{REPO}",
        f"{API}/spaces/{REPO}",
        f"{RAW}/spaces/{REPO}/raw/main/README.md",
        f"{API}/spaces/{REPO}/tree/main?recursive=false",
    ]


def test_fetch_model_hit_does_not_probe_other_types():
    """Existing model behavior: one probe, no dataset/space calls, model tree."""
    fake = build(model=MODEL_META, dataset=401, space=404)
    client = HubClient(fake=fake)
    snap = client.fetch(REPO)
    assert snap.type == "model"
    assert snap.meta == MODEL_META
    assert snap.files == ["README.md", "config.json"]
    assert fake.calls == [
        f"{API}/models/{REPO}",
        f"{RAW}/{REPO}/raw/main/README.md",
        f"{API}/models/{REPO}/tree/main?recursive=false",
    ]


def test_fetch_all_401_raises_one_aggregate_error():
    """401 means unknown-or-gated on every endpoint; report one aggregate error."""
    fake = build(model=401, dataset=401, space=401)
    client = HubClient(fake=fake)
    with pytest.raises(FetchError) as exc:
        client.fetch(REPO)
    assert str(exc.value) == (
        f"{REPO}: not found, gated, private, or not a Hub repo (tried model, dataset, space)"
    )
    assert fake.calls == [
        f"{API}/models/{REPO}",
        f"{API}/datasets/{REPO}",
        f"{API}/spaces/{REPO}",
    ]


def test_tree_failure_falls_back_to_config_json():
    fake = build(model=MODEL_META, tree=404, config='{"architectures": ["X"]}')
    snap = HubClient(fake=fake).fetch(REPO)
    assert snap.files == ["config.json"]


def test_tree_failure_without_config_yields_empty_files():
    fake = build(model=MODEL_META, tree=404, config=404)
    snap = HubClient(fake=fake).fetch(REPO)
    assert snap.files == []


def test_missing_readme_is_none_not_failure():
    fake = build(model=MODEL_META, readme=404)
    snap = HubClient(fake=fake).fetch(REPO)
    assert snap.card is None
    assert snap.files == ["README.md", "config.json"]


@pytest.mark.parametrize(
    ("repo_type", "meta"),
    [("model", MODEL_META), ("dataset", DATASET_META), ("space", SPACE_META)],
)
def test_fixture_probe_type_matches_detect_repo_type(repo_type, meta):
    """Fixture metas carry the detector's markers; live payloads may not, so
    routing never depends on detect_repo_type (see the live-style test)."""
    assert detect_repo_type(meta) == repo_type


def test_live_style_dataset_metadata_still_resolves_as_dataset():
    """Live /api/datasets payloads can carry neither modelId nor a 'dataset'
    tag, so the probe endpoint must decide, not detect_repo_type (which
    defaults to model)."""
    meta = {
        "id": REPO,
        "author": "stanfordnlp",
        "downloads": 1000000,
        "description": "Large movie review dataset.",
    }
    fake = build(model=401, dataset=meta, space=404)
    snap = HubClient(fake=fake).fetch(REPO)
    assert snap.type == "dataset"
    assert snap.meta == meta
    assert f"{API}/datasets/{REPO}/tree/main?recursive=false" in fake.calls
    assert f"{API}/spaces/{REPO}" not in fake.calls


def test_positive_probe_type_disagreement_raises():
    """A model endpoint returning space metadata is inconsistent: raise rather
    than silently lint it as a model."""
    fake = build(model={"sdk": "gradio"}, dataset=404, space=404)
    with pytest.raises(FetchError, match="classifies as space"):
        HubClient(fake=fake).fetch(REPO)


def test_model_metadata_with_dataset_tag_is_still_a_model():
    """modelId wins in the detector, so a model tagged 'dataset' keeps its
    model tree instead of being routed to /api/datasets."""
    meta = {"modelId": REPO, "tags": ["dataset", "nlp"]}
    fake = build(model=meta)
    snap = HubClient(fake=fake).fetch(REPO)
    assert snap.type == "model"
    assert detect_repo_type(meta) == "model"
    assert f"{API}/datasets/{REPO}/tree/main?recursive=false" not in fake.calls


def test_normalize_alias_returns_payload_dict_without_dead_frontmatter_key():
    fake = build(model=MODEL_META)
    payload = HubClient(fake=fake).normalize(REPO)
    assert payload["repo_id"] == REPO
    assert payload["type"] == "model"
    assert payload["files"] == ["README.md", "config.json"]
    assert "frontmatter" not in payload


def test_cli_lints_model_offline(monkeypatch, capsys):
    """Existing model behavior end to end: the CLI still lints a public model."""
    from hf_hub_lint.cli import main

    fake = build(model=MODEL_META, readme="# Model\n\n" + "Detailed card. " * 40)
    client = HubClient(fake=fake)
    monkeypatch.setattr("hf_hub_lint.cli.HubClient", lambda: client)
    rc = main([REPO])
    out = capsys.readouterr().out
    assert rc == 0
    assert f"{REPO} (model)" in out


def test_cli_lints_public_dataset_offline(monkeypatch, capsys):
    """The reported bug end to end: a public dataset must lint, not 401."""
    from hf_hub_lint.cli import main

    fake = build(
        model=401,
        dataset=DATASET_META,
        space=404,
        readme="# Dataset\n\n" + "Detailed card. " * 40,
    )
    client = HubClient(fake=fake)
    monkeypatch.setattr("hf_hub_lint.cli.HubClient", lambda: client)
    rc = main([REPO])
    out = capsys.readouterr().out
    assert rc == 0
    assert f"{REPO} (dataset)" in out


def test_cli_reports_aggregate_error_for_all_401(monkeypatch, capsys):
    from hf_hub_lint.cli import main

    fake = build(model=401, dataset=401, space=401)
    client = HubClient(fake=fake)
    monkeypatch.setattr("hf_hub_lint.cli.HubClient", lambda: client)
    rc = main([REPO])
    err = capsys.readouterr().err
    assert rc == 1
    assert "not found, gated, private, or not a Hub repo" in err
    assert "(tried model, dataset, space)" in err

def test_dataset_reads_readme_from_type_prefixed_raw_url():
    """Real Hub: bare /<id>/raw/main/README.md returns 401 for datasets/spaces;
    the type-prefixed /datasets/<id>/raw/main/README.md is the readable one."""
    fake = FakeHub({
        f"{API}/models/{REPO}": (401, ""),
        f"{API}/datasets/{REPO}": (200, json.dumps(DATASET_META)),
        f"{API}/spaces/{REPO}": (404, ""),
        # bare URL (wrong for datasets) behaves like real Hub: 401
        f"{RAW}/{REPO}/raw/main/README.md": (401, ""),
        # type-prefixed URL is the real one
        f"{RAW}/datasets/{REPO}/raw/main/README.md": (200, "# Dataset Card\n\n" + "Detailed card. " * 40),
        f"{API}/datasets/{REPO}/tree/main?recursive=false": (200, TREE),
    })
    snap = HubClient(fake=fake).fetch(REPO)
    assert snap.type == "dataset"
    assert snap.card is not None
    assert "Dataset Card" in snap.card
    assert fake.calls == [
        f"{API}/models/{REPO}",
        f"{API}/datasets/{REPO}",
        f"{RAW}/datasets/{REPO}/raw/main/README.md",
        f"{API}/datasets/{REPO}/tree/main?recursive=false",
    ]


def test_space_reads_readme_from_type_prefixed_raw_url():
    """Spaces also need the /spaces/ prefix for raw files."""
    fake = FakeHub({
        f"{API}/models/{REPO}": (401, ""),
        f"{API}/datasets/{REPO}": (404, ""),
        f"{API}/spaces/{REPO}": (200, json.dumps(SPACE_META)),
        f"{RAW}/{REPO}/raw/main/README.md": (401, ""),
        f"{RAW}/spaces/{REPO}/raw/main/README.md": (200, "# Space Card\n"),
        f"{API}/spaces/{REPO}/tree/main?recursive=false": (200, TREE),
    })
    snap = HubClient(fake=fake).fetch(REPO)
    assert snap.type == "space"
    assert snap.card == "# Space Card\n"
    assert fake.calls == [
        f"{API}/models/{REPO}",
        f"{API}/datasets/{REPO}",
        f"{API}/spaces/{REPO}",
        f"{RAW}/spaces/{REPO}/raw/main/README.md",
        f"{API}/spaces/{REPO}/tree/main?recursive=false",
    ]


def test_model_reads_readme_from_bare_raw_url():
    """Models keep the bare raw URL ( /models/<id>/raw/... 404s on real Hub )."""
    fake = FakeHub({
        f"{API}/models/{REPO}": (200, json.dumps(MODEL_META)),
        f"{RAW}/{REPO}/raw/main/README.md": (200, "# Model Card\n"),
        f"{API}/models/{REPO}/tree/main?recursive=false": (200, TREE),
    })
    snap = HubClient(fake=fake).fetch(REPO)
    assert snap.type == "model"
    assert snap.card == "# Model Card\n"
    assert fake.calls == [
        f"{API}/models/{REPO}",
        f"{RAW}/{REPO}/raw/main/README.md",
        f"{API}/models/{REPO}/tree/main?recursive=false",
    ]


def test_dataset_config_fallback_uses_type_prefixed_raw_url():
    """config.json fallback must also use the type-prefixed raw URL."""
    fake = FakeHub({
        f"{API}/models/{REPO}": (401, ""),
        f"{API}/datasets/{REPO}": (200, json.dumps(DATASET_META)),
        f"{API}/spaces/{REPO}": (404, ""),
        f"{RAW}/{REPO}/raw/main/README.md": (401, ""),
        f"{RAW}/datasets/{REPO}/raw/main/README.md": (200, "# Card\n"),
        f"{API}/datasets/{REPO}/tree/main?recursive=false": (404, ""),
        # bare config.json wrong for dataset
        f"{RAW}/{REPO}/raw/main/config.json": (401, ""),
        f"{RAW}/datasets/{REPO}/raw/main/config.json": (200, '{"architectures": ["X"]}'),
    })
    snap = HubClient(fake=fake).fetch(REPO)
    assert snap.files == ["config.json"]
    assert f"{RAW}/datasets/{REPO}/raw/main/config.json" in fake.calls
    assert f"{RAW}/{REPO}/raw/main/config.json" not in fake.calls

