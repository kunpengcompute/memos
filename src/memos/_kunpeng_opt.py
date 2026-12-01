# Copyright (c) 2026 Beijing Volcano Engine Technology Co., Ltd.
# SPDX-License-Identifier: AGPL-3.0
"""Kunpeng (aarch64) optimization master switch.

The four self-developed optimizations listed below activate only when
both gates pass: an explicit truthy MEMOS_KUNPENG_OPT value AND an
aarch64/arm64 architecture.

  - Add path: build the add feedback message validator schema once at
    import instead of per request
    (memos.api.handlers.add_handler)
  - Search API: remove the per-round redundant rescans from the MMR
    dedup selection loop
    (memos.api.handlers.search_handler)
  - Retrieval: defer candidate materialization in the plugin retrieval
    path (materialize only the final survivors)
    (memos.memories.textual.tree_text_memory.retrieval.recall / searcher)
  - Retrieval: write the final score in place via ``model_copy`` for
    items already carrying Searched metadata
    (searcher._sort_and_trim)

Default off. On x86 the switch stays off even when the variable is set
explicitly.
"""

import os
import platform


_ENV = "MEMOS_KUNPENG_OPT"
_ON_VALUES = {"1", "true", "on", "yes", "enable", "enabled"}
_ARM_ARCHES = {"aarch64", "arm64"}


def requested() -> bool:
    """Return True if the switch was explicitly requested via the env var."""
    return os.getenv(_ENV, "").strip().lower() in _ON_VALUES


def is_kunpeng() -> bool:
    """Return True when running on an ARM64 host (e.g. Kunpeng 950)."""
    return platform.machine().strip().lower() in _ARM_ARCHES


def enabled() -> bool:
    """Master gate: require both the ARM64 architecture and an explicit opt-in."""
    return requested() and is_kunpeng()
