# Dynamo vLLM Image Security Scanner

Automated daily security scanning and patching of the official
[NVIDIA Dynamo](https://github.com/ai-dynamo/dynamo) vLLM runtime image,
[`nvcr.io/nvidia/ai-dynamo/vllm-runtime`](https://catalog.ngc.nvidia.com/orgs/nvidia/teams/ai-dynamo/containers/vllm-runtime).
Each day this pipeline:

1. Finds the 10 newest stable Dynamo releases (GitHub releases of
   `ai-dynamo/dynamo` tagged `vX.Y.Z`, ordered by version, not publish date)
   and keeps those whose `X.Y.Z` tag is published on NGC. Only the amd64
   image is scanned; `-efa` variants and model early-access builds
   (`1.7.0-kimi-...-dev.1`) are left out.
2. Scans each image with [Trivy](https://github.com/aquasecurity/trivy) —
   OS packages and Python packages — and records the bundled vLLM version.
3. Patches the image in two layers and rescans the result:
   - OS: `apt-get upgrade`.
   - Python (`scripts/gen_patch.py` → `scripts/patch/apply_python.py`): each
     package Trivy reports with a fixed version is upgraded to the smallest
     fixed version, one package at a time, with every other installed package
     pinned to its current version. The Dynamo stack is never moved:
     `ai-dynamo`, `ai-dynamo-runtime`, `nixl*`, `vllm`, `vllm-omni`, `torch`,
     `flashinfer-*`, `transformers`, `tokenizers`, `lmcache`, `modelexpress`,
     `deep-ep`, `gpu-memory-service` and anything not installed from an index.
     CVEs in vendored copies are fixed through the parent (setuptools →
     80.10.2; pip is removed because the image manages packages with uv).
   - If the Python layer fails to build, or the patched image can no longer
     import `vllm`, `dynamo._core`, `dynamo.runtime`, `dynamo.vllm.main`,
     `dynamo.frontend.main` or `pkg_resources`, the image without that layer
     is published instead (`python_upgrade_ok: false`). What was changed is
     recorded in the image at `/usr/share/dynamo-vllm-security/patch-result.json`.
   - The image keeps its original user (`dynamo`, UID 1000), entrypoint and
     working directory.
4. Publishes the before/after vulnerability counts and pushes patched images to
   `ghcr.io/<owner>/dynamo-vllm-security/vllm-runtime:<X.Y.Z>-<scan-date>`
   (scan-date is a UTC `YYYYMMDD` stamp).

The tag starts with the Dynamo version on purpose: the Dynamo Kubernetes
operator infers the runtime version from the image tag's semver, so
`1.7.0-20261128` resolves to runtime `1.7.0` and no `runtimeVersionOverride`
is needed in a DynamoGraphDeployment.

The [dashboard](https://a962702.github.io/dynamo-vllm-security/) shows every
patched image with a copyable `docker pull` command and the vLLM version it
bundles, the findings trend per version, the complete per-image report for any
of the last 7 scanned days, and a prompt you can paste into an LLM to draft an
impact assessment deck for your security team.

Patched images are best-effort security artifacts, not builds supported by
NVIDIA — functional correctness is not guaranteed.

## Source builds: Dynamo main with newer vLLM

Dynamo releases lag vLLM. Each day the pipeline also builds Dynamo `main` from
source (upstream `container/render.py --framework vllm --target runtime`) for
every vLLM the newest Dynamo release does not ship yet:

- the stable vLLM releases (`vX.Y.Z`) newer than the version pinned in that
  release's `container/context.yaml`, at most 3, and only once
  `vllm/vllm-openai:<tag>` is on Docker Hub — a version drops out as soon as a
  Dynamo release supports it;
- the newest vLLM nightly (`vllm/vllm-openai:nightly-<sha>`).

Each build goes through the same scan, patch and rescan steps and is pushed to
`ghcr.io/<owner>/dynamo-vllm-security/vllm-runtime-main:vllm<X.Y.Z>-<dynamo sha7>-<scan-date>`
(nightly: `vllm-nightly-<vllm sha7>-<dynamo sha7>-<scan-date>`). These are
unofficial combinations: they are only checked to import vLLM and the Dynamo
worker and frontend, never run on a GPU. Their tags are not semver, so a
DynamoGraphDeployment using one needs `runtimeVersionOverride` set to the
Dynamo version `main` is working towards.

## Running locally

```bash
python3 -m venv .venv && .venv/bin/pip install -r requirements-dev.txt
.venv/bin/python -m pytest -q && bash tests/test_scan_sh.sh

# Scan and patch one version without pushing. Needs Docker, Trivy and about 120 GB free:
# the ~40 GB image, a second copy in the BuildKit cache, and Trivy's ~40 GB image export
# in TMPDIR (point TMPDIR at a real disk when /tmp is a small tmpfs).
mkdir -p $HOME/.cache/dvs-tmp && TMPDIR=$HOME/.cache/dvs-tmp IMAGE_REPO=nvcr.io/nvidia/ai-dynamo/vllm-runtime VERSION=1.7.0 VARIANT=gpu \
GHCR_OWNER=<owner> OUT_DIR=scan-out SCAN_DATE=$(date -u +%Y%m%d) \
TAG_SUFFIX=-local SKIP_PUSH=1 ./scripts/scan.sh
```

The workflow (`.github/workflows/scan.yml`) is started daily by an external
scheduler through the `workflow_dispatch` API. Start it by hand with
`only_version` to test a single image on a branch; branch runs push `-test`
tags and never publish the dashboard.

## Latest Scan Summary

<!-- scan-summary:start -->

_Last scanned: 2026-12-09T01:27:20Z_ · [Full dashboard](https://a962702.github.io/dynamo-vllm-security/)

| Dynamo | vLLM | Before (C/H/M/L/U) | After (C/H/M/L/U) | Status | Patched Image |
|---|---|---|---|---|---|
| 1.7.1 | 0.33.0 | 78/1142/2283/2320/4 | 39/474/1082/994/4 | ok | ghcr.io/a962702/dynamo-vllm-security/vllm-runtime:1.7.1-20261209 |
| 1.7.0 | 0.33.0 | 78/1142/2295/2320/4 | 39/474/1090/995/4 | ok | ghcr.io/a962702/dynamo-vllm-security/vllm-runtime:1.7.0-20261209 |
| 1.6.2 | 0.31.0 | 97/1423/2713/2809/4 | 41/487/1167/1015/4 | ok | ghcr.io/a962702/dynamo-vllm-security/vllm-runtime:1.6.2-20261209 |
| 1.6.1 | 0.31.0 | 97/1432/2715/2815/4 | 41/491/1167/1015/4 | ok | ghcr.io/a962702/dynamo-vllm-security/vllm-runtime:1.6.1-20261209 |
| 1.6.0 | 0.31.0 | 108/1498/2790/2819/4 | 46/532/1226/1021/4 | ok | ghcr.io/a962702/dynamo-vllm-security/vllm-runtime:1.6.0-20261209 |
| 1.5.1 | 0.28.0 | 126/1705/3279/2957/4 | 52/615/1321/1024/4 | ok | ghcr.io/a962702/dynamo-vllm-security/vllm-runtime:1.5.1-20261209 |
| 1.5.0 | 0.28.0 | 126/1707/3279/2967/4 | 52/616/1321/1029/4 | ok | ghcr.io/a962702/dynamo-vllm-security/vllm-runtime:1.5.0-20261209 |
| 1.4.2 | 0.26.0 | 124/1692/3298/2985/4 | 51/605/1313/1033/4 | ok | ghcr.io/a962702/dynamo-vllm-security/vllm-runtime:1.4.2-20261209 |
| 1.4.1 | 0.26.0 | 124/1692/3302/2991/4 | 51/605/1315/1036/4 | ok | ghcr.io/a962702/dynamo-vllm-security/vllm-runtime:1.4.1-20261209 |
| 1.4.0 | 0.26.0 | 124/1692/3302/2991/4 | 51/605/1315/1036/4 | ok | ghcr.io/a962702/dynamo-vllm-security/vllm-runtime:1.4.0-20261209 |

### Source builds (Dynamo main)

_Unofficial combination: import-tested only, not verified on GPU._

| Dynamo commit | vLLM | Before (C/H/M/L/U) | After (C/H/M/L/U) | Status | Patched Image |
|---|---|---|---|---|---|
| main@d3e3c45 | v0.35.0 | - | - | build_failed | - |
| main@d3e3c45 | 0.34.0 | 44/608/1592/1292/4 | 39/471/1069/992/4 | ok | ghcr.io/a962702/dynamo-vllm-security/vllm-runtime-main:vllm0.34.0-d3e3c45-20261209 |
| main@d3e3c45 | nightly-f07ca06331e194be6b7ef56504f38a0f258535ee | - | - | build_failed | - |

<!-- scan-summary:end -->
