#!/bin/bash
set -euo pipefail
ln -sfn /opt/memos-venv .venv
uv sync --frozen --inexact --no-install-project \
--extra tree-mem --extra mem-scheduler --extra mem-user \
--extra mem-reader --extra pref-mem --extra skill-mem