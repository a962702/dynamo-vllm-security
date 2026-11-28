#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
source "${SCRIPT_DIR}/../scripts/scan.sh"

fail=0

assert_eq() {
  local expected="$1" actual="$2" desc="$3"
  if [ "${expected}" != "${actual}" ]; then
    echo "FAIL: ${desc}: expected '${expected}', got '${actual}'"
    fail=1
  else
    echo "PASS: ${desc}"
  fi
}

assert_eq "vllm-runtime" "$(derive_image_name "nvcr.io/nvidia/ai-dynamo/vllm-runtime")" \
  "derive_image_name strips registry and namespace"

assert_eq \
  "ghcr.io/a962702/dynamo-vllm-security/vllm-runtime:1.7.0-20261128" \
  "$(build_patched_image_tag "a962702" "vllm-runtime" "1.7.0" "20261128")" \
  "build_patched_image_tag composes the dynamo-vllm-security ghcr path"
assert_eq \
  "ghcr.io/a962702/dynamo-vllm-security/vllm-runtime:1.7.0-20261128-test" \
  "$(TAG_SUFFIX=-test build_patched_image_tag "a962702" "vllm-runtime" "1.7.0" "20261128")" \
  "build_patched_image_tag appends TAG_SUFFIX"

assert_eq "USER dynamo" "$(write_os_dockerfile img dynamo | tail -1)" "OS layer restores the original user"
assert_eq "USER dynamo" "$(write_python_dockerfile img dynamo | tail -1)" "Python layer restores the original user"
assert_eq "/usr/share/dynamo-vllm-security/patch-result.json" "${PATCH_RESULT_PATH}" "patch result path"
assert_eq "vllm dynamo._core dynamo.runtime dynamo.vllm.main dynamo.frontend.main pkg_resources" \
  "${SMOKE_MODULES}" "smoke modules cover vLLM and the Dynamo worker/frontend"

assert_eq "0.33.0" "$(docker() { echo "0.33.0"; }; vllm_version_of img)" "vllm_version_of prints the installed vLLM"
assert_eq "" "$(docker() { echo "ModuleNotFoundError" >&2; return 1; }; vllm_version_of img)" \
  "vllm_version_of prints nothing when vLLM is missing"

push_log="$(mktemp)"
assert_eq "ghcr.io/o/r:t" \
  "$(docker() { echo "$*" >> "${push_log}"; }; SKIP_PUSH=1 push_patched_image local:t ghcr.io/o/r:t)" \
  "push_patched_image keeps the tag with SKIP_PUSH=1"
assert_eq "tag local:t ghcr.io/o/r:t" "$(cat "${push_log}")" "SKIP_PUSH=1 tags but never pushes"
: > "${push_log}"
assert_eq "" "$(docker() { [ "$1" != push ]; }; push_patched_image local:t ghcr.io/o/r:t)" \
  "push_patched_image prints nothing when the push fails"
rm -f "${push_log}"

out_dir="$(mktemp -d)"
( OUT_DIR="${out_dir}" SAFE_NAME=s VERSION=1.7.0 VARIANT=gpu IMAGE=i write_failure_summary pull_failed )
assert_eq "None ok" \
  "$(python3 -c 'import json,sys; d=json.load(open(sys.argv[1])); print(d["vllm_version"], "ok" if "vllm_version" in d else "missing")' "${out_dir}/s.json")" \
  "failure summary is valid JSON with a null vllm_version"
rm -rf "${out_dir}"

if grep -q -- "--pkg-types" "${SCRIPT_DIR}/../scripts/scan.sh"; then
  echo "FAIL: scan.sh must not restrict --pkg-types (Trivy should scan every package type)"
  fail=1
else
  echo "PASS: scan.sh does not restrict --pkg-types"
fi

os_dockerfile="$(write_os_dockerfile "vllm/vllm-openai:v0.32.0" "vllm")"
assert_eq "FROM vllm/vllm-openai:v0.32.0" "$(echo "${os_dockerfile}" | head -1)" \
  "write_os_dockerfile builds on the original image"
assert_eq "USER vllm" "$(echo "${os_dockerfile}" | tail -1)" \
  "write_os_dockerfile restores the original user"

py_dockerfile="$(write_python_dockerfile "dynamo-vllm-security-os:gpu-1.7.0" "root")"
assert_eq "FROM dynamo-vllm-security-os:gpu-1.7.0" "$(echo "${py_dockerfile}" | head -1)" \
  "write_python_dockerfile builds on the OS-patched image"
if echo "${py_dockerfile}" | grep -q "apply_python.py /tmp/dynamo-vllm-security/plan.json ${PATCH_RESULT_PATH}"; then
  echo "PASS: write_python_dockerfile runs apply_python.py with the plan and result path"
else
  echo "FAIL: write_python_dockerfile does not run apply_python.py as expected"
  fail=1
fi

result_file="$(mktemp)"
cat > "${result_file}" <<'JSON'
{"packages": [{"name": "certifi", "status": "upgraded"}, {"name": "uv", "status": "upgraded"},
              {"name": "x", "status": "failed"}, {"name": "y", "status": "already"}],
 "failed": 1, "blocked": 2, "pip_removed": true, "skipped": [{"name": "lmcache", "reason": "r"}]}
JSON
assert_eq '{"upgraded": 2, "failed": 1, "blocked": 2, "pip_removed": true, "skipped": ["lmcache"]}' \
  "$(summarize_patch_result "${result_file}")" \
  "summarize_patch_result condenses the in-image result file"
rm -f "${result_file}"

for fn in write_source_dockerfile build_source_wheel source_build_ok source_build_name; do
  if declare -F "${fn}" >/dev/null; then
    echo "FAIL: ${fn} should be removed (no source builds)"
    fail=1
  else
    echo "PASS: ${fn} removed"
  fi
done

exit ${fail}
