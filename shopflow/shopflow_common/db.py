"""DB helpers. Defaults to SQLite for zero-dependency local dev;
set DATABASE_URL to a postgresql+psycopg:// URL for the containerized setup.
"""

import os
from collections.abc import Generator
from contextlib import contextmanager

from sqlalchemy import create_engine
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker


class Base(DeclarativeBase):
    pass


def _database_url(default_name: str) -> str:
    return os.environ.get("DATABASE_URL", f"sqlite:///./{default_name}.db")


def make_engine(service_name: str):
    url = _database_url(service_name)
    connect_args = {"check_same_thread": False} if url.startswith("sqlite") else {}
    return create_engine(url, connect_args=connect_args, pool_pre_ping=True)


def make_sessionmaker(engine):
    return sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)


@contextmanager
def session_scope(SessionLocal) -> Generator[Session, None, None]:
    db = SessionLocal()
    try:
        yield db
        db.commit()
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()
