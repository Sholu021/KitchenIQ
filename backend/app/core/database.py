from dotenv import load_dotenv
import os

from sqlalchemy import create_engine, event
from app.core.performance_diagnostics import record_sql_duration
from app.core.pool_diagnostics import ConnectionPoolDiagnostics
from sqlalchemy.orm import sessionmaker, DeclarativeBase

load_dotenv()

DATABASE_URL = os.getenv("DATABASE_URL")

if not DATABASE_URL:
    raise RuntimeError("DATABASE_URL environment variable is not set.")

connect_args = {}
if DATABASE_URL.startswith("sqlite"):
    connect_args = {"check_same_thread": False}

engine = create_engine(
    DATABASE_URL,
    pool_pre_ping=True,
    connect_args=connect_args,
)

# Collect request-scoped SQL and pool timings only when diagnostics are enabled.
event.listen(engine, "before_cursor_execute", record_sql_duration.before)
event.listen(engine, "after_cursor_execute", record_sql_duration.after)
event.listen(engine, "handle_error", record_sql_duration.handle_error)
pool_diagnostics = ConnectionPoolDiagnostics(engine.pool)
pool_diagnostics.install()

SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)


class Base(DeclarativeBase):
    pass


def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
