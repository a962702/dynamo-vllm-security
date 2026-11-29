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
DYNAMO_MAIN_URL = "https://api.github.com/repos/ai-dynamo/dynamo/commits/main"
CONTEXT_YAML_URL = "https://raw.githubusercontent.com/ai-dynamo/dynamo/{tag}/container/context.yaml"
VLLM_RELEASES_URL = "https://api.github.com/repos/vllm-project/vllm/releases?per_page=100"
VLLM_IMAGE = "vllm/vllm-openai"
HUB_TAG_URL = f"https://hub.docker.com/v2/repositories/{VLLM_IMAGE}/tags/{{tag}}"
HUB_NIGHTLY_URL = (f"https://hub.docker.com/v2/repositories/{VLLM_IMAGE}/tags"
                   "?page_size=100&ordering=last_updated&name=nightly-")

# Source builds: Dynamo main against vLLM versions no Dynamo release supports yet.
SOURCE_IMAGE_REPO = "dynamo-vllm-security-build/vllm-runtime-main"
SOURCE_IMAGE_NAME = "vllm-runtime-main"
MAX_SOURCE_BUILDS = 3
NIGHTLY_TAG_RE = re.compile(r"nightly-([0-9a-f]{40})")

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


def _tag_exists(image: str, url: str, get_status_fn, attempts: int) -> bool:
    """Whether a registry tag exists. Only a 404 means "not published";
    anything else (401 token trouble, 429, 5xx, network errors) is retried and
    then raised, so a transient failure can never silently shrink the matrix."""
    last_exc: Exception | None = None
    for attempt in range(attempts):
        try:
            status = get_status_fn(url)
            if status == 200:
                return True
            if status == 404:
                return False
            last_exc = RuntimeError(f"unexpected status {status} checking {image}")
        except Exception as exc:  # noqa: BLE001 - deliberately broad, retried below
            last_exc = exc
        if attempt < attempts - 1:
            time.sleep(2 ** attempt)
    raise RuntimeError(f"failed checking {image} after {attempts} attempts") from last_exc


def ngc_tag_exists(tag: str, get_status_fn, attempts: int = 3) -> bool:
    """Whether the NGC image tag exists."""
    return _tag_exists(f"{IMAGE_REPO}:{tag}", NGC_MANIFEST_URL.format(tag=tag), get_status_fn, attempts)


def hub_tag_exists(tag: str, get_status_fn, attempts: int = 3) -> bool:
    """Whether the Docker Hub vLLM image tag exists."""
    return _tag_exists(f"{VLLM_IMAGE}:{tag}", HUB_TAG_URL.format(tag=tag), get_status_fn, attempts)


def build_matrix(versions: list[str]) -> list[dict]:
    return [
        {"version": v, "variant": VARIANT, "image": f"{IMAGE_REPO}:{v}", "image_repo": IMAGE_REPO,
         "kind": "official"}
        for v in versions
    ]


def _semver(tag: str) -> tuple[int, int, int] | None:
    match = re.match(r"v?(\d+)\.(\d+)\.(\d+)", tag)
    return tuple(int(part) for part in match.groups()) if match else None


def release_vllm_pin(context_yaml: str) -> str:
    """The vLLM version a Dynamo release ships: the highest vllm/vllm-openai
    runtime_image_tag in its container/context.yaml (suffixes like -ubuntu2404
    dropped). Only the top-level vllm section counts."""
    import yaml

    found: list[tuple[int, int, int]] = []

    def walk(node):
        if isinstance(node, dict):
            if node.get("runtime_image") == VLLM_IMAGE:
                key = _semver(str(node.get("runtime_image_tag", "")))
                if key:
                    found.append(key)
            for value in node.values():
                walk(value)
        elif isinstance(node, list):
            for value in node:
                walk(value)

    walk((yaml.safe_load(context_yaml) or {}).get("vllm"))
    if not found:
        raise ValueError(f"no {VLLM_IMAGE} runtime_image_tag in context.yaml")
    return ".".join(str(part) for part in max(found))


def filter_vllm_releases(releases: list[dict], pin: str, limit: int = MAX_SOURCE_BUILDS) -> list[str]:
    """Stable vLLM tags (vX.Y.Z exactly) newer than pin, newest first."""
    floor = _semver(pin)
    found = {}
    for release in releases:
        if release.get("prerelease") or release.get("draft"):
            continue
        tag = release.get("tag_name", "")
        if STABLE_TAG_RE.fullmatch(tag) and _semver(tag) > floor:
            found[_semver(tag)] = tag
    return [found[key] for key in sorted(found, reverse=True)[:limit]]


def newest_nightly_tag(tags: list[dict]) -> str | None:
    """First nightly-<sha> tag in a Docker Hub listing ordered newest first."""
    for tag in tags:
        if NIGHTLY_TAG_RE.fullmatch(tag.get("name", "")):
            return tag["name"]
    return None


def build_source_matrix(dynamo_sha: str, stable_tags: list[str], nightly_tag: str | None) -> list[dict]:
    def entry(label: str, vllm_tag: str, tag_version: str) -> dict:
        version = f"main-vllm{label}"
        return {
            "version": version,
            "variant": "source",
            "kind": "source",
            "image_repo": SOURCE_IMAGE_REPO,
            "image": f"{SOURCE_IMAGE_REPO}:{version}",
            "vllm_tag": vllm_tag,
            "dynamo_commit": dynamo_sha,
            "patched_image_name": SOURCE_IMAGE_NAME,
            "tag_version": tag_version,
        }

    short = dynamo_sha[:7]
    builds = [entry(tag[1:], tag, f"vllm{tag[1:]}-{short}") for tag in stable_tags]
    if nightly_tag:
        vllm_sha = NIGHTLY_TAG_RE.fullmatch(nightly_tag).group(1)
        builds.append(entry("-nightly", nightly_tag, f"vllm-nightly-{vllm_sha[:7]}-{short}"))
    return builds


def fetch_releases(token: str) -> list[dict]:
    headers = {"Accept": "application/vnd.github+json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    with urllib.request.urlopen(urllib.request.Request(RELEASES_URL, headers=headers)) as response:
        return json.load(response)


def _get_json(url: str, token: str = ""):
    headers = {"Accept": "application/vnd.github+json"} if "api.github.com" in url else {}
    if token and "api.github.com" in url:
        headers["Authorization"] = f"Bearer {token}"
    with urllib.request.urlopen(urllib.request.Request(url, headers=headers), timeout=60) as response:
        return json.load(response)


def _get_text(url: str) -> str:
    with urllib.request.urlopen(url, timeout=60) as response:
        return response.read().decode()


def hub_status(url: str) -> int:
    try:
        with urllib.request.urlopen(url, timeout=60) as response:
            return response.status
    except urllib.error.HTTPError as exc:
        return exc.code


def source_targets(releases: list[dict], token: str = "", get_json_fn=_get_json,
                   get_text_fn=_get_text, hub_status_fn=hub_status) -> list[dict]:
    """Dynamo main x every vLLM the newest Dynamo release does not support yet.
    `releases` are the Dynamo GitHub releases run() already fetched."""
    newest = filter_releases(releases, 1)
    if not newest:
        return []
    pin = release_vllm_pin(get_text_fn(CONTEXT_YAML_URL.format(tag=f"v{newest[0]}")))
    dynamo_sha = get_json_fn(DYNAMO_MAIN_URL, token)["sha"]
    stable = []
    for tag in filter_vllm_releases(get_json_fn(VLLM_RELEASES_URL, token), pin):
        # One tag that cannot be checked is skipped; it must not drop the others.
        try:
            exists = hub_tag_exists(tag, hub_status_fn)
        except RuntimeError as exc:
            print(f"::warning::could not check Docker Hub image {VLLM_IMAGE}:{tag}; skipping: {exc}")
            continue
        if exists:
            stable.append(tag)
        else:
            print(f"::warning::no Docker Hub image {VLLM_IMAGE}:{tag}; skipping")
    nightly = newest_nightly_tag(get_json_fn(HUB_NIGHTLY_URL).get("results", []))
    print(f"Dynamo {newest[0]} ships vLLM {pin}; source builds: {stable + ([nightly] if nightly else [])}")
    return build_source_matrix(dynamo_sha, stable, nightly)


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
    source_targets_fn=None,
) -> list[dict]:
    releases = fetch_releases_fn(token)
    versions = filter_releases(releases, max_versions)
    published = []
    for version in versions:
        if ngc_tag_exists(version, http_get_status_fn):
            published.append(version)
        else:
            print(f"::warning::no NGC image {IMAGE_REPO}:{version}; skipping")
    matrix = [m for m in build_matrix(published) if only_version in ("", m["version"])]

    # Source builds are best effort: a lookup failure must not cost the official scans.
    try:
        builds = (source_targets_fn or (lambda rs: source_targets(rs, token)))(releases)
    except Exception as exc:  # noqa: BLE001
        print(f"::warning::source build discovery failed: {exc}")
        builds = []
    builds = [b for b in builds if only_version in ("", b["version"])]

    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "matrix.json").write_text(json.dumps(matrix, indent=2))
    (out_dir / "builds.json").write_text(json.dumps(builds, indent=2))
    (out_dir / "expected.json").write_text(json.dumps(matrix + builds, indent=2))

    github_output = os.environ.get("GITHUB_OUTPUT")
    if github_output:
        with open(github_output, "a", encoding="utf-8") as fh:
            fh.write(f"matrix={json.dumps({'include': matrix})}\n")
            fh.write(f"builds={json.dumps({'include': builds})}\n")
    return matrix


def main() -> None:
    parser = argparse.ArgumentParser(description="Discover Dynamo vLLM runtime images to scan")
    parser.add_argument("--max-versions", type=int, default=10)
    parser.add_argument("--out-dir", type=Path, required=True)
    parser.add_argument("--token", default=os.environ.get("GITHUB_TOKEN", ""))
    parser.add_argument("--only-version", default="", help="keep only this version, e.g. 1.7.0 or main-vllm-nightly")
    args = parser.parse_args()
    matrix = run(max_versions=args.max_versions, out_dir=args.out_dir, token=args.token,
                 only_version=args.only_version)
    print(f"discovered {len(matrix)} versions")


if __name__ == "__main__":
    main()
