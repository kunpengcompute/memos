#!/bin/bash
set -euo pipefail

export UV_INDEX_URL=https://repo.huaweicloud.com/repository/pypi/simple
export UV_DEFAULT_INDEX=https://repo.huaweicloud.com/repository/pypi/simple
export UV_HTTP_TIMEOUT=600
export UV_HTTP_RETRIES=5
export MEMOS_SKIP_UV_SYNC=1   # deps synced by setup_deps
git clone https://github.com/MemTensor/MemOS.git MemOS_sourcecode
cd MemOS_sourcecode
git checkout tags/v2.0.33
git apply --check ../patches/MemOS_V2.0.33/kunpeng950-memory-path-optimization.patch
git apply ../patches/MemOS_V2.0.33/kunpeng950-memory-path-optimization.patch
cd -