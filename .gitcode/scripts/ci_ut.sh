#!/usr/bin/env bash
# Copyright (c) 2026 Huawei Technologies Co., Ltd.
# SPDX-License-Identifier: Apache-2.0
# Run inside the CI image: bash .gitcode/scripts/ci_ut.sh [pytest targets and args]
# UT_SCOPE=unit|gate|full; MEMOS_SKIP_BUILD=1 reuses the build from this job.
# unit/gate cover the mock-only baseline plus the optimization regression
# suites (appended automatically once the optimization PR merges); full runs
# the entire tests directory.
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SOURCE_DIR="$(cd "${MEMOS_SOURCE_DIR:-$SCRIPT_DIR/../..}" && pwd)"
cd "$SOURCE_DIR"
[[ -f pyproject.toml && -d tests ]] || {
    echo 'ERROR: MEMOS_SOURCE_DIR must point to a complete MemOS source tree' >&2; exit 2;
}
export REPORT_DIR="${REPORT_DIR:-$SOURCE_DIR/build/ci-reports}"
mkdir -p "$REPORT_DIR"
REPORT_DIR="$(cd "$REPORT_DIR" && pwd)"
export REPORT_DIR
exec > >(tee "$REPORT_DIR/ut.log") 2>&1
trap 'status=$?; echo "ERROR: UT step failed, line $LINENO, exit code $status"; exit "$status"' ERR

if [[ -z "${UV_PROJECT_ENVIRONMENT:-}" ]]; then
    if [[ -x /opt/memos-venv/bin/python ]]; then
        export UV_PROJECT_ENVIRONMENT=/opt/memos-venv
    else
        export UV_PROJECT_ENVIRONMENT="$SOURCE_DIR/.venv"
    fi
fi
PYTHON="$UV_PROJECT_ENVIRONMENT/bin/python"
export PYTHONPATH="$SOURCE_DIR${PYTHONPATH:+:$PYTHONPATH}"
if [[ "${MEMOS_SKIP_BUILD:-0}" != 1 ]]; then
    MEMOS_SOURCE_DIR="$SOURCE_DIR" bash "$SCRIPT_DIR/ci_build.sh"
fi
[[ -x "$PYTHON" ]] || { echo "ERROR: Python venv missing: $PYTHON" >&2; exit 2; }
"$PYTHON" - <<'PY'
import importlib

for name in ('pytest', 'pytest_asyncio', 'pytest_cov'):
    importlib.import_module(name)
print('UT toolchain ready:', __import__('sys').executable)
PY

# Baseline: mock-only suites that need no external services (neo4j/qdrant
# clients are mocked), taken from the source tree's own lite coverage.
BASE_TARGETS=(
    tests/graph_dbs/test_neo4j_vector_search.py
    tests/graph_dbs/test_search_return_fields.py
    tests/memories/textual/test_tree_searcher.py
)
# Regression suites for the kunpeng-gated optimization PR. They land with the
# optimization PR itself; before that they simply don't exist and the gate
# keeps passing.
OPT_TARGETS=(
    tests/api/test_add_handler.py
    tests/api/test_search_handler_mmr.py
    tests/memories/textual/test_deferred_candidate.py
    tests/test_kunpeng_opt.py
)

if (( $# )); then
    targets=("$@")
else
    case "${UT_SCOPE:-unit}" in
        unit|gate)
            targets=()
            for path in "${BASE_TARGETS[@]}" "${OPT_TARGETS[@]}"; do
                if [[ ! -e "$path" ]]; then
                    echo "skip missing target: $path"
                    continue
                fi
                targets+=("$path")
            done
            (( ${#targets[@]} )) || {
                echo 'ERROR: no runnable test files found' >&2; exit 2;
            }
            if [[ "${UT_SCOPE:-unit}" == gate ]]; then
                # Broader mock coverage for the gate scope.
                for path in tests/graph_dbs tests/memories/textual; do
                    [[ ! -e "$path" ]] || targets+=("$path")
                done
            fi
            ;;
        full)
            targets=(tests)
            ;;
        *) echo 'ERROR: UT_SCOPE must be unit, gate or full' >&2; exit 2 ;;
    esac
fi
workers="${UT_WORKERS:-1}"
[[ "$workers" =~ ^[1-9][0-9]*$ ]] || { echo 'ERROR: UT_WORKERS must be a positive integer' >&2; exit 2; }
pytest_args=(-o addopts='' -q)
if (( workers > 1 )); then
    pytest_args+=(-n "$workers" --dist=loadscope)
fi
"$PYTHON" -m pytest "${pytest_args[@]}" \
    --junitxml="$REPORT_DIR/junit.xml" \
    --cov=memos \
    --cov-report="xml:$REPORT_DIR/coverage.xml" \
    --cov-report="html:$REPORT_DIR/htmlcov" --cov-report=term:skip-covered \
    "${targets[@]}"
echo "UT verification passed: $REPORT_DIR/junit.xml"
