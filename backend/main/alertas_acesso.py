"""Alertas, usuários, papéis, lista de IPs, auditoria, atividade, reset e raiz."""

from __future__ import annotations

import time
from ipaddress import ip_network

from fastapi import HTTPException, Query

import data

from . import apoio, metricas, nucleo

# ════════════════════════════════════════════════════════════
# ALERTS
# ════════════════════════════════════════════════════════════
ACK_MINUTES = 60


def _expire_acks():
    """Acknowledge silencia o alerta por uma hora; depois ele volta a gritar."""
    now = time.time()
    with nucleo.STATE_LOCK:
        for a in nucleo.STATE["alerts_open"]:
            if a.get("acked_until") and now >= a["acked_until"]:
                a.pop("acked_until", None)
                a["acked"] = False


@nucleo.app.get("/api/alerts")
def get_alerts():
    _expire_acks()
    return {
        "open": nucleo.STATE["alerts_open"],
        "closed_count": nucleo.STATE["alerts_closed_count"],
        "configs": nucleo.STATE["alert_configs"],
    }


@nucleo.app.post("/api/alerts/{aid}/acknowledge")
def acknowledge_alert(aid: int):
    with nucleo.STATE_LOCK:
        a = next((x for x in nucleo.STATE["alerts_open"] if x["id"] == aid), None)
        if not a:
            raise HTTPException(404, "Alerta não encontrado")
        if a.get("acked"):
            raise HTTPException(409, "Alerta já reconhecido.")
        a["acked"] = True
        a["acked_until"] = time.time() + ACK_MINUTES * 60
        a["acked_by"] = nucleo.ADMIN
        apoio._log_activity(nucleo.ADMIN, "ALERT ACK", a["target"], f"{a['title']} silenciado por {ACK_MINUTES}min")
    return {"ok": True, "alert": a, "minutes": ACK_MINUTES}


@nucleo.app.post("/api/alerts/{aid}/resolve")
def resolve_alert(aid: int):
    with nucleo.STATE_LOCK:
        a = next((x for x in nucleo.STATE["alerts_open"] if x["id"] == aid), None)
        if not a:
            raise HTTPException(404, "Alerta não encontrado")
        nucleo.STATE["alerts_open"].remove(a)
        nucleo.STATE["alerts_closed_count"] += 1
        apoio._log_activity(nucleo.ADMIN, "ALERT RESOLVE", a["target"], a["title"])
    return {"ok": True, "open": nucleo.STATE["alerts_open"], "closed_count": nucleo.STATE["alerts_closed_count"]}


@nucleo.app.post("/api/alerts/configs")
def add_alert_config(req: apoio.NewAlertConfig):
    with nucleo.STATE_LOCK:
        key = (req.cond.strip().lower(), req.target.strip().lower(), req.thresh.strip().lower())
        if any((c["cond"].lower(), c["target"].lower(), c["thresh"].lower()) == key for c in nucleo.STATE["alert_configs"]):
            raise HTTPException(409, "Já existe uma configuração com a mesma condição, alvo e limite.")
        last = max((int(c["id"].split("-")[1]) for c in nucleo.STATE["alert_configs"]), default=0)
        cfg = {"id": f"ac-{last + 1}", "cond": req.cond.strip(), "target": req.target.strip(),
               "thresh": req.thresh.strip(), "notify": req.notify.strip(), "on": True}
        nucleo.STATE["alert_configs"].insert(0, cfg)
    return cfg


@nucleo.app.delete("/api/alerts/configs/{cfg_id}")
def delete_alert_config(cfg_id: str):
    with nucleo.STATE_LOCK:
        cfg = next((c for c in nucleo.STATE["alert_configs"] if c["id"] == cfg_id), None)
        if not cfg:
            raise HTTPException(404, "Config não encontrada")
        nucleo.STATE["alert_configs"].remove(cfg)
    return {"ok": True}


# ════════════════════════════════════════════════════════════
# SECURITY
# ════════════════════════════════════════════════════════════
@nucleo.app.get("/api/users")
def get_users():
    return nucleo.STATE["users"]


@nucleo.app.post("/api/users")
def add_user(req: apoio.NewUser):
    with nucleo.STATE_LOCK:
        name = req.name.strip()
        if not name:
            raise HTTPException(422, "Username é obrigatório.")
        if not apoio.USER_NAME_RE.fullmatch(name):
            raise HTTPException(422, "Username inválido.")
        if any(x["name"] == name for x in nucleo.STATE["users"]):
            raise HTTPException(409, f'Usuário "{name}" já existe.')
        req.name = name
        u = {"name": req.name, "auth": req.auth, "roles": [req.role], "db": req.role.split("@")[-1] if "@" in req.role else "admin", "created": "just now", "status": "active"}
        nucleo.STATE["users"].insert(0, u)
        apoio._log_activity(nucleo.ADMIN, "USER CREATE", "Security", f"New user: {req.name}")
    return u


@nucleo.app.delete("/api/users/{name}")
def delete_user(name: str):
    with nucleo.STATE_LOCK:
        u = next((x for x in nucleo.STATE["users"] if x["name"] == name), None)
        if not u:
            raise HTTPException(404, "Usuário não encontrado")
        nucleo.STATE["users"].remove(u)
    return {"ok": True}


@nucleo.app.get("/api/roles")
def get_roles():
    return nucleo.STATE["roles"]


@nucleo.app.post("/api/roles")
def add_role(req: apoio.NewRole):
    if not apoio.ROLE_NAME_RE.fullmatch(req.name):
        raise HTTPException(422, "Nome de role inválido.")
    with nucleo.STATE_LOCK:
        if any(r["name"] == req.name for r in nucleo.STATE["roles"]):
            raise HTTPException(409, f'Role "{req.name}" já existe.')
        r = {"name": req.name, "priv": req.priv, "inherits": req.inherits, "users": 0}
        nucleo.STATE["roles"].insert(0, r)
    return r


@nucleo.app.delete("/api/roles/{name}")
def delete_role(name: str):
    with nucleo.STATE_LOCK:
        r = next((x for x in nucleo.STATE["roles"] if x["name"] == name), None)
        if not r:
            raise HTTPException(404, "Role não encontrada")
        nucleo.STATE["roles"].remove(r)
    return {"ok": True}


@nucleo.app.get("/api/security/ip")
def get_ips():
    return nucleo.STATE["ip_access_list"]


def _same_network(a: str, b: str) -> bool:
    try:
        return ip_network(a, strict=False) == ip_network(b, strict=False)
    except ValueError:
        return False


@nucleo.app.post("/api/security/ip")
def add_ip(req: apoio.NewIP):
    with nucleo.STATE_LOCK:
        if any(_same_network(e["ip"], req.ip) for e in nucleo.STATE["ip_access_list"]):
            raise HTTPException(409, f"{req.ip} já está na API access list.")
        entry = {"ip": req.ip, "comment": req.comment or "—", "added": "just now"}
        nucleo.STATE["ip_access_list"].append(entry)
    return entry


@nucleo.app.delete("/api/security/ip")
def delete_ip(ip: str = Query(min_length=3, max_length=64)):
    """Remove pela rede (chave estável), não pela posição na lista."""
    with nucleo.STATE_LOCK:
        e = next((x for x in nucleo.STATE["ip_access_list"] if x["ip"] == ip or _same_network(x["ip"], ip)), None)
        if not e:
            raise HTTPException(404, "IP não encontrado")
        nucleo.STATE["ip_access_list"].remove(e)
    return {"ok": True}


@nucleo.app.get("/api/audit")
def get_audit():
    return nucleo.STATE["audit_events"]


# ════════════════════════════════════════════════════════════
# ACTIVITY / RESET
# ════════════════════════════════════════════════════════════
@nucleo.app.get("/api/activity")
def get_activity():
    return nucleo.STATE["activity"]


@nucleo.app.post("/api/reset")
def reset_demo():
    """Volta 100% ao seed: estado, séries de métricas, operações vivas e o
    último scan do Performance Advisor (coberto por teste)."""
    with nucleo.STATE_LOCK:
        nucleo.STATE = data.seed()
        metricas._WALKS.clear()
        metricas._RT_OPS.clear()
        metricas._PERF_LAST_AVG_MS["value"] = None
    return {"ok": True}


@nucleo.app.get("/")
def root():
    return {"service": "MongoDB Ops Manager — Demo API", "docs": "/docs", "status": "ok", "simulated": True}
