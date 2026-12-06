from sqlalchemy.exc import DBAPIError, OperationalError


def transient_database_error(error: DBAPIError) -> bool:
    sqlstate = getattr(error.orig, "sqlstate", None)
    return (
        isinstance(error, OperationalError)
        or error.connection_invalidated
        or sqlstate in {"40001", "40P01", "53300", "57P01", "57P02", "57P03"}
        or bool(sqlstate and sqlstate.startswith("08"))
    )
