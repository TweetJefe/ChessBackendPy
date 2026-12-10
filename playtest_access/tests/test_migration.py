import sqlite3
from uuid import uuid4

from cg_playtest.database import Database
from cg_playtest.service import AccessService, digest, normalize_code


def test_legacy_sqlite_migrates_without_changing_keys_or_player_ids(tmp_path):
    path = tmp_path / "legacy.sqlite3"
    identity = str(uuid4())
    database = Database(path)
    service = AccessService(database, "k" * 32, lambda: 200)
    code = service._code("CG", identity)
    with sqlite3.connect(path) as connection:
        connection.executescript("""
            CREATE TABLE playtests (
                slug VARCHAR(48) PRIMARY KEY, title VARCHAR(120) NOT NULL,
                issue_starts_at INTEGER NOT NULL, starts_at INTEGER NOT NULL,
                ends_at INTEGER NOT NULL, capacity INTEGER
            );
            CREATE TABLE access_keys (
                id VARCHAR(36) PRIMARY KEY, playtest_id VARCHAR(48) NOT NULL,
                telegram_user_id INTEGER NOT NULL, key_hash VARCHAR(64) NOT NULL UNIQUE,
                created_at INTEGER NOT NULL, is_used BOOLEAN NOT NULL,
                used_at INTEGER, attempt_hash VARCHAR(64), retry_until INTEGER,
                UNIQUE(playtest_id, telegram_user_id)
            );
            INSERT INTO playtests VALUES ('old', 'Старая волна', 1, 1, 1000, 30);
        """)
        connection.execute(
            "INSERT INTO access_keys VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (identity, "old", 123, digest(normalize_code(code)), 100, False, None, None, None),
        )
    database.initialize()
    database.initialize()
    assert service.issue("old", 123).code == code
    assert service.state("old", 123)["invitation"]["number"] == 1
    assert service.redeem(code, "a" * 43).subject == identity
    database.close()
