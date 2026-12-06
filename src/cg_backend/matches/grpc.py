"""Internal authenticated gRPC adapter. Business transactions live in the service."""

from __future__ import annotations

import hmac
import logging

import grpc
from google.protobuf.json_format import MessageToDict, SerializeToJsonError
from pydantic import ValidationError
from sqlalchemy.exc import DBAPIError
from sqlalchemy.exc import TimeoutError as SQLTimeoutError

from cg_backend.config import Settings
from cg_backend.database.errors import transient_database_error
from cg_backend.v1 import match_results_pb2 as pb
from cg_backend.v1 import match_results_pb2_grpc as rpc

from .recording import MatchResultRecorder, ResultConflict, UnknownPlayer
from .result import FinalResult

logger = logging.getLogger(__name__)


class MatchResultsServicer(rpc.MatchResultsServiceServicer):
    def __init__(self, service: MatchResultRecorder, service_token: str) -> None:
        self.service = service
        self.service_token = service_token

    async def SubmitResult(self, request: pb.SubmitResultRequest, context):
        authorizations = [
            value for key, value in context.invocation_metadata() if key.lower() == "authorization"
        ]
        if len(authorizations) != 1 or not hmac.compare_digest(
            authorizations[0].encode(), f"Bearer {self.service_token}".encode()
        ):
            await context.abort(grpc.StatusCode.UNAUTHENTICATED, "Service authentication required")
        if not request.HasField("result"):
            await context.abort(grpc.StatusCode.INVALID_ARGUMENT, "result is required")
        for field in ("started_at", "finished_at"):
            if request.result.HasField(field) and getattr(request.result, field).nanos % 1000:
                await context.abort(
                    grpc.StatusCode.INVALID_ARGUMENT, "Timestamps require microsecond precision"
                )
        try:
            result = FinalResult.model_validate(
                MessageToDict(
                    request.result,
                    preserving_proto_field_name=True,
                    always_print_fields_with_no_presence=True,
                )
            )
        except ValidationError as error:
            # Keep raw input and transport credentials out of the public error text.
            fields = sorted({".".join(map(str, item["loc"])) for item in error.errors()})
            await context.abort(
                grpc.StatusCode.INVALID_ARGUMENT, "Invalid result fields: " + ", ".join(fields)
            )
        except (ValueError, OverflowError, SerializeToJsonError):
            await context.abort(grpc.StatusCode.INVALID_ARGUMENT, "Malformed result encoding")
        try:
            status = await self.service.submit(result)
        except ResultConflict:
            await context.abort(grpc.StatusCode.ALREADY_EXISTS, "Conflicting result for match_id")
        except UnknownPlayer:
            await context.abort(grpc.StatusCode.INVALID_ARGUMENT, "Unknown player_id")
        except DBAPIError as error:
            if transient_database_error(error):
                await context.abort(grpc.StatusCode.UNAVAILABLE, "Database temporarily unavailable")
            logger.exception("Database rejected result transaction")
            await context.abort(grpc.StatusCode.INTERNAL, "Result could not be stored")
        except (SQLTimeoutError, OSError):
            await context.abort(grpc.StatusCode.UNAVAILABLE, "Database temporarily unavailable")
        except Exception:
            logger.exception("Unexpected result submission failure")
            await context.abort(grpc.StatusCode.INTERNAL, "Result could not be stored")
        return pb.SubmitResultResponse(
            match_id=str(result.match_id),
            status=pb.SubmitResultResponse.Status.Value(status),
        )


def create_grpc_server(service: MatchResultRecorder, settings: Settings) -> grpc.aio.Server:
    server = grpc.aio.server(
        options=[
            ("grpc.max_receive_message_length", 1_048_576),
            ("grpc.max_send_message_length", 1_048_576),
        ]
    )
    rpc.add_MatchResultsServiceServicer_to_server(
        MatchResultsServicer(service, settings.service_token), server
    )
    if settings.grpc_tls_cert is not None and settings.grpc_tls_key is not None:
        credentials = grpc.ssl_server_credentials(
            [(settings.grpc_tls_key.read_bytes(), settings.grpc_tls_cert.read_bytes())]
        )
        port = server.add_secure_port(settings.grpc_bind, credentials)
    else:
        # Settings validates that this exception is explicit and loopback-only.
        port = server.add_insecure_port(settings.grpc_bind)
    if not port:
        raise RuntimeError("Could not bind gRPC listener")
    return server
