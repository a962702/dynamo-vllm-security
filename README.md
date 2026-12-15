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

_Last scanned: 2026-12-15T01:36:21Z_ · [Full dashboard](https://a962702.github.io/dynamo-vllm-security/)

| Dynamo | vLLM | Before (C/H/M/L/U) | After (C/H/M/L/U) | Status | Patched Image |
|---|---|---|---|---|---|
| 1.7.1 | 0.33.0 | 81/1230/2604/2441/34 | 42/550/1352/1115/34 | ok | ghcr.io/a962702/dynamo-vllm-security/vllm-runtime:1.7.1-20261215 |
| 1.7.0 | 0.33.0 | 81/1230/2616/2441/34 | 42/550/1362/1116/34 | ok | ghcr.io/a962702/dynamo-vllm-security/vllm-runtime:1.7.0-20261215 |
| 1.6.2 | 0.31.0 | 100/1512/3044/2930/34 | 44/564/1454/1136/34 | ok | ghcr.io/a962702/dynamo-vllm-security/vllm-runtime:1.6.2-20261215 |
| 1.6.1 | 0.31.0 | 100/1521/3046/2936/34 | 44/568/1454/1136/34 | ok | ghcr.io/a962702/dynamo-vllm-security/vllm-runtime:1.6.1-20261215 |
| 1.6.0 | 0.31.0 | 111/1587/3121/2940/30 | 49/609/1513/1142/30 | ok | ghcr.io/a962702/dynamo-vllm-security/vllm-runtime:1.6.0-20261215 |
| 1.5.1 | 0.28.0 | 129/1794/3610/3078/30 | 55/692/1608/1145/30 | ok | ghcr.io/a962702/dynamo-vllm-security/vllm-runtime:1.5.1-20261215 |
| 1.5.0 | 0.28.0 | 129/1796/3610/3088/30 | 55/693/1608/1150/30 | ok | ghcr.io/a962702/dynamo-vllm-security/vllm-runtime:1.5.0-20261215 |
| 1.4.2 | 0.26.0 | 127/1781/3629/3106/30 | 54/682/1600/1153/30 | ok | ghcr.io/a962702/dynamo-vllm-security/vllm-runtime:1.4.2-20261215 |
| 1.4.1 | 0.26.0 | 127/1781/3633/3112/30 | 54/682/1602/1156/30 | ok | ghcr.io/a962702/dynamo-vllm-security/vllm-runtime:1.4.1-20261215 |
| 1.4.0 | 0.26.0 | 127/1781/3633/3112/30 | 54/682/1602/1156/30 | ok | ghcr.io/a962702/dynamo-vllm-security/vllm-runtime:1.4.0-20261215 |

### Source builds (Dynamo main)

_Unofficial combination: import-tested only, not verified on GPU._

| Dynamo commit | vLLM | Before (C/H/M/L/U) | After (C/H/M/L/U) | Status | Patched Image |
|---|---|---|---|---|---|
| main@474350c | 0.35.0 | 42/547/1264/1151/34 | 42/546/1207/1111/34 | ok | ghcr.io/a962702/dynamo-vllm-security/vllm-runtime-main:vllm0.35.0-474350c-20261215 |
| main@474350c | v0.34.0 | - | - | build_failed | - |
| main@474350c | nightly-44d15cc43dd72c1ef9eca8e37ff08704897eb7b8 | - | - | build_failed | - |

<!-- scan-summary:end -->
