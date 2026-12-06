import sqlite3
import time
from pathlib import Path

from cg_backend.game_access.tickets.models import InvitedPlayer


class MatchClaims:
    """Reserve before creating a room. A crash can never turn a used invite into a rematch."""

    def __init__(self, directory: Path) -> None:
        self.path = directory / "claims.sqlite3"

    def _open(self) -> sqlite3.Connection:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        db = sqlite3.connect(self.path, isolation_level=None)
        db.execute(
            "CREATE TABLE IF NOT EXISTS claims "
            "(invite_id TEXT PRIMARY KEY, expires INTEGER NOT NULL, match_id TEXT, "
            "first_player TEXT NOT NULL, second_player TEXT NOT NULL, previous_room TEXT)"
        )
        return db

    def lookup(self, invite_id: str) -> tuple[str | None] | None:
        if not self.path.exists():
            return None
        db = self._open()
        try:
            return db.execute(
                "SELECT match_id FROM claims WHERE invite_id = ?", (invite_id,)
            ).fetchone()
        finally:
            db.close()

    def reserve(self, player: InvitedPlayer, previous_room: str | None) -> bool:
        db = self._open()
        try:
            db.execute("DELETE FROM claims WHERE expires < ?", (int(time.time()) - 120,))
            return (
                db.execute(
                    "INSERT OR IGNORE INTO claims "
                    "(invite_id, expires, first_player, second_player, previous_room) "
                    "VALUES (?, ?, ?, ?, ?)",
                    (
                        player.invite_id,
                        player.join_until,
                        player.peer_id,
                        player.player_id,
                        previous_room,
                    ),
                ).rowcount
                == 1
            )
        finally:
            db.close()

    def finish(self, invite_id: str, match_id: str | None) -> None:
        db = self._open()
        try:
            if match_id is None:
                db.execute("DELETE FROM claims WHERE invite_id = ?", (invite_id,))
            else:
                db.execute(
                    "UPDATE claims SET match_id = ? WHERE invite_id = ?", (match_id, invite_id)
                )
        finally:
            db.close()

    def recover(self, bindings: dict[str, str]) -> None:
        """Resolve interruptions between the game checkpoint and recording its match ID.

        Called once after native room recovery and before the service accepts sockets.
        No other search can have rebound either player in that interval.
        """
        if not self.path.exists():
            return
        db = self._open()
        try:
            for invite, first, second, old in db.execute(
                "SELECT invite_id, first_player, second_player, previous_room FROM claims "
                "WHERE match_id IS NULL"
            ).fetchall():
                room = bindings.get(second)
                self.finish(invite, room if room == bindings.get(first) and room != old else None)
        finally:
            db.close()
