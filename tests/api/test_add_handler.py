"""Unit tests for the AddHandler message validator and feedback flow.

Covers the module-level ``_check_messages`` validator (its pydantic schema is
built once at import time) and the add/feedback routing of
``handle_add_memories``.
"""

from unittest.mock import MagicMock

import pytest

from pydantic import ValidationError, validate_call

from memos.api.handlers.add_handler import AddHandler, _check_messages
from memos.api.handlers.base_handler import HandlerDependencies
from memos.api.product_models import APIADDRequest
from memos.types import MessageList


VALID_MESSAGES = [
    {"role": "system", "content": "You are a helpful assistant."},
    {"role": "user", "content": "I am learning ggplot2 in R."},
    {"role": "assistant", "content": "Great! What would you like to know?"},
]


@pytest.fixture
def add_handler():
    """AddHandler with mocked dependencies and a mocked cube view."""
    deps = HandlerDependencies(
        naive_mem_cube=MagicMock(),
        mem_reader=MagicMock(),
        mem_scheduler=MagicMock(),
        feedback_server=MagicMock(),
    )
    handler = AddHandler(deps)
    handler.cube_view = MagicMock()
    handler._build_cube_view = MagicMock(return_value=handler.cube_view)
    return handler


class TestModuleLevelValidator:
    def test_accepts_valid_messages(self):
        _check_messages(VALID_MESSAGES)
        _check_messages([])  # an empty list is still a valid MessageList

    def test_rejects_invalid_messages(self):
        with pytest.raises(ValidationError):
            _check_messages([{"role": "bogus", "content": 12345}])
        with pytest.raises(ValidationError):
            _check_messages("not-a-list")

    def test_matches_legacy_per_request_validator(self):
        """The shared validator behaves exactly like a freshly built one."""

        # Replica of the pre-change pattern: validator defined (and its
        # schema rebuilt) at call time.
        @validate_call
        def legacy_check(messages: MessageList) -> None:
            pass

        battery = [
            VALID_MESSAGES,
            [],
            [{"role": "user", "content": "single"}],
            [{"role": "bogus", "content": 12345}],
            [{"content": "missing role"}],
            [{"role": "user"}],  # missing content
            "not-a-list",
            [None],
            [123],
        ]
        for case in battery:
            legacy_rejected = _raises_validation_error(legacy_check, case)
            module_rejected = _raises_validation_error(_check_messages, case)
            assert legacy_rejected == module_rejected, f"behavior differs for {case!r}"


def _raises_validation_error(func, value) -> bool:
    try:
        func(value)
    except ValidationError:
        return True
    return False


class TestHandleAddMemoriesRouting:
    def test_feedback_flow_with_valid_messages(self, add_handler):
        add_req = APIADDRequest(
            user_id="u1",
            is_feedback=True,
            chat_history=[{"role": "assistant", "content": "prior answer"}],
            messages=[{"role": "user", "content": "please fix that memory"}],
        )
        process_record = {"records": ["r1"]}
        add_handler.cube_view.feedback_memories.return_value = process_record

        response = add_handler.handle_add_memories(add_req)

        assert response.message == "Memory feedback successfully"
        assert response.data == [process_record]
        add_handler.cube_view.feedback_memories.assert_called_once()
        add_handler.cube_view.add_memories.assert_not_called()
        feedback_req = add_handler.cube_view.feedback_memories.call_args[0][0]
        assert feedback_req.feedback_content == "please fix that memory"
        assert feedback_req.history == [{"role": "assistant", "content": "prior answer"}]

    def test_feedback_failure_falls_back_to_regular_add(self, add_handler):
        """Exceptions inside the feedback branch degrade to the add path."""
        add_req = APIADDRequest(
            user_id="u1",
            is_feedback=True,
            chat_history=[{"role": "assistant", "content": "prior"}],
            messages=[{"role": "assistant", "content": "still no user message"}],
        )
        add_handler.cube_view.add_memories.return_value = ["added"]

        response = add_handler.handle_add_memories(add_req)

        # No user-role message -> the feedback branch raises internally,
        # is caught, and the request is handled as a regular add.
        assert response.message == "Memory added successfully"
        assert response.data == ["added"]
        add_handler.cube_view.feedback_memories.assert_not_called()
        add_handler.cube_view.add_memories.assert_called_once()

    def test_non_feedback_add_unchanged(self, add_handler):
        add_req = APIADDRequest(
            user_id="u1",
            messages=[{"role": "user", "content": "hello"}],
        )
        add_handler.cube_view.add_memories.return_value = ["added"]

        response = add_handler.handle_add_memories(add_req)

        assert response.message == "Memory added successfully"
        assert response.data == ["added"]
        add_handler.cube_view.add_memories.assert_called_once()
        add_handler.cube_view.feedback_memories.assert_not_called()


class TestKunpengOptGate:
    """Feedback validator gate: schema rebuilt per request vs built once."""

    @staticmethod
    def _feedback_req():
        return APIADDRequest(
            user_id="u1",
            is_feedback=True,
            chat_history=[{"role": "assistant", "content": "prior answer"}],
            messages=[{"role": "user", "content": "please fix that memory"}],
        )

    @staticmethod
    def _count_validator_builds(monkeypatch):
        """Count validators newly built via validate_call within a request."""
        import memos.api.handlers.add_handler as add_handler_module

        build_names = []
        real = add_handler_module.validate_call

        def counting(fn):
            build_names.append(fn.__name__)
            return real(fn)

        monkeypatch.setattr(add_handler_module, "validate_call", counting)
        return build_names

    @pytest.mark.parametrize(
        "machine,opt,expected_builds",
        [("x86_64", "1", 2), ("aarch64", "0", 2), ("aarch64", "1", 0)],
    )
    def test_regular_add_validator_gate(
        self, add_handler, monkeypatch, machine, opt, expected_builds
    ):
        """The original handler builds the validator even for non-feedback adds."""
        monkeypatch.setenv("MEMOS_KUNPENG_OPT", opt)
        monkeypatch.setattr("memos._kunpeng_opt.platform.machine", lambda: machine)
        build_names = self._count_validator_builds(monkeypatch)
        add_handler.cube_view.add_memories.return_value = ["added"]

        for _ in range(2):
            req = APIADDRequest(user_id="u1", messages=VALID_MESSAGES)
            assert add_handler.handle_add_memories(req).data == ["added"]

        assert len(build_names) == expected_builds
        assert add_handler.cube_view.add_memories.call_count == 2
        add_handler.cube_view.feedback_memories.assert_not_called()

    def test_feedback_validator_build_failure_falls_back(self, add_handler, monkeypatch):
        monkeypatch.setattr("memos._kunpeng_opt.enabled", lambda: False)
        monkeypatch.setattr(
            "memos.api.handlers.add_handler.validate_call",
            MagicMock(side_effect=ValueError("cannot build validator")),
        )
        add_handler.cube_view.add_memories.return_value = ["added"]

        response = add_handler.handle_add_memories(self._feedback_req())

        assert response.data == ["added"]
        add_handler.cube_view.add_memories.assert_called_once()
        add_handler.cube_view.feedback_memories.assert_not_called()

    def test_gate_off_rebuilds_validator_per_request(self, add_handler, monkeypatch):
        """Switch off: every feedback add redefines the validator."""
        build_names = self._count_validator_builds(monkeypatch)
        monkeypatch.setattr("memos._kunpeng_opt.enabled", lambda: False)
        add_handler.cube_view.feedback_memories.return_value = {"records": ["r1"]}

        add_handler.handle_add_memories(self._feedback_req())
        add_handler.handle_add_memories(self._feedback_req())

        assert build_names.count("_check_messages_local") == 2
        assert add_handler.cube_view.feedback_memories.call_count == 2

    def test_gate_on_reuses_module_validator(self, add_handler, monkeypatch):
        """Switch on: the module-level validator is reused; no schema is built within the request."""
        build_names = self._count_validator_builds(monkeypatch)
        monkeypatch.setattr("memos._kunpeng_opt.enabled", lambda: True)
        add_handler.cube_view.feedback_memories.return_value = {"records": ["r1"]}

        add_handler.handle_add_memories(self._feedback_req())
        add_handler.handle_add_memories(self._feedback_req())

        assert build_names == []
        assert add_handler.cube_view.feedback_memories.call_count == 2
