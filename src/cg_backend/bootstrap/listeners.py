import asyncio
import logging

import grpc
import uvicorn

logger = logging.getLogger(__name__)


async def serve(grpc_server: grpc.aio.Server, http_server: uvicorn.Server, grpc_bind: str) -> None:
    tasks: list[asyncio.Task] = []
    try:
        await grpc_server.start()
        logger.info("gRPC listener started on %s", grpc_bind)
        tasks = [
            asyncio.create_task(http_server.serve(), name="http-listener"),
            asyncio.create_task(grpc_server.wait_for_termination(), name="grpc-listener"),
        ]
        done, _ = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
        for task in done:
            task.result()
    finally:
        http_server.should_exit = True
        await grpc_server.stop(grace=5)
        if tasks:
            _, pending = await asyncio.wait(tasks, timeout=10)
            for task in pending:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
