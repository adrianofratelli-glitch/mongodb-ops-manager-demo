"""Laboratório real do Performance Advisor (/api/lab/*)."""

from __future__ import annotations

from typing import Optional

from fastapi import Depends, Header, HTTPException

import lab

from . import apoio, nucleo

# ════════════════════════════════════════════════════════════
# LABORATÓRIO REAL DO PERFORMANCE ADVISOR (opcional, MongoDB de verdade)
# ════════════════════════════════════════════════════════════
def _lab_call(fn, *args):
    try:
        return fn(*args)
    except lab.LabError as error:
        raise HTTPException(error.status, error.detail) from None
    except HTTPException:
        raise
    except Exception as error:  # noqa: BLE001 — infra (rede, auth) não vira 500 cru
        raise HTTPException(502, f"MongoDB do laboratório falhou ({type(error).__name__}); a demo simulada continua.") from None


def _lab_action(x_lab_action: Optional[str] = Header(default=None)):
    """As rotas que escrevem no MongoDB exigem um header próprio: um POST simples
    (form ou <img>/fetch sem preflight) de outra origem não consegue enviá-lo, e
    o CORS só libera o preflight para a origem do frontend."""
    if x_lab_action != "1":
        raise HTTPException(403, "Ação do laboratório exige o header X-Lab-Action: 1.")


@nucleo.app.get("/api/lab")
def lab_status():
    return _lab_call(lab.status)


@nucleo.app.post("/api/lab/seed", dependencies=[Depends(_lab_action)])
def lab_seed(force: bool = False):
    out = _lab_call(lab.seed, force)
    if not out.get("skipped"):
        with nucleo.STATE_LOCK:
            apoio._log_activity(nucleo.ADMIN, "LAB SEED", "opsmgr_lab", f"Coleções fictícias recriadas em {out['seconds']}s")
    return out


@nucleo.app.get("/api/lab/explain/{sid}")
def lab_explain(sid: str):
    return _lab_call(lab.explain, sid)


@nucleo.app.post("/api/lab/index/{sid}", dependencies=[Depends(_lab_action)])
def lab_create_index(sid: str):
    out = _lab_call(lab.create_index, sid)
    with nucleo.STATE_LOCK:
        apoio._log_activity(nucleo.ADMIN, "LAB INDEX", sid, f"createIndex real: docs examinados {out['before']['docs_examined']} → {out['after']['docs_examined']}")
    return out


@nucleo.app.post("/api/lab/reset", dependencies=[Depends(_lab_action)])
def lab_reset():
    out = _lab_call(lab.reset_indexes)
    with nucleo.STATE_LOCK:
        apoio._log_activity(nucleo.ADMIN, "LAB RESET", "opsmgr_lab", f"{len(out['dropped'])} índice(s) do laboratório removido(s)")
    return out
