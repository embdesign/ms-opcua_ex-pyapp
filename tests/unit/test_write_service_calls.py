"""The method-call half of the one write path: typed arguments, one call, an answer."""

from __future__ import annotations

import asyncio

import pytest
from asyncua import ua

from opcua_workbench.models import CallOutcome, ChildEntry, WriteAuthority
from opcua_workbench.opcua import write_service
from opcua_workbench.opcua.write_service import prepare_call, send_prepared_call


def _argument(name: str, data_type: int, rank: int = -1) -> ua.Argument:
    spec = ua.Argument()
    spec.Name = name
    spec.DataType = ua.NodeId(data_type, 0)
    spec.ValueRank = rank
    return spec


class FakeCallSession:
    """A session whose method publishes ``InputArguments`` and records every call."""

    def __init__(
        self,
        *,
        arguments: list[ua.Argument] | None = None,
        call_status: int = ua.StatusCodes.Good,
        outputs: list[ua.Argument] | None = None,
        fail_call: Exception | None = None,
        argument_results: list[ua.StatusCode] | None = None,
    ) -> None:
        self.arguments = arguments if arguments is not None else [_argument("Context", 12)]
        self.call_status = call_status
        self.outputs = outputs
        self.fail_call = fail_call
        self.argument_results = argument_results
        self.calls: list[list[ua.CallMethodRequest]] = []
        self.call_count = 0
        self.reads = 0

    async def read(self, params: ua.ReadParameters) -> list[ua.DataValue]:
        self.reads += 1
        dv = ua.DataValue()
        dv.Value = ua.Variant(list(self.arguments), ua.VariantType.ExtensionObject)
        return [dv]

    async def call(self, requests: list[ua.CallMethodRequest]) -> list[ua.CallMethodResult]:
        self.call_count += 1
        if self.fail_call is not None:
            raise self.fail_call
        self.calls.append(requests)
        result = ua.CallMethodResult()
        result.StatusCode = ua.StatusCode(self.call_status)
        result.InputArgumentResults = list(self.argument_results or [])
        result.OutputArguments = []
        if self.outputs:
            for spec in self.outputs:
                result.OutputArguments.append(
                    ua.Variant(_sample_for(spec), ua.VariantType(spec.DataType.Identifier))
                )
        return [result]


def _sample_for(spec: ua.Argument) -> object:
    return "ok" if spec.DataType.Identifier == 12 else 1


def _no_arguments_published(monkeypatch) -> None:
    """A method whose children carry no InputArguments property."""

    async def _browse(session, node_id, options=None):
        return [
            ChildEntry(
                node_id="ns=2;i=99",
                browse_name="2:Other",
                display_name="Other",
                node_class="Variable",
            )
        ]

    monkeypatch.setattr(write_service, "browse_children", _browse)


def _publishes(monkeypatch, property_node: str = "ns=2;i=7") -> None:
    async def _browse(session, node_id, options=None):
        return [
            ChildEntry(
                node_id=property_node,
                browse_name="0:InputArguments",
                display_name="InputArguments",
                node_class="Variable",
            )
        ]

    monkeypatch.setattr(write_service, "browse_children", _browse)


def _authority() -> WriteAuthority:
    return WriteAuthority("test:unit", "the call path tests")


def test_arguments_are_typed_from_the_method_own_input_list(monkeypatch) -> None:
    _publishes(monkeypatch)
    session = FakeCallSession(arguments=[_argument("Context", 12), _argument("Count", 6)])

    preview = asyncio.run(prepare_call(session, "ns=2;s=Device", "ns=2;s=Reset", ["demo", "3"]))

    assert preview.can_send
    assert preview.argument_names == ("Context", "Count")
    assert preview.argument_types == ("String", "Int32")
    assert "Context = demo (String)" in preview.describe()
    assert session.reads == 1, "one read of the argument list"
    assert session.call_count == 0, "a preview never calls"


def test_a_wrong_argument_count_is_refused_before_anything_is_sent(monkeypatch) -> None:
    _publishes(monkeypatch)
    session = FakeCallSession(arguments=[_argument("Context", 12)])

    preview = asyncio.run(prepare_call(session, "ns=2;s=Device", "ns=2;s=Reset", []))

    assert preview.can_send is False
    assert "takes 1 argument(s) but 0 were given" in preview.problem
    with pytest.raises(ValueError) as excinfo:
        asyncio.run(send_prepared_call(session, preview, authorization=_authority()))
    assert "cannot be sent" in str(excinfo.value)
    assert session.call_count == 0


def test_an_unparsable_argument_names_itself_and_its_type(monkeypatch) -> None:
    _publishes(monkeypatch)
    session = FakeCallSession(arguments=[_argument("Count", 6)])

    preview = asyncio.run(prepare_call(session, "ns=2;s=Device", "ns=2;s=Reset", ["many"]))

    assert preview.can_send is False
    assert "Count (Int32) could not be typed" in preview.problem
    assert "whole number" in preview.problem


def test_a_method_without_an_argument_list_says_so_and_is_previewed_empty(monkeypatch) -> None:
    _no_arguments_published(monkeypatch)
    session = FakeCallSession(arguments=[])

    preview = asyncio.run(prepare_call(session, "ns=2;s=Device", "ns=2;s=Reset", []))

    assert preview.can_send
    assert preview.argument_texts == ()
    assert any("no InputArguments" in warning for warning in preview.warnings)


def test_one_call_reaches_the_server_once_with_the_typed_arguments(monkeypatch) -> None:
    _publishes(monkeypatch)
    session = FakeCallSession(arguments=[_argument("Context", 12)])
    preview = asyncio.run(prepare_call(session, "ns=2;s=Device", "ns=2;s=Lock", ["opcua-wb"]))

    result = asyncio.run(send_prepared_call(session, preview, authorization=_authority()))

    assert session.call_count == 1, "a call is never retried"
    request = session.calls[0][0]
    assert request.ObjectId == ua.NodeId.from_string("ns=2;s=Device")
    assert request.MethodId == ua.NodeId.from_string("ns=2;s=Lock")
    # The Call request serialises ua.Variant items, not raw python values.
    assert len(request.InputArguments) == 1
    assert request.InputArguments[0].Value == "opcua-wb"
    assert request.InputArguments[0].VariantType == ua.VariantType.String
    assert result.outcome is CallOutcome.CALLED
    assert result.status == "Good"
    assert "called" in result.describe()


def test_output_arguments_are_reported_as_text(monkeypatch) -> None:
    _publishes(monkeypatch)
    session = FakeCallSession(arguments=[], outputs=[_argument("Result", 12)])
    preview = asyncio.run(prepare_call(session, "ns=2;s=Device", "ns=2;s=Read"))

    result = asyncio.run(send_prepared_call(session, preview, authorization=_authority()))

    assert result.outputs == ("ok",)
    assert "outputs ok" in result.describe()


def test_a_refused_call_reports_the_server_status(monkeypatch) -> None:
    _publishes(monkeypatch)
    session = FakeCallSession(call_status=ua.StatusCodes.BadUserAccessDenied)
    preview = asyncio.run(prepare_call(session, "ns=2;s=Device", "ns=2;s=Lock", ["x"]))

    result = asyncio.run(send_prepared_call(session, preview, authorization=_authority()))

    assert result.outcome is CallOutcome.REFUSED
    assert result.status == "BadUserAccessDenied"
    assert result.called is False


def test_a_timeout_is_outcome_unknown_because_a_call_may_have_taken_effect(monkeypatch) -> None:
    _publishes(monkeypatch)
    session = FakeCallSession(fail_call=TimeoutError())
    preview = asyncio.run(prepare_call(session, "ns=2;s=Device", "ns=2;s=Lock", ["x"]))

    result = asyncio.run(send_prepared_call(session, preview, authorization=_authority()))

    assert result.outcome is CallOutcome.OUTCOME_UNKNOWN
    assert result.status == "timeout"
    assert "may still have taken effect" in result.describe()


def test_a_cancelled_call_propagates(monkeypatch) -> None:
    _publishes(monkeypatch)
    session = FakeCallSession(fail_call=asyncio.CancelledError())
    preview = asyncio.run(prepare_call(session, "ns=2;s=Device", "ns=2;s=Lock", ["x"]))

    with pytest.raises(asyncio.CancelledError):
        asyncio.run(send_prepared_call(session, preview, authorization=_authority()))


def test_a_flagged_input_argument_is_named_even_when_the_call_says_good(monkeypatch) -> None:
    _publishes(monkeypatch)
    session = FakeCallSession(
        arguments=[_argument("Context", 12)],
        argument_results=[ua.StatusCode(ua.StatusCodes.BadTypeMismatch)],
    )
    preview = asyncio.run(prepare_call(session, "ns=2;s=Device", "ns=2;s=Lock", ["x"]))

    result = asyncio.run(send_prepared_call(session, preview, authorization=_authority()))

    assert result.outcome is CallOutcome.CALLED
    assert any("input argument(s) 1" in note for note in result.notes)


def test_a_call_needs_a_named_authority(monkeypatch) -> None:
    _publishes(monkeypatch)
    session = FakeCallSession(arguments=[])
    preview = asyncio.run(prepare_call(session, "ns=2;s=Device", "ns=2;s=Lock"))

    with pytest.raises(TypeError):
        asyncio.run(send_prepared_call(session, preview))  # type: ignore[call-arg]
    assert session.call_count == 0
