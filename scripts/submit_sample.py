"""Send a result JSON through the real authenticated gRPC endpoint."""

from __future__ import annotations

import argparse
import asyncio
import json
import os
from pathlib import Path

import grpc
from google.protobuf.json_format import MessageToDict, ParseDict

from cg_backend.v1 import match_results_pb2 as pb
from cg_backend.v1 import match_results_pb2_grpc as rpc


async def submit(args: argparse.Namespace) -> None:
    token = os.environ.get("SERVICE_TOKEN", "")
    if len(token) < 32:
        raise SystemExit("Set SERVICE_TOKEN (at least 32 characters)")
    if args.timeout <= 0:
        raise SystemExit("--timeout must be positive")
    if args.insecure_local:
        host, _, _port = args.target.rpartition(":")
        if host not in {"localhost", "127.0.0.1", "[::1]"}:
            raise SystemExit("--insecure-local is restricted to loopback targets")
        channel = grpc.aio.insecure_channel(args.target)
    else:
        roots = args.ca_file.read_bytes() if args.ca_file else None
        channel = grpc.aio.secure_channel(args.target, grpc.ssl_channel_credentials(roots))
    result = ParseDict(json.loads(args.result.read_text(encoding="utf-8")), pb.FinalResult())
    async with channel:
        try:
            response = await rpc.MatchResultsServiceStub(channel).SubmitResult(
                pb.SubmitResultRequest(result=result),
                metadata=(("authorization", f"Bearer {token}"),),
                timeout=args.timeout,
            )
        except grpc.aio.AioRpcError as error:
            raise SystemExit(f"{error.code().name}: {error.details()}") from None
    print(json.dumps(MessageToDict(response, preserving_proto_field_name=True), indent=2))


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "result", type=Path, help="Path to FinalResult JSON (without result envelope)"
    )
    parser.add_argument("--target", default="127.0.0.1:50051")
    parser.add_argument(
        "--ca-file", type=Path, help="Trust this server CA; system roots used otherwise"
    )
    parser.add_argument(
        "--insecure-local", action="store_true", help="Explicit loopback-only plaintext"
    )
    parser.add_argument("--timeout", type=float, default=5.0)
    asyncio.run(submit(parser.parse_args()))


if __name__ == "__main__":
    main()
