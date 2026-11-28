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
    }]


def test_run_writes_matrix_and_expected_and_github_output(tmp_path, monkeypatch):
    output = tmp_path / "github_output.txt"
    monkeypatch.setenv("GITHUB_OUTPUT", str(output))
    matrix = run(
        max_versions=10,
        out_dir=tmp_path / "out",
        fetch_releases_fn=lambda _token: [rel("v1.7.0"), rel("v1.6.2")],
        http_get_status_fn=lambda _url: 200,
    )
    assert [m["version"] for m in matrix] == ["1.7.0", "1.6.2"]
    assert json.loads((tmp_path / "out" / "matrix.json").read_text()) == matrix
    assert json.loads((tmp_path / "out" / "expected.json").read_text()) == matrix
    line = output.read_text().strip()
    assert line.startswith("matrix=")
    assert json.loads(line[len("matrix="):]) == {"include": matrix}


def test_run_skips_missing_tag_with_warning(tmp_path, monkeypatch, capsys):
    monkeypatch.delenv("GITHUB_OUTPUT", raising=False)
    matrix = run(
        max_versions=10,
        out_dir=tmp_path / "out",
        fetch_releases_fn=lambda _token: [rel("v1.7.0"), rel("v1.6.2")],
        http_get_status_fn=lambda url: 404 if url.endswith("/1.7.0") else 200,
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
        only_version="1.6.2",
    )
    assert [m["version"] for m in matrix] == ["1.6.2"]
