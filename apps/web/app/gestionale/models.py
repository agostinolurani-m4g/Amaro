"""Modelli di base del gestionale: società, utenti dello staff, ruoli, registro attività.

Le tabelle di area (contabilità, comunicazioni…) stanno in `models_<area>.py` di questo
package: `ensure_gestionale_schema()` le importa tutte da sé.
"""
from __future__ import annotations

import json

from sqlalchemy import (
    Boolean,
    Column,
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

# Funzionalità attivabili per società (le gestisce il superadmin).
FEATURES: dict[str, str] = {
    "acsi": "Tesseramento ACSI (Excel, invio automatico)",
    "sito": "Sito pubblico collegato (foto, blog, uscite, merch)",
    "m4g": "Move for Gaza (gestione evento dedicata)",
    "lupo": "Lupo Ammaro (app allenamento soci)",
}

LEGAL_FORMS = ["ASD", "SSD", "APS", "ETS", "ODV", "Altro"]


class Organization(Base):
    """Una società sportiva che usa il gestionale."""

    __tablename__ = "organizations"

    id: Mapped[int] = Column(Integer, primary_key=True)
    slug: Mapped[str] = Column(String(80), unique=True, nullable=False)
    name: Mapped[str] = Column(String(160), nullable=False)  # nome breve (menu, email)
    legal_name: Mapped[str | None] = Column(String(240))  # denominazione completa
    legal_form: Mapped[str | None] = Column(String(20))  # ASD, SSD, APS…
    tax_code: Mapped[str | None] = Column(String(32))  # codice fiscale
    vat_number: Mapped[str | None] = Column(String(32))
    address: Mapped[str | None] = Column(String(240))
    city: Mapped[str | None] = Column(String(120))
    province: Mapped[str | None] = Column(String(4))
    postal_code: Mapped[str | None] = Column(String(10))
    email: Mapped[str | None] = Column(String(160))
    pec: Mapped[str | None] = Column(String(160))
    phone: Mapped[str | None] = Column(String(40))
    website: Mapped[str | None] = Column(String(240))
    iban: Mapped[str | None] = Column(String(40))
    pay_paypal: Mapped[str | None] = Column(String(255))  # link PayPal.me, pool o email dell'account
    pay_satispay: Mapped[str | None] = Column(String(255))  # link o numero Satispay
    logo_url: Mapped[str | None] = Column(String(255))
    primary_color: Mapped[str | None] = Column(String(9))  # "#4b0d36"
    sports: Mapped[str | None] = Column(String(240))  # "Ciclismo, Atletica"
    affiliation_body: Mapped[str | None] = Column(String(80))  # ente: ACSI, FCI, UISP…
    affiliation_code: Mapped[str | None] = Column(String(60))
    registry_number: Mapped[str | None] = Column(String(60))  # RAS / RUNTS
    membership_fee_cents: Mapped[int | None] = Column(Integer)  # quota associativa base
    fiscal_year_start_month: Mapped[int] = Column(Integer, nullable=False, default=1)
    hostnames: Mapped[str | None] = Column(Text)  # domini del sito pubblico, uno per riga
    features_json: Mapped[str | None] = Column(Text)  # {"acsi": true, ...}
    is_active: Mapped[bool] = Column(Boolean, nullable=False, default=True)
    created_at: Mapped[DateTime] = Column(DateTime(timezone=True), server_default=func.now())

    memberships: Mapped[list["OrgMembership"]] = relationship(
        "OrgMembership", back_populates="organization", cascade="all, delete-orphan"
    )

    @property
    def features(self) -> dict[str, bool]:
        try:
            data = json.loads(self.features_json or "{}")
        except ValueError:
            data = {}
        return {key: bool(data.get(key)) for key in FEATURES}

    def feature(self, key: str) -> bool:
        return self.features.get(key, False)

    def set_features(self, values: dict[str, bool]) -> None:
        self.features_json = json.dumps({k: bool(values.get(k)) for k in FEATURES})

    @property
    def host_list(self) -> list[str]:
        raw = (self.hostnames or "").replace(",", "\n")
        return [h.strip().lower() for h in raw.splitlines() if h.strip()]

    @property
    def display_name(self) -> str:
        return self.legal_name or self.name

    @property
    def accent(self) -> str:
        color = (self.primary_color or "").strip()
        if len(color) in (4, 7) and color.startswith("#"):
            return color
        return "#4b0d36"


class StaffUser(Base):
    """Persona che accede al gestionale (consiglio direttivo, segreteria, tesoriere…)."""

    __tablename__ = "staff_users"

    id: Mapped[int] = Column(Integer, primary_key=True)
    login: Mapped[str] = Column(String(160), unique=True, nullable=False)  # email o nome utente
    email: Mapped[str | None] = Column(String(160))
    full_name: Mapped[str | None] = Column(String(160))
    password_hash: Mapped[str] = Column(String(255), nullable=False)
    is_superadmin: Mapped[bool] = Column(Boolean, nullable=False, default=False)
    is_active: Mapped[bool] = Column(Boolean, nullable=False, default=True)
    must_change_password: Mapped[bool] = Column(Boolean, nullable=False, default=False)
    last_login_at: Mapped[DateTime | None] = Column(DateTime(timezone=True))
    created_at: Mapped[DateTime] = Column(DateTime(timezone=True), server_default=func.now())

    memberships: Mapped[list["OrgMembership"]] = relationship(
        "OrgMembership", back_populates="user", cascade="all, delete-orphan"
    )

    @property
    def label(self) -> str:
        return self.full_name or self.email or self.login


class OrgMembership(Base):
    """Ruolo di un utente dello staff in una società."""

    __tablename__ = "staff_memberships"
    __table_args__ = (UniqueConstraint("user_id", "organization_id", name="uq_staff_membership"),)

    id: Mapped[int] = Column(Integer, primary_key=True)
    user_id: Mapped[int] = Column(ForeignKey("staff_users.id"), nullable=False, index=True)
    organization_id: Mapped[int] = Column(
        ForeignKey("organizations.id"), nullable=False, index=True
    )
    role: Mapped[str] = Column(String(30), nullable=False, default="lettura")
    created_at: Mapped[DateTime] = Column(DateTime(timezone=True), server_default=func.now())

    user: Mapped["StaffUser"] = relationship("StaffUser", back_populates="memberships")
    organization: Mapped["Organization"] = relationship(
        "Organization", back_populates="memberships"
    )


class AuditLog(TenantMixin, Base):
    """Registro attività: chi ha fatto cosa nel gestionale."""

    __tablename__ = "audit_log"

    id: Mapped[int] = Column(Integer, primary_key=True)
    user_id: Mapped[int | None] = Column(Integer)
    user_label: Mapped[str | None] = Column(String(160))
    action: Mapped[str] = Column(String(40), nullable=False)  # crea, modifica, elimina, invia…
    entity: Mapped[str] = Column(String(60), nullable=False)  # socio, evento, movimento…
    entity_id: Mapped[int | None] = Column(Integer)
    summary: Mapped[str | None] = Column(Text)
    ip: Mapped[str | None] = Column(String(64))
    created_at: Mapped[DateTime] = Column(
        DateTime(timezone=True), server_default=func.now(), index=True
    )
