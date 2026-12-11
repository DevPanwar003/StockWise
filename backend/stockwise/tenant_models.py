"""Catalog identities and trusted gateway memberships."""
from sqlalchemy import Boolean, ForeignKey, String
from sqlalchemy.orm import Mapped, mapped_column

from .db import Base

LEGACY_TENANT = "00000000-0000-4000-8000-000000000001"


class Tenant(Base):
    __tablename__ = "tenants"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    enabled: Mapped[bool] = mapped_column(Boolean)


class Membership(Base):
    __tablename__ = "tenant_memberships"

    issuer: Mapped[str] = mapped_column(String(255), primary_key=True)
    subject: Mapped[str] = mapped_column(String(255), primary_key=True)
    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenants.id"), primary_key=True)
    role: Mapped[str] = mapped_column(String(8))
    revision: Mapped[int] = mapped_column()
    enabled: Mapped[bool] = mapped_column(Boolean)


class WorkspaceIdentity(Base):
    __tablename__ = "workspace_identity"

    singleton: Mapped[int] = mapped_column(primary_key=True, autoincrement=False)
    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenants.id"), unique=True)
