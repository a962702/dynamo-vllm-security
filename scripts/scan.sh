#!/usr/bin/env bash
set -euo pipefail

# Required env vars: IMAGE_REPO, VERSION, VARIANT, GHCR_OWNER, OUT_DIR, SCAN_DATE
# Optional: TAG_SUFFIX (appended to the pushed tag; set on non-default branches)
# Source builds (Dynamo main built in the workflow) also set:
#   SKIP_PULL=1             the image was built locally; check it instead of pulling
#   PATCHED_IMAGE_NAME      ghcr image name (default: derived from IMAGE_REPO)
#   PATCHED_TAG_VERSION     tag stem before the date (default: VERSION)
#   KIND, DYNAMO_COMMIT, VLLM_TAG   provenance recorded in the summary

derive_image_name() {
  local image_repo="$1"
  echo "${image_repo##*/}"
}

build_patched_image_tag() {
  local ghcr_owner="$1" image_name="$2" version="$3" scan_date="$4"
  echo "ghcr.io/${ghcr_owner}/dynamo-vllm-security/${image_name}:${version}-${scan_date}${TAG_SUFFIX:-}"
}

# The pushed tag, honouring the source-build overrides.
patched_tag() {
  local ghcr_owner="$1" image_name="$2" version="$3" scan_date="$4"
  build_patched_image_tag "${ghcr_owner}" "${PATCHED_IMAGE_NAME:-${image_name}}" \
    "${PATCHED_TAG_VERSION:-${version}}" "${scan_date}"
}

json_or_null() {
  if [ -z "$1" ]; then echo "null"; return; fi
  local value="${1//\\/\\\\}"
  value="${value//\"/\\\"}"
  echo "\"${value}\""
}

# "kind", "dynamo_commit" and "vllm_tag" summary fields (no braces).
provenance_fields() {
  echo "\"kind\":$(json_or_null "${KIND:-official}"),\"dynamo_commit\":$(json_or_null "${DYNAMO_COMMIT:-}"),\"vllm_tag\":$(json_or_null "${VLLM_TAG:-}")"
}

# With SKIP_PULL=1 the image comes from a build step, so a missing image means that build failed.
fetch_failure_status() {
  if [ "${SKIP_PULL:-}" = "1" ]; then echo "build_failed"; else echo "pull_failed"; fi
}

# Pull the image, or with SKIP_PULL=1 only check that the local build exists.
fetch_image() {
  if [ "${SKIP_PULL:-}" = "1" ]; then
    docker image inspect "$1" >/dev/null
  else
    docker pull "$1"
  fi
}

now_iso() {
  date -u +%Y-%m-%dT%H:%M:%SZ
}

PATCH_RESULT_PATH=/usr/share/dynamo-vllm-security/patch-result.json

# Disk/memory at each phase: a runner that dies mid-scan leaves no other trace.
log_resources() {
  echo "[resources] $1: disk $(df -h --output=avail / | tail -1 | tr -d ' ') free," \
    "memory $(free -m | awk '/^Mem:/{print $7}')MB available"
}

# Layer 1: OS packages (apt-get upgrade).
write_os_dockerfile() {
  local base="$1" orig_user="$2"
  cat <<EOF
FROM ${base}
USER root
COPY fix-os.sh /tmp/dynamo-vllm-security/fix-os.sh
RUN bash /tmp/dynamo-vllm-security/fix-os.sh && rm -rf /tmp/dynamo-vllm-security
USER ${orig_user}
EOF
}

# Layer 2: Python packages, per the plan from gen_patch.py. The result file stays
# in the image so every patched image records what was changed.
write_python_dockerfile() {
  local base="$1" orig_user="$2"
  cat <<EOF
FROM ${base}
USER root
COPY . /tmp/dynamo-vllm-security
RUN python3 -I /tmp/dynamo-vllm-security/apply_python.py /tmp/dynamo-vllm-security/plan.json ${PATCH_RESULT_PATH} \\
 && rm -rf /tmp/dynamo-vllm-security
USER ${orig_user}
EOF
}

# Every module the original image can import must still import after patching.
# dynamo._core is the Rust extension; *.main are the worker and frontend entry
# points. All of them import without a GPU. cv2: opencv-python and
# opencv-python-headless both install into cv2/, so adding one can break it.
SMOKE_MODULES="vllm dynamo._core dynamo.runtime dynamo.vllm.main dynamo.frontend.main pkg_resources cv2"

# A source build is never released by upstream, so nothing guarantees Dynamo
# main and this vLLM fit together: the build itself must import all of these,
# or it is reported as smoke_failed and not pushed.
BUILD_SMOKE_MODULES="vllm dynamo._core dynamo.runtime dynamo.vllm.main dynamo.frontend.main"

build_imports_ok() {
  local image="$1" module
  for module in ${BUILD_SMOKE_MODULES}; do
    if ! docker run --rm --entrypoint python3 "${image}" -c "import ${module}"; then
      echo "source build cannot import ${module}"
      return 1
    fi
  done
}

# The vLLM release bundled in the image (empty when it can't be read).
vllm_version_of() {
  docker run --rm --entrypoint python3 "$1" \
    -c 'import importlib.metadata as m; print(m.version("vllm"))' 2>/dev/null || true
}

# Tag the patched image for ghcr and push it; prints the tag on success.
# SKIP_PUSH=1 (local runs) tags without pushing.
push_patched_image() {
  local local_tag="$1" remote_tag="$2"
  docker tag "${local_tag}" "${remote_tag}" || return 0
  if [ "${SKIP_PUSH:-}" != "1" ] && ! docker push "${remote_tag}" >&2; then
    return 0
  fi
  echo "${remote_tag}"
}

# OS packages the Python layer removed (python3-pip itself is expected to go).
removed_os_packages() {
  local before="$1" after="$2"
  comm -23 \
    <(docker run --rm --entrypoint dpkg-query "${before}" -W -f '${Package}\n' 2>/dev/null | sort) \
    <(docker run --rm --entrypoint dpkg-query "${after}" -W -f '${Package}\n' 2>/dev/null | sort) \
    | grep -vx 'python3-pip' || true
}

smoke_test() {
  local base="$1" patched="$2" module
  for module in ${SMOKE_MODULES}; do
    if ! docker run --rm --entrypoint python3 "${base}" -c "import ${module}" >/dev/null 2>&1; then
      echo "base image cannot import ${module}; not checked"
      continue
    fi
    if ! docker run --rm --entrypoint python3 "${patched}" -c "import ${module}"; then
      echo "patched image can no longer import ${module}"
      return 1
    fi
  done
}

no_os_packages_removed() {
  local removed
  removed="$(removed_os_packages "$1" "$2")"
  if [ -n "${removed}" ]; then
    echo "Python layer removed OS packages: ${removed}"
    return 1
  fi
}

# Condense apply_python.py's result file into the summary's python_patch field.
summarize_patch_result() {
  python3 -c '
import json, sys
r = json.load(open(sys.argv[1]))
print(json.dumps({
    "upgraded": sum(p["status"] == "upgraded" for p in r["packages"]),
    "failed": r["failed"],
    "blocked": r.get("blocked", 0),
    "pip_removed": r["pip_removed"],
    "skipped": [s["name"] for s in r["skipped"]],
}))' "$1"
}

write_failure_summary() {
  local status="$1"
  cat > "${OUT_DIR}/${SAFE_NAME}.json" <<EOF
{"version":"${VERSION}","variant":"${VARIANT}","image":"${IMAGE}",$(provenance_fields),"vllm_version":${VLLM_VERSION_JSON:-null},"scanned_at":"$(now_iso)","before":null,"after":null,"system_upgrade_ok":null,"python_upgrade_ok":null,"patched_image":null,"status":"${status}"}
EOF
}

main() {
  IMAGE="${IMAGE_REPO}:${VERSION}"
  SAFE_NAME="scan-${VERSION}-${VARIANT}"
  SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
  IMAGE_NAME="$(derive_image_name "${IMAGE_REPO}")"

  : "${SCAN_DATE:?SCAN_DATE is required}"

  mkdir -p "${OUT_DIR}"

  echo "Fetching ${IMAGE}"
  if ! fetch_image "${IMAGE}"; then
    write_failure_summary "$(fetch_failure_status)"
    exit 0
  fi

  VLLM_VERSION="$(vllm_version_of "${IMAGE}")"
  VLLM_VERSION_JSON="null"
  if [ -n "${VLLM_VERSION}" ]; then
    VLLM_VERSION_JSON="\"${VLLM_VERSION}\""
  fi

  if [ "${KIND:-official}" = "source" ] && ! build_imports_ok "${IMAGE}"; then
    write_failure_summary "smoke_failed"
    exit 0
  fi

  log_resources "pulled"
  echo "Scanning ${IMAGE} (before)"
  if ! trivy image --scanners vuln --parallel 1 --timeout 60m --format json -o "${OUT_DIR}/${SAFE_NAME}-before.json" "${IMAGE}"; then
    write_failure_summary "scan_failed"
    exit 0
  fi

  log_resources "scanned before"
  ORIG_USER="$(docker inspect --format '{{.Config.User}}' "${IMAGE}")"
  ORIG_USER="${ORIG_USER:-root}"

  BUILD_DIR="$(mktemp -d)"
  cp -r "${SCRIPT_DIR}/patch/." "${BUILD_DIR}/"

  OS_LOCAL_TAG="dynamo-vllm-security-os:${VARIANT}-${VERSION}"
  PATCHED_LOCAL_TAG="dynamo-vllm-security-patched:${VARIANT}-${VERSION}"
  PATCH_RESULT_FILE="${OUT_DIR}/patch-${VERSION}-${VARIANT}.json"
  SYSTEM_UPGRADE_OK=false
  PYTHON_UPGRADE_OK=false
  PATCH_SUMMARY="null"
  PATCHED_IMAGE=""

  write_os_dockerfile "${IMAGE}" "${ORIG_USER}" > "${BUILD_DIR}/Dockerfile.os"
  if docker build -f "${BUILD_DIR}/Dockerfile.os" -t "${OS_LOCAL_TAG}" "${BUILD_DIR}"; then
    SYSTEM_UPGRADE_OK=true
  else
    docker tag "${IMAGE}" "${OS_LOCAL_TAG}"
  fi

  PLAN_OK=false
  if python3 "${SCRIPT_DIR}/gen_patch.py" --report "${OUT_DIR}/${SAFE_NAME}-before.json" \
       --image "${IMAGE}" --out "${BUILD_DIR}/plan.json"; then
    PLAN_OK=true
  fi

  PYTHON_BASE_TAG="${OS_LOCAL_TAG}"

  # A failed or broken Python layer falls back to the layer below it.
  write_python_dockerfile "${PYTHON_BASE_TAG}" "${ORIG_USER}" > "${BUILD_DIR}/Dockerfile.python"
  if [ "${PLAN_OK}" = true ] \
    && docker build -f "${BUILD_DIR}/Dockerfile.python" -t "${PATCHED_LOCAL_TAG}" "${BUILD_DIR}" \
    && smoke_test "${IMAGE}" "${PATCHED_LOCAL_TAG}" \
    && no_os_packages_removed "${OS_LOCAL_TAG}" "${PATCHED_LOCAL_TAG}"; then
    docker run --rm --entrypoint cat "${PATCHED_LOCAL_TAG}" "${PATCH_RESULT_PATH}" > "${PATCH_RESULT_FILE}"
    PATCH_SUMMARY="$(summarize_patch_result "${PATCH_RESULT_FILE}")"
    if [ "$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["failed"])' "${PATCH_RESULT_FILE}")" = "0" ]; then
      PYTHON_UPGRADE_OK=true
    fi
  else
    echo "Python patch failed; falling back to ${PYTHON_BASE_TAG}"
    docker tag "${PYTHON_BASE_TAG}" "${PATCHED_LOCAL_TAG}"
  fi

  log_resources "patched"
  if trivy image --scanners vuln --parallel 1 --timeout 60m --format json -o "${OUT_DIR}/${SAFE_NAME}-after.json" "${PATCHED_LOCAL_TAG}"; then
    PATCHED_IMAGE="$(push_patched_image "${PATCHED_LOCAL_TAG}" \
      "$(patched_tag "${GHCR_OWNER}" "${IMAGE_NAME}" "${VERSION}" "${SCAN_DATE}")")"
  fi

  BEFORE_COUNTS="$(python3 "${SCRIPT_DIR}/aggregate.py" count-severity "${OUT_DIR}/${SAFE_NAME}-before.json")"
  if [ -f "${OUT_DIR}/${SAFE_NAME}-after.json" ]; then
    AFTER_COUNTS="$(python3 "${SCRIPT_DIR}/aggregate.py" count-severity "${OUT_DIR}/${SAFE_NAME}-after.json")"
  else
    AFTER_COUNTS="null"
  fi

  PATCHED_IMAGE_JSON="null"
  if [ -n "${PATCHED_IMAGE}" ]; then
    PATCHED_IMAGE_JSON="\"${PATCHED_IMAGE}\""
  fi

  cat > "${OUT_DIR}/${SAFE_NAME}.json" <<EOF
{
  "version": "${VERSION}",
  "variant": "${VARIANT}",
  "image": "${IMAGE}",
  $(provenance_fields),
  "vllm_version": ${VLLM_VERSION_JSON},
  "scanned_at": "$(now_iso)",
  "before": ${BEFORE_COUNTS},
  "after": ${AFTER_COUNTS},
  "system_upgrade_ok": ${SYSTEM_UPGRADE_OK},
  "python_upgrade_ok": ${PYTHON_UPGRADE_OK},
  "patched_image": ${PATCHED_IMAGE_JSON},
  "python_patch": ${PATCH_SUMMARY},
  "status": "ok"
}
EOF

  echo "Wrote ${OUT_DIR}/${SAFE_NAME}.json"
}

if [[ "${BASH_SOURCE[0]}" == "${0}" ]]; then
  main "$@"
fi
