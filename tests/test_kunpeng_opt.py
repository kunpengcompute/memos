"""Kunpeng optimization master switch (MEMOS_KUNPENG_OPT) semantics tests.

Gating contract for the four self-developed optimizations:
- The switch requires BOTH an explicit truthy MEMOS_KUNPENG_OPT value AND
  an aarch64/arm64 architecture; it defaults to off.
- On AMD/x86 the switch has no effect even when set explicitly
  (negative control).
- The per-optimization gate behavior is asserted in each module's test
  file:
    tests/api/test_add_handler.py (feedback validator)
    tests/api/test_search_handler_mmr.py (MMR dedup)
    tests/memories/textual/test_deferred_candidate.py (deferred materialization)
    tests/memories/textual/test_tree_searcher.py (sort-and-trim fast path)
"""

import pytest

from memos import _kunpeng_opt


def _arm_on(monkeypatch):
    monkeypatch.setattr(_kunpeng_opt, "is_kunpeng", lambda: True)


def test_default_off_even_on_arm(monkeypatch):
    """Default off: without the env var the switch stays off even on ARM."""
    monkeypatch.delenv(_kunpeng_opt._ENV, raising=False)
    _arm_on(monkeypatch)
    assert not _kunpeng_opt.requested()
    assert not _kunpeng_opt.enabled()


def test_enabled_requires_arm_arch(monkeypatch):
    """Enabling requires both an explicit opt-in and an ARM64 architecture."""
    monkeypatch.setenv(_kunpeng_opt._ENV, "1")
    assert _kunpeng_opt.requested()
    _arm_on(monkeypatch)
    assert _kunpeng_opt.enabled()


def test_disabled_on_x86_even_when_requested(monkeypatch):
    """AMD/x86 negative control: MEMOS_KUNPENG_OPT has no effect when set
    explicitly.

    Real call chain: requested() is True, but is_kunpeng() evaluates the
    real platform.machine() to False, so the master gate stays off.
    """
    monkeypatch.setenv(_kunpeng_opt._ENV, "1")
    for machine in ("x86_64", "AMD64", "amd64", "x64", "i386", "i686", ""):
        monkeypatch.setattr(_kunpeng_opt.platform, "machine", lambda m=machine: m)
        assert _kunpeng_opt.requested() is True, machine
        assert _kunpeng_opt.is_kunpeng() is False, machine
        assert _kunpeng_opt.enabled() is False, machine


def test_arm_arch_detection(monkeypatch):
    """Architecture detection: aarch64/arm64 match (case/whitespace tolerant); others don't."""
    for machine, expected in (
        ("aarch64", True),
        ("arm64", True),
        ("ARM64 ", True),
        (" AArch64", True),
        ("x86_64", False),
        ("amd64", False),
        ("", False),
        ("riscv64", False),
    ):
        monkeypatch.setattr(_kunpeng_opt.platform, "machine", lambda m=machine: m)
        assert _kunpeng_opt.is_kunpeng() is expected, machine


@pytest.mark.parametrize(
    "value,expected",
    [
        ("1", True),
        ("true", True),
        ("True", True),
        ("ON", True),
        (" yes ", True),
        ("enable", True),
        ("Enabled", True),
        ("", False),
        ("0", False),
        ("false", False),
        ("off", False),
        ("no", False),
        ("1x", False),
        ("undefined", False),
    ],
)
def test_on_value_parsing(monkeypatch, value, expected):
    """On-value parsing: only 1/true/on/yes/enable(d) are accepted (case/whitespace tolerant)."""
    _arm_on(monkeypatch)
    monkeypatch.setenv(_kunpeng_opt._ENV, value)
    assert _kunpeng_opt.requested() is expected
    assert _kunpeng_opt.enabled() is expected


def test_env_var_name():
    """Env var name is MEMOS_KUNPENG_OPT, aligned with the OpenViking master switch."""
    assert _kunpeng_opt._ENV == "MEMOS_KUNPENG_OPT"
