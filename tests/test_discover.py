import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))

import discover
from discover import IMAGE_REPO, VARIANT, build_matrix, filter_releases, ngc_tag_exists, run


def rel(tag, published_at="2026-11-01T00:00:00Z", prerelease=False, draft=False):
    return {"tag_name": tag, "published_at": published_at, "prerelease": prerelease, "draft": draft}


@pytest.fixture(autouse=True)
def no_sleep(monkeypatch):
    monkeypatch.setattr(discover.time, "sleep", lambda _s: None)


def test_filter_releases_semver_order_and_stable_only():
    releases = [
        rel("v1.7.0", "2026-11-24T07:08:34Z"),
        rel("v1.6.3", "2026-11-26T00:00:00Z"),  # published after 1.7.0
        rel("v1.7.0-kimi-k3.1-pro-dev.1", "2026-11-27T00:00:00Z"),
        rel("v1.8.0rc1", "2026-11-27T00:00:00Z", prerelease=True),
        rel("v1.9.0", "2026-11-27T00:00:00Z", draft=True),
        rel("v1.6.2", "2026-11-05T22:11:38Z"),
    ]
    assert filter_releases(releases, 2) == ["1.7.0", "1.6.3"]


def test_filter_releases_numeric_not_lexical():
    assert filter_releases([rel("v1.9.0"), rel("v1.10.0"), rel("v1.2.1")], 10) == ["1.10.0", "1.9.0", "1.2.1"]


def test_ngc_tag_exists_200_true():
    assert ngc_tag_exists("1.7.0", lambda _url: 200) is True


def test_ngc_tag_exists_404_false():
    calls = []

    def status(url):
        calls.append(url)
        return 404

    assert ngc_tag_exists("1.7.0", status) is False
    assert len(calls) == 1
    assert calls[0] == "https://nvcr.io/v2/nvidia/ai-dynamo/vllm-runtime/manifests/1.7.0"


@pytest.mark.parametrize("code", [401, 429, 500])
def test_ngc_tag_exists_retries_then_raises_on_401_429_500(code):
    calls = []

    def status(url):
        calls.append(url)
        return code

    with pytest.raises(RuntimeError):
        ngc_tag_exists("1.7.0", status, attempts=3)
    assert len(calls) == 3


def test_ngc_tag_exists_retries_exceptions_then_raises():
    def boom(_url):
        raise OSError("connection reset")

    with pytest.raises(RuntimeError):
        ngc_tag_exists("1.7.0", boom)


def test_build_matrix_shape():
    assert IMAGE_REPO == "nvcr.io/nvidia/ai-dynamo/vllm-runtime"
    assert VARIANT == "gpu"
    assert build_matrix(["1.7.0"]) == [{
        "version": "1.7.0",
        "variant": "gpu",
        "image": "nvcr.io/nvidia/ai-dynamo/vllm-runtime:1.7.0",
        "image_repo": "nvcr.io/nvidia/ai-dynamo/vllm-runtime",
        "kind": "official",
    }]


def test_run_writes_matrix_and_expected_and_github_output(tmp_path, monkeypatch):
    output = tmp_path / "github_output.txt"
    monkeypatch.setenv("GITHUB_OUTPUT", str(output))
    matrix = run(
        max_versions=10,
        out_dir=tmp_path / "out",
        fetch_releases_fn=lambda _token: [rel("v1.7.0"), rel("v1.6.2")],
        http_get_status_fn=lambda _url: 200,
        source_targets_fn=lambda _releases: [],
    )
    assert [m["version"] for m in matrix] == ["1.7.0", "1.6.2"]
    assert json.loads((tmp_path / "out" / "matrix.json").read_text()) == matrix
    assert json.loads((tmp_path / "out" / "expected.json").read_text()) == matrix
    lines = dict(line.split("=", 1) for line in output.read_text().splitlines())
    assert json.loads(lines["matrix"]) == {"include": matrix}
    assert json.loads(lines["builds"]) == {"include": []}


def test_run_skips_missing_tag_with_warning(tmp_path, monkeypatch, capsys):
    monkeypatch.delenv("GITHUB_OUTPUT", raising=False)
    matrix = run(
        max_versions=10,
        out_dir=tmp_path / "out",
        fetch_releases_fn=lambda _token: [rel("v1.7.0"), rel("v1.6.2")],
        http_get_status_fn=lambda url: 404 if url.endswith("/1.7.0") else 200,
        source_targets_fn=lambda _releases: [],
    )
    assert [m["version"] for m in matrix] == ["1.6.2"]
    assert "::warning::" in capsys.readouterr().out


def test_run_only_version_filters(tmp_path, monkeypatch):
    monkeypatch.delenv("GITHUB_OUTPUT", raising=False)
    matrix = run(
        max_versions=10,
        out_dir=tmp_path / "out",
        fetch_releases_fn=lambda _token: [rel("v1.7.0"), rel("v1.6.2")],
        http_get_status_fn=lambda _url: 200,
        source_targets_fn=lambda _releases: [],
        only_version="1.6.2",
    )
    assert [m["version"] for m in matrix] == ["1.6.2"]


from discover import build_source_matrix, filter_vllm_releases, newest_nightly_tag, release_vllm_pin

DSHA = "d48216c0123456789abcdef0123456789abcdef0"
VSHA = "70b67cf80585b671b57ea748232ff6c68e7ba4d7"

CONTEXT_YAML = """
dynamo:
  version: 1.7.0
vllm:
  cuda12.9:
    runtime_image: vllm/vllm-openai
    runtime_image_tag: v0.31.0-ubuntu2404
  cuda13.0:
    runtime_image: vllm/vllm-openai
    runtime_image_tag: v0.33.0
    vllm_omni_ref: "v0.33.0rc1"
  xpu:
    runtime_image: intel/vllm
    runtime_image_tag: v0.40.0-xpu
sglang:
  cuda13.0:
    runtime_image: vllm/vllm-openai
    runtime_image_tag: v9.9.9
"""


def test_release_vllm_pin_picks_vllm_openai_tag():
    assert release_vllm_pin(CONTEXT_YAML) == "0.33.0"


def test_release_vllm_pin_without_vllm_openai_raises():
    with pytest.raises(ValueError):
        release_vllm_pin("vllm:\n  xpu:\n    runtime_image: intel/vllm\n    runtime_image_tag: v1.0.0\n")


def test_filter_vllm_releases_newer_than_pin():
    releases = [
        rel("v0.35.0", draft=True),
        rel("v0.34.0"),
        rel("v0.33.0rc3"),
        rel("v0.33.0"),
        rel("v0.32.0"),
    ]
    assert filter_vllm_releases(releases, "0.33.0") == ["v0.34.0"]
    many = [rel(f"v0.{n}.0") for n in range(30, 40)]
    assert filter_vllm_releases(many, "0.33.0") == ["v0.39.0", "v0.38.0", "v0.37.0"]
    assert filter_vllm_releases(many, "0.33.0", limit=1) == ["v0.39.0"]


def test_newest_nightly_tag_skips_aliases():
    tags = [{"name": n} for n in [
        "nightly", "nightly-x86_64", f"cu135-nightly-{VSHA}", f"efa-nightly-{VSHA}", f"nightly-{VSHA}",
        "nightly-de7cf7f8cb5dc47d2e65207e0fabbe2c8f0d73b3"]]
    assert newest_nightly_tag(tags) == f"nightly-{VSHA}"
    assert newest_nightly_tag([{"name": "nightly"}]) is None


def test_build_source_matrix_shape():
    builds = build_source_matrix(DSHA, ["v0.34.0"], f"nightly-{VSHA}")
    assert builds == [
        {
            "version": "main-vllm0.34.0",
            "variant": "source",
            "kind": "source",
            "image_repo": "dynamo-vllm-security-build/vllm-runtime-main",
            "image": "dynamo-vllm-security-build/vllm-runtime-main:main-vllm0.34.0",
            "vllm_tag": "v0.34.0",
            "dynamo_commit": DSHA,
            "patched_image_name": "vllm-runtime-main",
            "tag_version": "vllm0.34.0-d48216c",
        },
        {
            "version": "main-vllm-nightly",
            "variant": "source",
            "kind": "source",
            "image_repo": "dynamo-vllm-security-build/vllm-runtime-main",
            "image": "dynamo-vllm-security-build/vllm-runtime-main:main-vllm-nightly",
            "vllm_tag": f"nightly-{VSHA}",
            "dynamo_commit": DSHA,
            "patched_image_name": "vllm-runtime-main",
            "tag_version": "vllm-nightly-70b67cf-d48216c",
        },
    ]
    assert build_source_matrix(DSHA, [], None) == []


def test_run_writes_builds_output(tmp_path, monkeypatch):
    output = tmp_path / "github_output.txt"
    monkeypatch.setenv("GITHUB_OUTPUT", str(output))
    builds = build_source_matrix(DSHA, ["v0.34.0"], None)
    matrix = run(
        max_versions=10,
        out_dir=tmp_path / "out",
        fetch_releases_fn=lambda _token: [rel("v1.7.0")],
        http_get_status_fn=lambda _url: 200,
        source_targets_fn=lambda _releases: builds,
    )
    out = tmp_path / "out"
    assert json.loads((out / "builds.json").read_text()) == builds
    assert json.loads((out / "expected.json").read_text()) == matrix + builds
    lines = dict(line.split("=", 1) for line in output.read_text().splitlines())
    assert json.loads(lines["builds"]) == {"include": builds}


def test_run_only_version_selects_a_source_build(tmp_path, monkeypatch):
    monkeypatch.delenv("GITHUB_OUTPUT", raising=False)
    builds = build_source_matrix(DSHA, ["v0.34.0"], f"nightly-{VSHA}")
    matrix = run(
        max_versions=10,
        out_dir=tmp_path / "out",
        fetch_releases_fn=lambda _token: [rel("v1.7.0")],
        http_get_status_fn=lambda _url: 200,
        source_targets_fn=lambda _releases: builds,
        only_version="main-vllm-nightly",
    )
    assert matrix == []
    assert [b["version"] for b in json.loads((tmp_path / "out" / "builds.json").read_text())] == [
        "main-vllm-nightly"]


def test_run_source_failure_keeps_official(tmp_path, monkeypatch, capsys):
    monkeypatch.delenv("GITHUB_OUTPUT", raising=False)

    def broken(_releases):
        raise OSError("docker hub down")

    matrix = run(
        max_versions=10,
        out_dir=tmp_path / "out",
        fetch_releases_fn=lambda _token: [rel("v1.7.0")],
        http_get_status_fn=lambda _url: 200,
        source_targets_fn=broken,
    )
    assert [m["version"] for m in matrix] == ["1.7.0"]
    assert json.loads((tmp_path / "out" / "builds.json").read_text()) == []
    assert "::warning::" in capsys.readouterr().out


from discover import hub_tag_exists, source_targets


def test_hub_tag_exists_names_docker_hub_on_failure():
    calls = []

    def status(url):
        calls.append(url)
        return 429

    with pytest.raises(RuntimeError, match="vllm/vllm-openai:v0.34.0") as excinfo:
        hub_tag_exists("v0.34.0", status, attempts=2)
    assert "nvcr" not in str(excinfo.value)
    assert calls[0] == "https://hub.docker.com/v2/repositories/vllm/vllm-openai/tags/v0.34.0"
    assert hub_tag_exists("v0.34.0", lambda _url: 404) is False


def fake_get_json(responses):
    def get_json(url, _token=""):
        return responses[url]
    return get_json


def test_source_targets_from_fake_http(capsys):
    responses = {
        discover.DYNAMO_MAIN_URL: {"sha": DSHA},
        discover.VLLM_RELEASES_URL: [rel("v0.36.0"), rel("v0.35.0"), rel("v0.34.0"), rel("v0.33.0")],
        discover.HUB_NIGHTLY_URL: {"results": [{"name": "nightly"}, {"name": f"nightly-{VSHA}"}]},
    }
    texts = []

    def get_text(url):
        texts.append(url)
        return CONTEXT_YAML

    hub = {"v0.36.0": 404, "v0.35.0": 429, "v0.34.0": 200}
    builds = source_targets(
        [rel("v1.7.0"), rel("v1.6.2")],
        get_json_fn=fake_get_json(responses),
        get_text_fn=get_text,
        hub_status_fn=lambda url: hub[url.rsplit("/", 1)[1]],
    )
    assert texts == ["https://raw.githubusercontent.com/ai-dynamo/dynamo/v1.7.0/container/context.yaml"]
    assert [b["vllm_tag"] for b in builds] == ["v0.34.0", f"nightly-{VSHA}"]
    out = capsys.readouterr().out
    assert "no Docker Hub image vllm/vllm-openai:v0.36.0" in out
    assert "could not check Docker Hub image vllm/vllm-openai:v0.35.0" in out


def test_run_passes_fetched_releases_to_source_targets(tmp_path, monkeypatch):
    monkeypatch.delenv("GITHUB_OUTPUT", raising=False)
    fetches, seen = [], []

    def fetch(_token):
        fetches.append(1)
        return [rel("v1.7.0")]

    run(max_versions=10, out_dir=tmp_path / "out", fetch_releases_fn=fetch,
        http_get_status_fn=lambda _url: 200, source_targets_fn=lambda releases: seen.append(releases) or [])
    assert len(fetches) == 1
    assert seen == [[rel("v1.7.0")]]
