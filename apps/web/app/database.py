from __future__ import annotations

from typing import Generator

from sqlalchemy import Column, Integer, create_engine
from sqlalchemy.orm import Session, declarative_base, sessionmaker

from .config import settings

connect_args: dict[str, object] = {}
if settings.database_url.startswith('sqlite'):
    connect_args['check_same_thread'] = False

engine = create_engine(settings.database_url, connect_args=connect_args, future=True)
SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine, future=True)
Base = declarative_base()

# Società "di casa": quella del sito pubblico (amarobici.it) e dei dati esistenti.
DEFAULT_ORG_ID = 1


class TenantMixin:
    """Righe che appartengono a una società (gestionale multi-società).

    Le query ORM vengono filtrate in automatico sulla società attiva
    (vedi `app.gestionale.tenancy`); le nuove righe la ricevono al flush.
    """

    organization_id = Column(
        Integer,
        nullable=False,
        default=DEFAULT_ORG_ID,
        server_default=str(DEFAULT_ORG_ID),
        index=True,
    )


def get_session() -> Generator[Session, None, None]:
    session = SessionLocal()
    try:
        yield session
    finally:
        session.close()
