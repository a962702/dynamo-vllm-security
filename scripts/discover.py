"""Discover the newest Dynamo releases whose vLLM runtime image is on NGC."""
from __future__ import annotations

import argparse
import json
import os
import re
import time
import urllib.error
import urllib.request
from pathlib import Path

IMAGE_REPO = "nvcr.io/nvidia/ai-dynamo/vllm-runtime"
VARIANT = "gpu"

NGC_REPOSITORY = "nvidia/ai-dynamo/vllm-runtime"
NGC_TOKEN_URL = f"https://nvcr.io/proxy_auth?scope=repository:{NGC_REPOSITORY}:pull"
NGC_MANIFEST_URL = f"https://nvcr.io/v2/{NGC_REPOSITORY}/manifests/{{tag}}"
MANIFEST_ACCEPT = ",".join([
    "application/vnd.oci.image.index.v1+json",
    "application/vnd.docker.distribution.manifest.list.v2+json",
    "application/vnd.oci.image.manifest.v1+json",
    "application/vnd.docker.distribution.manifest.v2+json",
])
RELEASES_URL = "https://api.github.com/repos/ai-dynamo/dynamo/releases?per_page=100"

# Plain X.Y.Z only: model early-access builds (v1.7.0-kimi-...-dev.1) are excluded.
STABLE_TAG_RE = re.compile(r"v(\d+)\.(\d+)\.(\d+)")


def filter_releases(releases: list[dict], max_versions: int) -> list[str]:
    """Newest stable versions by semver (not publish date: a patch for an
    older minor can be published after a newer minor), without the v prefix."""
    found: dict[tuple[int, int, int], str] = {}
    for release in releases:
        if release.get("prerelease") or release.get("draft"):
            continue
        match = STABLE_TAG_RE.fullmatch(release.get("tag_name", ""))
        if match:
            key = tuple(int(part) for part in match.groups())
            found[key] = ".".join(match.groups())
    return [found[key] for key in sorted(found, reverse=True)[:max_versions]]


def ngc_tag_exists(tag: str, get_status_fn, attempts: int = 3) -> bool:
    """Whether the NGC image tag exists. Only a 404 means "not published";
    anything else (401 token trouble, 429, 5xx, network errors) is retried and
    then raised, so a transient failure can never silently shrink the matrix."""
    url = NGC_MANIFEST_URL.format(tag=tag)
    last_exc: Exception | None = None
    for attempt in range(attempts):
        try:
            status = get_status_fn(url)
            if status == 200:
                return True
            if status == 404:
                return False
            last_exc = RuntimeError(f"unexpected status {status} checking {IMAGE_REPO}:{tag}")
        except Exception as exc:  # noqa: BLE001 - deliberately broad, retried below
            last_exc = exc
        if attempt < attempts - 1:
            time.sleep(2 ** attempt)
    raise RuntimeError(f"failed checking {IMAGE_REPO}:{tag} after {attempts} attempts") from last_exc


def build_matrix(versions: list[str]) -> list[dict]:
    return [
        {"version": v, "variant": VARIANT, "image": f"{IMAGE_REPO}:{v}", "image_repo": IMAGE_REPO}
        for v in versions
    ]


def fetch_releases(token: str) -> list[dict]:
    headers = {"Accept": "application/vnd.github+json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    with urllib.request.urlopen(urllib.request.Request(RELEASES_URL, headers=headers)) as response:
        return json.load(response)


def ngc_token() -> str:
    with urllib.request.urlopen(NGC_TOKEN_URL) as response:
        return json.load(response)["token"]


def http_get_status(url: str) -> int:
    """HEAD the manifest with an anonymous NGC pull token."""
    request = urllib.request.Request(url, method="HEAD", headers={
        "Authorization": f"Bearer {ngc_token()}",
        "Accept": MANIFEST_ACCEPT,
    })
    try:
        with urllib.request.urlopen(request) as response:
            return response.status
    except urllib.error.HTTPError as exc:
        return exc.code


def run(
    max_versions: int,
    out_dir: Path,
    fetch_releases_fn=fetch_releases,
    http_get_status_fn=http_get_status,
    token: str = "",
    only_version: str = "",
) -> list[dict]:
    versions = filter_releases(fetch_releases_fn(token), max_versions)
    published = []
    for version in versions:
        if ngc_tag_exists(version, http_get_status_fn):
            published.append(version)
        else:
            print(f"::warning::no NGC image {IMAGE_REPO}:{version}; skipping")
    matrix = [m for m in build_matrix(published) if only_version in ("", m["version"])]

    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "matrix.json").write_text(json.dumps(matrix, indent=2))
    (out_dir / "expected.json").write_text(json.dumps(matrix, indent=2))

    github_output = os.environ.get("GITHUB_OUTPUT")
    if github_output:
        with open(github_output, "a", encoding="utf-8") as fh:
            fh.write(f"matrix={json.dumps({'include': matrix})}\n")
    return matrix


def main() -> None:
    parser = argparse.ArgumentParser(description="Discover Dynamo vLLM runtime images to scan")
    parser.add_argument("--max-versions", type=int, default=10)
    parser.add_argument("--out-dir", type=Path, required=True)
    parser.add_argument("--token", default=os.environ.get("GITHUB_TOKEN", ""))
    parser.add_argument("--only-version", default="", help="keep only this version, e.g. 1.7.0")
    args = parser.parse_args()
    matrix = run(max_versions=args.max_versions, out_dir=args.out_dir, token=args.token,
                 only_version=args.only_version)
    print(f"discovered {len(matrix)} versions")


if __name__ == "__main__":
    main()
