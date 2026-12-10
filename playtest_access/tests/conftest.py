import pytest

from cg_playtest.database import Database
from cg_playtest.service import AccessService


@pytest.fixture
def service(tmp_path):
    database = Database(tmp_path / "playtests.sqlite3")
    database.initialize()
    now = [2_000_000_000]
    service = AccessService(database, "k" * 32, lambda: now[0])
    service.create_playtest("alpha", "Альфа", now[0] - 100, now[0] - 10, now[0] + 3600, 3)
    service.test_now = now
    yield service
    database.close()
