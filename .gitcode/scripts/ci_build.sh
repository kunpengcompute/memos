#!/usr/bin/env bash
# Copyright (c) 2026 Huawei Technologies Co., Ltd.
# SPDX-License-Identifier: Apache-2.0
# Run inside the CI image: bash .gitcode/scripts/ci_build.sh
# MEMOS_SOURCE_DIR: source tree to build; UV_PROJECT_ENVIRONMENT: target venv;
# REPORT_DIR: artifacts directory. MEMOS_SKIP_UV_SYNC=1 reuses deps synced by
# the pipeline.
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SOURCE_DIR="$(cd "${MEMOS_SOURCE_DIR:-$SCRIPT_DIR/../..}" && pwd)"
cd "$SOURCE_DIR"
[[ -f pyproject.toml && -d src/memos && -f uv.lock ]] || {
    echo 'ERROR: MEMOS_SOURCE_DIR must point to a complete MemOS source tree' >&2; exit 2;
}
REPORT_DIR="${REPORT_DIR:-$SOURCE_DIR/build/ci-reports}"
mkdir -p "$REPORT_DIR"
REPORT_DIR="$(cd "$REPORT_DIR" && pwd)"
exec > >(tee "$REPORT_DIR/build.log") 2>&1
trap 'status=$?; echo "ERROR: build step failed, line $LINENO, exit code $status"; exit "$status"' ERR

if [[ -z "${UV_PROJECT_ENVIRONMENT:-}" ]]; then
    if [[ -x /opt/memos-venv/bin/python ]]; then
        export UV_PROJECT_ENVIRONMENT=/opt/memos-venv
    else
        export UV_PROJECT_ENVIRONMENT="$SOURCE_DIR/.venv"
    fi
fi
PYTHON="$UV_PROJECT_ENVIRONMENT/bin/python"
export UV_LINK_MODE=copy UV_NO_PROGRESS=1

for tool in uv git; do
    command -v "$tool" >/dev/null || { echo "ERROR: missing tool $tool" >&2; exit 2; }
done
uv --version
git --version
if [[ "${MEMOS_SKIP_UV_SYNC:-0}" != 1 ]]; then
    # Runtime deps pinned by uv.lock; --inexact keeps the pre-warm venv intact.
    uv sync --frozen --inexact --no-install-project \
        --extra tree-mem --extra mem-scheduler --extra mem-user \
        --extra mem-reader --extra pref-mem --extra skill-mem
fi
[[ -x "$PYTHON" ]] || { echo "ERROR: Python venv missing: $PYTHON" >&2; exit 2; }
# Ensure the build backend and test toolchain exist. The CI image pre-warms
# them into /opt/memos-venv; reinstall when running outside that image.
uv pip install --python "$PYTHON" --quiet \
    "poetry-core>=1.9" "pytest>=8.3" "pytest-asyncio>=0.23" "pytest-cov>=6.1" "pytest-xdist>=3.6" \
    "tomli>=2; python_version < '3.11'"
"$PYTHON" - <<'PY'
import importlib.util
import sys

try:
    import tomllib
except ModuleNotFoundError:  # Python 3.10, still supported by pyproject
    import tomli as tomllib

assert sys.version_info >= (3, 10), 'CI image requires Python >= 3.10'
required = ('poetry.core', 'pytest', 'pytest_asyncio', 'pytest_cov')
missing = [name for name in required if importlib.util.find_spec(name) is None]
assert not missing, f'CI venv missing build/test deps: {missing}'
print('Python:', sys.executable, sys.version.split()[0])
print('Build backend:', tomllib.load(open('pyproject.toml', 'rb'))['build-system'])
PY

# Editable install (poetry-core backend) so imports below resolve to this tree.
uv pip install --python "$PYTHON" --no-deps --reinstall --editable .
# Package the wheel and verify it contains the memos package.
uv build --python "$PYTHON" --wheel --out-dir "$REPORT_DIR/wheels"
export PYTHONPATH="$SOURCE_DIR${PYTHONPATH:+:$PYTHONPATH}"
"$PYTHON" - "$SOURCE_DIR" "$REPORT_DIR" <<'PY'
import json
import sys
import zipfile
from pathlib import Path

import memos

root, reports = map(Path, sys.argv[1:])
assert Path(memos.__file__).resolve().parent == root / 'src' / 'memos'
# The distribution name is MemoryOS, so poetry-core emits memoryos-*.whl.
wheels = sorted((reports / 'wheels').glob('*.whl'), key=lambda p: p.stat().st_mtime)
assert wheels, 'no MemOS wheel produced'
with zipfile.ZipFile(wheels[-1]) as wheel:
    names = wheel.namelist()
    assert any(n == 'memos/__init__.py' for n in names), 'wheel missing the memos package'
summary = {
    'source': str(root),
    'python': sys.version.split()[0],
    'version': getattr(memos, '__version__', 'unknown'),
    'wheel': str(wheels[-1]),
    'native_checks': ['import memos', 'wheel contains memos package'],
}
(reports / 'build-result.json').write_text(json.dumps(summary, ensure_ascii=False, indent=2) + '\n')
print(json.dumps(summary, ensure_ascii=False, indent=2))
PY
echo "build verification passed: $REPORT_DIR"
