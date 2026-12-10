"""Comandi da terminale per il gestionale.

    python -m app.gestionale.cli crea-superadmin --login me@esempio.it --password "..." [--nome "Nome"]
    python -m app.gestionale.cli crea-societa --nome "ASD Prova" --slug asd-prova --admin-login presidente@esempio.it

Le funzioni `ensure_staff_user` e `provision_organization` sono usate anche dalla pagina Piattaforma.
"""
from __future__ import annotations

import argparse
import re
import sys

from sqlalchemy import func, or_
from sqlalchemy.orm import Session

from . import ensure_gestionale_schema, security
from .models import FEATURES, Organization, OrgMembership, StaffUser

SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9-]{1,78}[a-z0-9]$")


def normalize_login(raw: str | None) -> str:
    return (raw or "").strip().lower()


def find_user(db: Session, login: str) -> StaffUser | None:
    login = normalize_login(login)
    if not login:
        return None
    return (
        db.query(StaffUser)
        .filter(or_(StaffUser.login == login, func.lower(StaffUser.email) == login))
        .first()
    )


def slug_taken(db: Session, slug: str) -> bool:
    return db.query(Organization.id).filter(Organization.slug == slug).first() is not None


def ensure_staff_user(
    db: Session, login: str, full_name: str | None = None
) -> tuple[StaffUser, str | None]:
    """Trova o crea lo StaffUser. Restituisce (utente, password temporanea o None se già esisteva).

    Un utente disattivato viene riattivato con una nuova password temporanea.
    """
    login = normalize_login(login)
    user = find_user(db, login)
    if user is not None:
        if user.is_active:
            return user, None
        temp = security.generate_temp_password()
        user.is_active = True
        user.password_hash = security.hash_password(temp)
        user.must_change_password = True
        return user, temp
    temp = security.generate_temp_password()
    user = StaffUser(
        login=login,
        email=login if "@" in login else None,
        full_name=(full_name or "").strip() or None,
        password_hash=security.hash_password(temp),
        must_change_password=True,
    )
    db.add(user)
    db.flush()
    return user, temp


def add_membership(db: Session, user: StaffUser, org_id: int, role: str) -> OrgMembership:
    membership = (
        db.query(OrgMembership)
        .filter(OrgMembership.user_id == user.id, OrgMembership.organization_id == org_id)
        .first()
    )
    if membership is None:
        membership = OrgMembership(user_id=user.id, organization_id=org_id, role=role)
        db.add(membership)
    else:
        membership.role = role
    return membership


def provision_organization(
    db: Session,
    *,
    name: str,
    slug: str,
    admin_login: str,
    admin_name: str | None = None,
    legal_form: str | None = None,
    email: str | None = None,
    features: dict[str, bool] | None = None,
) -> tuple[Organization, StaffUser, str | None]:
    """Crea società + primo amministratore (senza commit)."""
    slug = (slug or "").strip().lower()
    if not name.strip():
        raise ValueError("Il nome della società è obbligatorio.")
    if not SLUG_RE.match(slug):
        raise ValueError("L'indirizzo breve (slug) usa solo lettere minuscole, numeri e trattini.")
    if slug_taken(db, slug):
        raise ValueError("Esiste già una società con questo indirizzo breve.")
    if not normalize_login(admin_login):
        raise ValueError("Indica l'email o il nome utente del primo amministratore.")
    org = Organization(
        slug=slug,
        name=name.strip()[:160],
        legal_form=legal_form or None,
        email=(email or "").strip() or None,
        is_active=True,
    )
    org.set_features(features or {})
    db.add(org)
    db.flush()
    user, temp = ensure_staff_user(db, admin_login, admin_name)
    add_membership(db, user, org.id, "admin")
    return org, user, temp


def crea_superadmin(login: str, password: str, nome: str | None = None) -> StaffUser:
    problem = security.password_problem(password)
    if problem:
        raise ValueError(problem)
    from ..database import SessionLocal

    login = normalize_login(login)
    if not login:
        raise ValueError("Indica il login.")
    with SessionLocal() as db:
        user = find_user(db, login)
        if user is None:
            user = StaffUser(
                login=login,
                email=login if "@" in login else None,
                full_name=(nome or "").strip() or None,
                password_hash="",
            )
            db.add(user)
        user.password_hash = security.hash_password(password)
        user.is_superadmin = True
        user.is_active = True
        user.must_change_password = False
        if nome:
            user.full_name = nome.strip()
        db.commit()
        db.refresh(user)
        db.expunge(user)
        return user


def crea_societa(nome: str, slug: str, admin_login: str, admin_nome: str | None = None) -> tuple[Organization, str | None]:
    from ..database import SessionLocal

    with SessionLocal() as db:
        org, user, temp = provision_organization(
            db, name=nome, slug=slug, admin_login=admin_login, admin_name=admin_nome
        )
        db.commit()
        db.refresh(org)
        db.expunge(org)
        return org, temp


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m app.gestionale.cli")
    sub = parser.add_subparsers(dest="command", required=True)
    p1 = sub.add_parser("crea-superadmin", help="Crea (o promuove) un superadmin della piattaforma")
    p1.add_argument("--login", required=True)
    p1.add_argument("--password", required=True)
    p1.add_argument("--nome")
    p2 = sub.add_parser("crea-societa", help="Crea una società con il suo primo amministratore")
    p2.add_argument("--nome", required=True)
    p2.add_argument("--slug", required=True)
    p2.add_argument("--admin-login", required=True)
    p2.add_argument("--admin-nome")
    args = parser.parse_args(argv)

    ensure_gestionale_schema()
    try:
        if args.command == "crea-superadmin":
            user = crea_superadmin(args.login, args.password, args.nome)
            print(f"Superadmin pronto: {user.login}")
        else:
            org, temp = crea_societa(args.nome, args.slug, args.admin_login, args.admin_nome)
            print(f"Società creata: {org.name} (n. {org.id}, slug {org.slug})")
            if temp:
                print(f"Password temporanea di {args.admin_login}: {temp}")
            else:
                print(f"{args.admin_login} esisteva già: collegato come amministratore.")
    except ValueError as exc:
        print(f"Errore: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
