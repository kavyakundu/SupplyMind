import os

from sqlalchemy import create_engine, inspect, text
from sqlalchemy.orm import DeclarativeBase, sessionmaker
from sqlalchemy.pool import StaticPool

DB_URL = os.environ.get("SUPPLYMIND_DB", "sqlite:///supplymind.db")


class Base(DeclarativeBase):
    pass


def make_engine(url: str = DB_URL):
    if url.startswith("sqlite") and ":memory:" in url:
        return create_engine(url, connect_args={"check_same_thread": False}, poolclass=StaticPool)
    return create_engine(url, connect_args={"check_same_thread": False} if url.startswith("sqlite") else {})


engine = make_engine()
SessionLocal = sessionmaker(bind=engine, expire_on_commit=False)


def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


# Columns added after the first release. `create_all` never alters existing tables, so they are added explicitly.
_ADDED_COLUMNS = {
    "networks": [("updated_at", "DATETIME"), ("archived_at", "DATETIME")],
    "runs": [("network_snapshot", "JSON")],
    "decisions": [("detail", "JSON")],
}


def ensure_schema(eng=None) -> dict:
    """Create missing tables, add missing columns to existing ones, and freeze history that predates snapshots.
    Safe to call on every start (idempotent). Existing rows are never modified except to add the new, nullable
    columns and to backfill `runs.network_snapshot` for runs that have none."""
    from .snapshots import backfill_snapshots           # local import: snapshots imports the ORM, which imports this module

    eng = eng or engine
    Base.metadata.create_all(eng)
    added = []
    with eng.begin() as cn:
        for table, cols in _ADDED_COLUMNS.items():
            existing = {c["name"] for c in inspect(cn).get_columns(table)}
            for name, ddl in cols:
                if name not in existing:
                    cn.execute(text(f"ALTER TABLE {table} ADD COLUMN {name} {ddl}"))
                    added.append(f"{table}.{name}")
    with sessionmaker(bind=eng, expire_on_commit=False)() as db:
        backfilled = backfill_snapshots(db)
    return {"added_columns": added, "backfilled_runs": backfilled}
