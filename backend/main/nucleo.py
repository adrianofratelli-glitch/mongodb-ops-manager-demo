"""App FastAPI, CORS, estado em memória (STATE, STATE_LOCK) e constantes do produto."""

from __future__ import annotations

from threading import RLock

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

import data

app = FastAPI(title="MongoDB Ops Manager — Demo API", version="1.4.0")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://127.0.0.1:5377", "http://localhost:5377"],
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
)

# ── Estado global em memória ─────────────────────────────────
STATE = data.seed()
STATE_LOCK = RLock()
# Versão exibida da plataforma simulada e do MongoDB Agent empacotado com ela
# (release notes do Ops Manager: 9.0.0 em 2026-09-29 com Agent 109.0.0.9285-1;
# 9.0.1 em 2026-10-05 com Agent 109.0.1.9309-1).
# Fonte única (backend e mock): frontend/src/api/product_status.json, conferido na
# doc oficial na data de `checked_on` (detalhes em docs/status-de-produto.md).
PRODUCT = data.product_status()
OPS_MANAGER_VERSION = PRODUCT["ops_manager_version"]
AGENT_LATEST = PRODUCT["agent_latest"]
AGENT_SEED = PRODUCT["agent_seed"]  # versão dos agents no seed (antes do "Upgrade All")
# Matriz de compatibilidade do Ops Manager 9.0: supported / deprecated / eol.
SUPPORT_MATRIX = PRODUCT["support_matrix"]
ADMIN = "admin@mongodb-brazil.com"

# Release series que a demo conhece. O Ops Manager só faz upgrade de uma
# release series por vez (6.0 → 7.0 → 8.0 → 9.0), nunca pulando uma.
RELEASE_SERIES = ["4.4", "5.0", "6.0", "7.0", "8.0", "9.0"]
VERSION_PATTERN = r"^\d+\.\d+\.\d+(?:-[A-Za-z0-9.-]+)?$"
UPGRADE_SECONDS_PER_NODE = 3
RESYNC_SECONDS = 25
TS_FORMATS = ("%Y-%m-%d %H:%M", "%Y-%m-%dT%H:%M", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%d %H:%M:%S")
