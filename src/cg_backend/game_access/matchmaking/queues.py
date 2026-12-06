from collections import OrderedDict
from collections.abc import Iterator, MutableMapping
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Any

from cg_backend.game_access.tickets.models import InvitedPlayer


class LobbyQueues(MutableMapping[str, None]):
    """The native FIFO operations use the queue selected for the authenticated connection.

    Queue selection follows async tasks, including the native cancellation-safe checkpoint task.
    Other tasks always see the public queue.
    """

    def __init__(self, public: OrderedDict[str, None]) -> None:
        self._selected = ContextVar("matchmaking_queue", default=public)
        self.private: dict[str, OrderedDict[str, None]] = {}

    @contextmanager
    def select(self, principal: Any) -> Iterator[OrderedDict[str, None]]:
        if not isinstance(principal, InvitedPlayer):
            yield self._selected.get()
            return
        group = self.private.setdefault(principal.invite_id, OrderedDict())
        token = self._selected.set(group)
        try:
            yield group
        finally:
            self._selected.reset(token)
            if not group:
                self.private.pop(principal.invite_id, None)

    def __getitem__(self, key: str) -> None:
        return self._selected.get()[key]

    def __setitem__(self, key: str, value: None) -> None:
        self._selected.get()[key] = value

    def __delitem__(self, key: str) -> None:
        del self._selected.get()[key]

    def __iter__(self) -> Iterator[str]:
        return iter(self._selected.get())

    def __len__(self) -> int:
        return len(self._selected.get())

    def popitem(self, last: bool = True) -> tuple[str, None]:
        return self._selected.get().popitem(last=last)
