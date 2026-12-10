from contextlib import contextmanager
from pathlib import Path

from sqlalchemy import create_engine, event, text
from sqlalchemy.orm import Session

from .models import Base, User


class Database:
    def __init__(self, path: Path):
        path.parent.mkdir(parents=True, exist_ok=True)
        self.engine = create_engine(
            "sqlite+pysqlite:///" + str(path.resolve()),
            connect_args={"check_same_thread": False, "timeout": 15},
            hide_parameters=True,
        )

        @event.listens_for(self.engine, "connect")
        def configure(connection, _record):
            connection.execute("PRAGMA foreign_keys=ON")
            connection.execute("PRAGMA busy_timeout=15000")

    def initialize(self):
        with self.engine.connect() as connection:
            connection.execute(text("PRAGMA journal_mode=WAL"))
            connection.commit()
            connection.exec_driver_sql("BEGIN IMMEDIATE")
            # Добавочная миграция ранней версии: выданные коды и старые player ID сохраняются.
            columns = {
                row[1] for row in connection.exec_driver_sql("PRAGMA table_info(access_keys)")
            }
            if columns and "user_id" not in columns:
                User.__table__.create(connection, checkfirst=True)
                connection.exec_driver_sql(
                    "ALTER TABLE access_keys ADD COLUMN user_id VARCHAR(36) REFERENCES users(id)"
                )
                connection.exec_driver_sql(
                    "ALTER TABLE access_keys ADD COLUMN subject_id VARCHAR(36)"
                )
                connection.exec_driver_sql("ALTER TABLE access_keys ADD COLUMN number INTEGER")
                rows = connection.exec_driver_sql(
                    "SELECT id, telegram_user_id, playtest_id FROM access_keys "
                    "ORDER BY created_at, id"
                ).all()
                users, counters = {}, {}
                for identity, telegram_id, wave in rows:
                    if telegram_id not in users:
                        users[telegram_id] = identity
                        connection.execute(
                            User.__table__.insert().values(
                                id=identity, telegram_user_id=telegram_id
                            )
                        )
                    counters[wave] = counters.get(wave, 0) + 1
                    connection.execute(
                        text(
                            "UPDATE access_keys SET user_id=:user, subject_id=:subject, "
                            "number=:number "
                            "WHERE id=:id"
                        ),
                        {
                            "user": users[telegram_id],
                            "subject": identity,
                            "number": counters[wave],
                            "id": identity,
                        },
                    )
                connection.exec_driver_sql(
                    "CREATE UNIQUE INDEX uq_invitation_number ON access_keys(playtest_id, number)"
                )
            Base.metadata.create_all(connection)
            connection.commit()

    @contextmanager
    def write(self):
        with Session(self.engine, expire_on_commit=False) as session:
            # Межпроцессная блокировка берётся ДО чтения квоты и is_used.
            session.execute(text("BEGIN IMMEDIATE"))
            try:
                yield session
                session.commit()
            except BaseException:
                session.rollback()
                raise

    def close(self):
        self.engine.dispose()
