"""Liveness, busca de cluster, relógio, checagem de versão e os modelos de requisição."""

from __future__ import annotations

import re
from datetime import datetime, timezone
from ipaddress import ip_network
from typing import Literal, Optional

from fastapi import HTTPException
from pydantic import BaseModel, Field, field_validator

from . import nucleo

@nucleo.app.get("/health/live")
def health_live():
    return {"ok": True, "service": "ops-manager-demo"}


def find_cluster(cid: str):
    return next((c for c in nucleo.STATE["clusters"] if c["id"] == cid), None)


def _utcnow() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def _now_str() -> str:
    return _utcnow().strftime("%Y-%m-%d %H:%M")


def _parse_ts(value: str) -> Optional[datetime]:
    for fmt in nucleo.TS_FORMATS:
        try:
            return datetime.strptime(value, fmt)
        except (TypeError, ValueError):
            continue
    return None


def _vtuple(version: str) -> tuple:
    return tuple(int(x) for x in version.split("-")[0].split("."))


def _series(version: str) -> str:
    major, minor, *_ = _vtuple(version)
    return f"{major}.{minor}"


def _check_known_version(version: str):
    if _series(version) not in nucleo.RELEASE_SERIES:
        raise HTTPException(
            422,
            f"Versão {version} fora do catálogo da demo (release series {', '.join(nucleo.RELEASE_SERIES)}).",
        )


def _support_warning(version: str) -> Optional[str]:
    """Recusa série EOL no Ops Manager 9.0; devolve aviso para série Deprecated."""
    s = _series(version)
    status = nucleo.SUPPORT_MATRIX.get(s)
    if status == "eol":
        raise HTTPException(
            422,
            f"MongoDB {s} é EOL no Ops Manager {nucleo.OPS_MANAGER_VERSION} (matriz de compatibilidade): use 7.0, 8.0 ou 9.0.",
        )
    if status == "deprecated":
        return f"MongoDB {s} está Deprecated no Ops Manager {nucleo.OPS_MANAGER_VERSION}: ainda funciona, mas o suporte sai na próxima versão. Planeje o upgrade."
    return None


# ── Modelos de request ───────────────────────────────────────
class NewCluster(BaseModel):
    name: str = Field(min_length=1, max_length=64)
    type: Literal["Replica Set", "Sharded Cluster", "Standalone"]
    version: str = Field(default="7.0.5", max_length=32, pattern=nucleo.VERSION_PATTERN)
    members: int = Field(default=3, ge=1, le=12)
    port: int = Field(default=27017, ge=1, le=65535)


class NewNode(BaseModel):
    host: Optional[str] = Field(default=None, min_length=3, max_length=255)
    role: Literal["PRIMARY", "SECONDARY", "Primary", "Secondary"] = "Secondary"

    @field_validator("host")
    @classmethod
    def valid_host(cls, value: str | None) -> str | None:
        if value is None:
            return value
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9.-]{0,239}:\d{1,5}", value):
            raise ValueError("host deve usar o formato hostname:porta")
        port = int(value.rsplit(":", 1)[1])
        if not 1 <= port <= 65535:
            raise ValueError("porta fora da faixa válida")
        return value


class EditCluster(BaseModel):
    version: Optional[str] = Field(default=None, max_length=32, pattern=nucleo.VERSION_PATTERN)
    oplog: Optional[str] = Field(default=None, max_length=32)
    cache: Optional[str] = Field(default=None, max_length=32)
    log_level: Optional[str] = Field(default=None, max_length=16)


class UpgradeReq(BaseModel):
    target_version: str = Field(max_length=32, pattern=nucleo.VERSION_PATTERN)


# Name rules live in the routes, not in Field(pattern=...): a pydantic 422 carries a list of
# objects and an English message, while mock.js answers one string in Portuguese. The routes
# raise the same text as the mock. The 4096 cap only keeps absurd bodies out.
USER_NAME_RE = re.compile(r"[A-Za-z0-9._@-]{1,128}")
ROLE_NAME_RE = re.compile(r"[A-Za-z0-9._-]{1,128}")


class NewUser(BaseModel):
    name: str = Field(default="", max_length=4096)
    auth: Literal["SCRAM-SHA-1", "SCRAM-SHA-256", "LDAP", "X.509"] = "SCRAM-SHA-256"
    role: str = Field(default="read@analytics", min_length=3, max_length=128)


class NewRole(BaseModel):
    name: str = Field(default="", max_length=4096)
    priv: str = Field(default="find", min_length=1, max_length=128)
    inherits: str = Field(default="(none)", max_length=128)


class NewAlertConfig(BaseModel):
    cond: str = Field(min_length=1, max_length=160)
    thresh: str = Field(min_length=1, max_length=64)
    target: str = Field(min_length=1, max_length=128)
    notify: str = Field(default="Email", min_length=1, max_length=64)


class NewRestore(BaseModel):
    cluster: str = Field(min_length=1, max_length=64)
    point: Optional[str] = Field(default=None, min_length=1, max_length=32)
    target: str = Field(default="same", min_length=1, max_length=64)
    snapshot_id: Optional[str] = Field(default=None, pattern=r"^snap-\d{1,8}$")


class NewIP(BaseModel):
    ip: str = Field(min_length=3, max_length=64)
    comment: str = Field(default="", max_length=240)

    @field_validator("ip")
    @classmethod
    def valid_network(cls, value: str) -> str:
        try:
            ip_network(value, strict=False)
        except ValueError as error:
            raise ValueError("IP ou CIDR inválido") from error
        return value


def _log_activity(user, action, resource, details):
    nucleo.STATE["activity"].insert(0, {"time": _now_str(), "user": user, "action": action, "resource": resource, "details": details})
