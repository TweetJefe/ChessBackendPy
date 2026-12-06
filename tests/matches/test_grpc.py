"""Match result submission over a real gRPC transport."""

import grpc
import pytest
from google.protobuf.json_format import ParseDict

from cg_backend.matches.grpc import MatchResultsServicer
from cg_backend.matches.recording import ResultConflict, UnknownPlayer
from cg_backend.v1 import match_results_pb2 as pb
from cg_backend.v1 import match_results_pb2_grpc as rpc
from tests.support.legacy import BLACK, MATCH, PLAYER_TOKEN, SERVICE_TOKEN, WHITE


def payload():
    return {
        "match_id": str(MATCH),
        "schema_version": 1,
        "mode": "MOBA",
        "players": [
            {"player_id": str(WHITE), "side": "WHITE", "outcome": "WIN"},
            {"player_id": str(BLACK), "side": "BLACK", "outcome": "LOSS"},
        ],
        "winner": "WHITE",
        "reason": "RESIGNATION",
        "started_at": "2026-12-01T10:00:00Z",
        "finished_at": "2026-12-01T10:10:00Z",
        "clock": {"initial_ms": 300_000, "increment_ms": 0},
        "rules_version": "match-draft-v1",
        "catalog_version": "java-86d2dba",
        "balance_version": "test-balance-v1",
        "draft": {"status": "UNAVAILABLE", "unavailable_reason": "Legacy archive missing"},
    }


class FakeRecorder:
    def __init__(self):
        self.submissions = []
        self.submit_status = "STORED"
        self.failure = None

    async def submit(self, result):
        if self.failure:
            raise self.failure
        self.submissions.append(result)
        return self.submit_status


@pytest.fixture
async def grpc_client():
    service = FakeRecorder()
    server = grpc.aio.server()
    rpc.add_MatchResultsServiceServicer_to_server(
        MatchResultsServicer(service, SERVICE_TOKEN), server
    )
    port = server.add_insecure_port("127.0.0.1:0")
    await server.start()
    try:
        async with grpc.aio.insecure_channel(f"127.0.0.1:{port}") as channel:
            yield rpc.MatchResultsServiceStub(channel), service
    finally:
        await server.stop(grace=0)


@pytest.mark.asyncio
async def test_grpc_roundtrip_preserves_zero_defaults_and_commit_status(grpc_client):
    stub, service = grpc_client
    request = pb.SubmitResultRequest(result=ParseDict(payload(), pb.FinalResult()))
    reply = await stub.SubmitResult(
        request,
        metadata=(("authorization", f"Bearer {SERVICE_TOKEN}"),),
        timeout=3,
    )
    assert reply.match_id == str(MATCH)
    assert reply.status == pb.SubmitResultResponse.STORED
    assert service.submissions[0].clock.increment_ms == 0
    service.submit_status = "ALREADY_STORED"
    reply = await stub.SubmitResult(
        request,
        metadata=(("authorization", f"Bearer {SERVICE_TOKEN}"),),
        timeout=3,
    )
    assert reply.status == pb.SubmitResultResponse.ALREADY_STORED


@pytest.mark.asyncio
async def test_grpc_draw_roundtrip_preserves_absent_winner(grpc_client):
    stub, service = grpc_client
    data = payload()
    data.pop("winner")
    data["reason"] = "STALEMATE"
    for player in data["players"]:
        player["outcome"] = "DRAW"
    await stub.SubmitResult(
        pb.SubmitResultRequest(result=ParseDict(data, pb.FinalResult())),
        metadata=(("authorization", f"Bearer {SERVICE_TOKEN}"),),
        timeout=3,
    )
    assert service.submissions[0].winner is None


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "metadata",
    [
        (),
        (("authorization", f"Bearer {PLAYER_TOKEN}"),),
        (
            ("authorization", f"Bearer {SERVICE_TOKEN}"),
            ("authorization", f"Bearer {SERVICE_TOKEN}"),
        ),
    ],
)
async def test_grpc_rejects_missing_player_or_duplicate_credentials(grpc_client, metadata):
    stub, service = grpc_client
    with pytest.raises(grpc.aio.AioRpcError) as error:
        await stub.SubmitResult(pb.SubmitResultRequest(), metadata=metadata, timeout=3)
    assert error.value.code() == grpc.StatusCode.UNAUTHENTICATED
    assert service.submissions == []


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "invalid_request", [pb.SubmitResultRequest(), pb.SubmitResultRequest(result=pb.FinalResult())]
)
async def test_grpc_invalid_payload_never_reaches_service(grpc_client, invalid_request):
    stub, service = grpc_client
    with pytest.raises(grpc.aio.AioRpcError) as error:
        await stub.SubmitResult(
            invalid_request,
            metadata=(("authorization", f"Bearer {SERVICE_TOKEN}"),),
            timeout=3,
        )
    assert error.value.code() == grpc.StatusCode.INVALID_ARGUMENT
    assert service.submissions == []


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "failure,code",
    [
        (ResultConflict("conflict"), grpc.StatusCode.ALREADY_EXISTS),
        (UnknownPlayer("secret-player-details"), grpc.StatusCode.INVALID_ARGUMENT),
        (OSError("secret connection string"), grpc.StatusCode.UNAVAILABLE),
        (RuntimeError("private implementation details"), grpc.StatusCode.INTERNAL),
    ],
)
async def test_grpc_maps_errors_without_exposing_internal_details(grpc_client, failure, code):
    stub, service = grpc_client
    service.failure = failure
    with pytest.raises(grpc.aio.AioRpcError) as error:
        await stub.SubmitResult(
            pb.SubmitResultRequest(result=ParseDict(payload(), pb.FinalResult())),
            metadata=(("authorization", f"Bearer {SERVICE_TOKEN}"),),
            timeout=3,
        )
    assert error.value.code() == code
    assert str(failure) not in error.value.details()


@pytest.mark.asyncio
@pytest.mark.parametrize("field", ["started_at", "finished_at"])
@pytest.mark.parametrize(
    "seconds,nanos",
    [
        (253_402_300_800, 0),  # Beyond protobuf's maximum timestamp.
        (-62_135_596_801, 0),  # Before protobuf's minimum timestamp.
        (1_798_790_400, 1_000_000_000),  # Invalid nanos range.
        (1_798_790_400, 1),  # PostgreSQL would truncate this submicrosecond value.
    ],
)
async def test_grpc_rejects_malformed_or_submicrosecond_timestamp(
    grpc_client,
    field,
    seconds,
    nanos,
):
    stub, service = grpc_client
    data = ParseDict(payload(), pb.FinalResult())
    timestamp = getattr(data, field)
    timestamp.seconds = seconds
    timestamp.nanos = nanos
    with pytest.raises(grpc.aio.AioRpcError) as error:
        await stub.SubmitResult(
            pb.SubmitResultRequest(result=data),
            metadata=(("authorization", f"Bearer {SERVICE_TOKEN}"),),
            timeout=3,
        )
    assert error.value.code() == grpc.StatusCode.INVALID_ARGUMENT
    assert service.submissions == []
