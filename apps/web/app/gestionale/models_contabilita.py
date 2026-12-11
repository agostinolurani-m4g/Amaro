"""Modelli della contabilità: conti, categorie (sezioni del rendiconto) e prima nota."""
from __future__ import annotations

from sqlalchemy import (
    Boolean,
    Column,
    Date,
    DateTime,
    ForeignKey,
    Integer,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.orm import Mapped, relationship

from ..database import Base, TenantMixin


class LedgerAccount(TenantMixin, Base):
    """Conto: cassa contanti, conto in banca, incassi online."""

    __tablename__ = "ledger_accounts"

    id: Mapped[int] = Column(Integer, primary_key=True)
    name: Mapped[str] = Column(String(120), nullable=False)
    kind: Mapped[str] = Column(String(10), nullable=False, default="banca")  # cassa|banca|online
    iban: Mapped[str | None] = Column(String(40))
    opening_balance_cents: Mapped[int] = Column(Integer, nullable=False, default=0)
    opening_date: Mapped[Date | None] = Column(Date)
    is_active: Mapped[bool] = Column(Boolean, nullable=False, default=True)
    position: Mapped[int] = Column(Integer, nullable=False, default=0)


class AccountingCategory(TenantMixin, Base):
    """Voce del rendiconto per cassa (sezioni A-E, Mod. D DM 5/3/2020)."""

    __tablename__ = "accounting_categories"

    id: Mapped[int] = Column(Integer, primary_key=True)
    name: Mapped[str] = Column(String(160), nullable=False)
    kind: Mapped[str] = Column(String(10), nullable=False)  # entrata|uscita
    section: Mapped[str] = Column(String(1), nullable=False, default="A")
    system_key: Mapped[str | None] = Column(String(40))
    is_active: Mapped[bool] = Column(Boolean, nullable=False, default=True)
    position: Mapped[int] = Column(Integer, nullable=False, default=0)


class LedgerEntry(TenantMixin, Base):
    """Movimento di prima nota."""

    __tablename__ = "ledger_entries"
    __table_args__ = (
        UniqueConstraint("organization_id", "source", "source_ref", name="uq_ledger_source"),
        UniqueConstraint("organization_id", "receipt_year", "receipt_number", name="uq_ledger_receipt"),
    )

    id: Mapped[int] = Column(Integer, primary_key=True)
    date: Mapped[Date] = Column(Date, nullable=False, index=True)
    kind: Mapped[str] = Column(String(10), nullable=False)  # entrata|uscita
    amount_cents: Mapped[int] = Column(Integer, nullable=False)  # sempre > 0
    category_id: Mapped[int] = Column(ForeignKey("accounting_categories.id"), nullable=False)
    account_id: Mapped[int] = Column(ForeignKey("ledger_accounts.id"), nullable=False)
    description: Mapped[str | None] = Column(String(300))
    counterparty: Mapped[str | None] = Column(String(200))
    member_id: Mapped[int | None] = Column(ForeignKey("members.id"))
    event_id: Mapped[int | None] = Column(ForeignKey("events.id"))
    payment_method: Mapped[str | None] = Column(String(20))
    document_ref: Mapped[str | None] = Column(String(80))
    source: Mapped[str] = Column(String(30), nullable=False, default="manuale")
    source_ref: Mapped[str | None] = Column(String(80))
    receipt_year: Mapped[int | None] = Column(Integer)
    receipt_number: Mapped[int | None] = Column(Integer)
    notes: Mapped[str | None] = Column(Text)
    created_by_label: Mapped[str | None] = Column(String(160))
    created_at: Mapped[DateTime] = Column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[DateTime] = Column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )

    category: Mapped["AccountingCategory"] = relationship("AccountingCategory")
    account: Mapped["LedgerAccount"] = relationship("LedgerAccount")
