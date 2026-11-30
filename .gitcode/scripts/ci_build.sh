#!/bin/bash
set -euo pipefail
ln -sfn /opt/memos-venv .venv
uv sync --frozen --inexact --no-install-project \
--extra tree-mem --extra mem-scheduler --extra mem-user \
--extra mem-reader --extra pref-mem --extra skill-mem
export UV_INDEX_URL=https://repo.huaweicloud.com/repository/pypi/simple
export UV_DEFAULT_INDEX=https://repo.huaweicloud.com/repository/pypi/simple
export UV_HTTP_TIMEOUT=600
export UV_HTTP_RETRIES=5
export MEMOS_SKIP_UV_SYNC=1   # deps synced by setup_deps