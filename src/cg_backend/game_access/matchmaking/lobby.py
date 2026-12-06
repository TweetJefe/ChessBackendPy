"""Delegate matches to the game's native runtime with a queue for each invitation."""

import asyncio
import contextlib
import time
from collections import OrderedDict
from pathlib import Path
from typing import Any

from cg_backend.game_access.tickets.models import InvitedPlayer

from .claims import MatchClaims
from .queues import LobbyQueues


class InviteLobby:
    """Runtime port for the native websocket router. All lobby admissions share its gate."""

    def __init__(self, runtime: Any, directory: Path) -> None:
        self.runtime = runtime
        self.gate = asyncio.Lock()
        self.queues = LobbyQueues(runtime.queue)
        self.claims = MatchClaims(directory)
        self.expiry_tasks: dict[Any, asyncio.Task] = {}
        runtime.queue = self.queues

    def active_match_id(self, player: str) -> str | None:
        return self.runtime.active_match_id(player)

    async def attach(self, principal: Any, websocket: Any):
        from starlette.websockets import WebSocketDisconnect

        async with self.gate:
            if isinstance(principal, InvitedPlayer):
                active = self.active_match_id(principal.player_id)
                claim = await asyncio.to_thread(self.claims.lookup, principal.invite_id)
                if (active is not None or claim is not None) and (
                    active is None or claim != (active,)
                ):
                    await websocket.close(code=4409, reason="Invitation unavailable")
                    raise WebSocketDisconnect(4409)
            connection, previous = await self.runtime.attach(principal, websocket)
            if previous is not None and getattr(previous.principal, "invite_id", None) != getattr(
                principal, "invite_id", None
            ):
                # A new signed invitation may replace a waiting public or private connection.
                with self.queues.select(previous.principal) as previous_queue:
                    previous_queue.pop(principal.player_id, None)
            if previous is not None:
                self._cancel_expiry(previous)
                if isinstance(principal, InvitedPlayer):
                    with self.queues.select(principal) as current_queue:
                        if principal.player_id in current_queue:
                            self._watch_waiter(connection)
            return connection, previous

    async def detach(self, connection: Any) -> None:
        async with self.gate:
            with self.queues.select(connection.principal):
                await self.runtime.detach(connection)
                self._cancel_expiry(connection)

    async def handle(self, connection: Any, command: Any) -> None:
        if command.type not in {"QueueJoin", "QueueLeave"}:
            await self.runtime.handle(connection, command)
            return
        async with self.gate:
            player = connection.principal
            with self.queues.select(player) as queue:
                if isinstance(player, InvitedPlayer) and command.type == "QueueJoin":
                    await self._join(connection, player, command, queue)
                else:
                    await self.runtime.handle(connection, command)
                    if isinstance(player, InvitedPlayer) and player.player_id not in queue:
                        self._cancel_expiry(connection)

    def _cancel_expiry(self, connection: Any) -> None:
        task = self.expiry_tasks.pop(connection, None)
        if task is not None:
            task.cancel()

    def _watch_waiter(self, connection: Any) -> None:
        if connection in self.expiry_tasks:
            return

        async def expire() -> None:
            from anyio import BrokenResourceError, ClosedResourceError
            from starlette.websockets import WebSocketDisconnect

            player = connection.principal
            await asyncio.sleep(max(0, player.join_until - time.time()))
            async with self.gate:
                if self.runtime.connections.get(player.player_id) is not connection:
                    return
                with self.queues.select(player) as queue:
                    if player.player_id not in queue:
                        return
                    del queue[player.player_id]
                with contextlib.suppress(
                    RuntimeError, WebSocketDisconnect, BrokenResourceError, ClosedResourceError
                ):
                    await connection.websocket.close(code=4408, reason="Invitation expired")

        self.expiry_tasks[connection] = asyncio.create_task(expire())

    @staticmethod
    def _reject(connection: Any, command: Any) -> None:
        from mobachess_server.connection.protocol import message

        connection.enqueue(
            message(
                "CommandResult",
                {"accepted": False, "code": "INVITATION_UNAVAILABLE"},
                request_id=command.request_id,
            )
        )

    async def _join(
        self, connection: Any, player: InvitedPlayer, command: Any, queue: OrderedDict[str, None]
    ) -> None:
        from mobachess_server.infrastructure.async_tasks import complete_before_cancel

        if (
            time.time() >= player.join_until
            or self.runtime.connections.get(player.player_id) is not connection
            or self.active_match_id(player.player_id) is not None
            or await asyncio.to_thread(self.claims.lookup, player.invite_id) is not None
        ):
            self._reject(connection, command)
            return
        if not queue or list(queue) == [player.player_id]:
            await self.runtime.handle(connection, command)
            if player.player_id in queue:
                self._watch_waiter(connection)
            return
        peer = self.runtime.connections.get(player.peer_id)
        if (
            list(queue) != [player.peer_id]
            or peer is None
            or not isinstance(peer.principal, InvitedPlayer)
            or peer.principal.peer_id != player.player_id
            or peer.principal.invite_id != player.invite_id
            or time.time() >= peer.principal.join_until
        ):
            self._reject(connection, command)
            return

        @complete_before_cancel
        async def pair() -> None:
            previous = self.runtime.player_rooms.get(player.player_id)
            if not await asyncio.to_thread(self.claims.reserve, player, previous):
                self._reject(connection, command)
                return
            await self.runtime.handle(connection, command)
            active = self.active_match_id(player.player_id)
            if active is not None and active != self.active_match_id(player.peer_id):
                raise RuntimeError("Private lobby room binding mismatch")
            await asyncio.to_thread(self.claims.finish, player.invite_id, active)
            if active is not None:
                self._cancel_expiry(peer)

        await pair()
