"""Rotas de clusters: criar, apagar, editar, nó, step down, resync, upgrade."""

from __future__ import annotations

import re
import time

from fastapi import HTTPException

from . import apoio, ciclo, nucleo

# ════════════════════════════════════════════════════════════
# CLUSTERS / DEPLOYMENTS
# ════════════════════════════════════════════════════════════
@nucleo.app.get("/api/clusters")
def list_clusters():
    ciclo._advance_all()
    return nucleo.STATE["clusters"]


@nucleo.app.post("/api/clusters")
def create_cluster(req: apoio.NewCluster):
    name = req.name.strip()
    if not name:
        raise HTTPException(422, "Nome do cluster é obrigatório.")
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}", name):
        raise HTTPException(422, "Nome inválido: use letras, números, ponto, hífen ou underscore (até 64).")
    apoio._check_known_version(req.version)
    warning = apoio._support_warning(req.version)
    req.name = name
    with nucleo.STATE_LOCK:
        if apoio.find_cluster(req.name):
            raise HTTPException(409, f'Cluster "{req.name}" já existe.')
        type_key = {"Replica Set": "rs", "Sharded Cluster": "sharded", "Standalone": "standalone"}[req.type]
        members = 1 if type_key == "standalone" else req.members
        nodes = []
        for i in range(members):
            role = "Standalone" if type_key == "standalone" else ("PRIMARY" if i == 0 else "SECONDARY")
            nodes.append({
                "host": f"{req.name}-node-0{i+1}.mongodb-brazil.internal:{req.port}",
                "role": role, "version": req.version, "status": "green",
                "uptime": "just now", "conn": 0, "disk": 5, "lag": "—" if i == 0 else "0.0s",
            })
        cluster = {"id": req.name, "type": type_key, "name": req.name, "version": req.version, "status": "healthy", "nodes": nodes}
        nucleo.STATE["clusters"].append(cluster)
        ciclo._register_agents(cluster)
        apoio._log_activity(nucleo.ADMIN, "CREATE", req.name, f"Provisioned {req.type} with {members} node(s)")
    return {**cluster, "warning": warning} if warning else cluster


@nucleo.app.delete("/api/clusters/{cid}")
def delete_cluster(cid: str):
    ciclo._advance_all()
    with nucleo.STATE_LOCK:
        c = apoio.find_cluster(cid)
        if not c:
            raise HTTPException(404, "Cluster não encontrado")
        # Recusa como o Ops Manager: o destino está sendo reescrito pela
        # Automation e a origem é dona dos snapshots usados no job (remover o
        # deployment do Ops Manager apaga os snapshots associados).
        job = ciclo._active_restore(c["name"])
        if job:
            role = "destino" if ciclo._restore_into(c["name"]) is job else "origem"
            raise HTTPException(409, f"Não é possível terminar {c['name']}: é {role} do restore {job['id']} em andamento; aguarde concluir.")
        nucleo.STATE["clusters"].remove(c)
        ciclo._drop_agents(c)
        closed = ciclo._close_alerts_for(c["name"])
        apoio._log_activity(nucleo.ADMIN, "TERMINATE", cid, "Cluster terminated")
        if closed:
            apoio._log_activity("System", "ALERT CLOSE", cid, f"{closed} alerta(s) fechado(s) junto com o cluster")
    return {"ok": True, "agents_removed": True, "alerts_closed": closed}


@nucleo.app.put("/api/clusters/{cid}")
def edit_cluster(cid: str, req: apoio.EditCluster):
    ciclo._advance_all()
    with nucleo.STATE_LOCK:
        c = apoio.find_cluster(cid)
        if not c:
            raise HTTPException(404, "Cluster não encontrado")
        if req.version:
            ciclo._start_upgrade(c, req.version, nucleo.ADMIN, "edit")
        changes = {k: v for k, v in {"oplog": req.oplog, "cache": req.cache, "log_level": req.log_level}.items() if v}
        if changes:
            c.setdefault("config", {}).update(changes)
            apoio._log_activity(nucleo.ADMIN, "EDIT", cid, "Config applied via Automation: " + ", ".join(f"{k}={v}" for k, v in changes.items()))
    return c


@nucleo.app.post("/api/clusters/{cid}/nodes")
def add_node(cid: str, req: apoio.NewNode):
    ciclo._advance_all()
    with nucleo.STATE_LOCK:
        c = apoio.find_cluster(cid)
        if not c:
            raise HTTPException(404, "Cluster não encontrado")
        if c["type"] != "rs":
            raise HTTPException(409, "Add Node vale só para replica set (sharded: adicione um shard; standalone: converta em replica set).")
        if ciclo._busy_reason(c):
            raise HTTPException(409, f"Não é possível adicionar nó: {ciclo._busy_reason(c)}.")
        if len(c["nodes"]) >= 12:
            raise HTTPException(409, "O deployment já atingiu o limite de 12 nós da demo.")
        host = req.host or f"{c['name']}-node-0{len(c['nodes'])+1}.mongodb-brazil.internal:27017"
        if any(node["host"] == host for node in c["nodes"]):
            raise HTTPException(409, "Host já pertence ao deployment.")
        c["nodes"].append({"host": host, "role": "SECONDARY", "version": c["version"], "status": "green", "uptime": "just now", "conn": 0, "disk": 3, "lag": "0.0s"})
        ciclo._register_agents(c)
        apoio._log_activity(nucleo.ADMIN, "ADD NODE", c["name"], f"Nó {host} adicionado ao replica set")
    return c


@nucleo.app.post("/api/clusters/{cid}/stepdown")
def step_down(cid: str, node_idx: int = 0):
    ciclo._advance_all()
    with nucleo.STATE_LOCK:
        c = apoio.find_cluster(cid)
        if not c:
            raise HTTPException(404, "Cluster não encontrado")
        if not 0 <= node_idx < len(c["nodes"]):
            raise HTTPException(404, "Nó não encontrado")
        if ciclo._busy_reason(c):
            raise HTTPException(409, f"Step down bloqueado: {ciclo._busy_reason(c)}.")
        old = next((n for n in c["nodes"] if n["role"] == "PRIMARY"), None)
        # Nó em initial sync (STARTUP2) não é elegível para eleição.
        new = next((n for i, n in enumerate(c["nodes"]) if i != node_idx and n["role"] == "SECONDARY" and not n.get("resync_until")), None)
        if not old or not new:
            raise HTTPException(409, "Step down exige um PRIMARY e ao menos um SECONDARY elegível.")
        old["role"] = "SECONDARY"
        new["role"] = "PRIMARY"
        old["lag"] = "0.0s"
        new["lag"] = "—"
        apoio._log_activity(nucleo.ADMIN, "STEP DOWN", c["name"], f"Novo PRIMARY: {new['host']}")
    return {"new_primary": new["host"], "cluster": c}


@nucleo.app.post("/api/clusters/{cid}/resync")
def resync_node(cid: str, node_idx: int = 0):
    """Initial sync: o nó sai do quórum de leitura por alguns segundos e volta sozinho."""
    ciclo._advance_all()
    with nucleo.STATE_LOCK:
        c = apoio.find_cluster(cid)
        if not c:
            raise HTTPException(404, "Cluster não encontrado")
        if not 0 <= node_idx < len(c["nodes"]):
            raise HTTPException(404, "Nó não encontrado")
        if ciclo._busy_reason(c):
            raise HTTPException(409, f"Resync bloqueado: {ciclo._busy_reason(c)}.")
        n = c["nodes"][node_idx]
        if n["role"] == "PRIMARY":
            raise HTTPException(409, "Faça step down antes de ressincronizar o PRIMARY.")
        if n["role"] != "SECONDARY":
            raise HTTPException(409, f"Resync só se aplica a membro SECONDARY de replica set (este nó é {n['role']}).")
        if n.get("resync_until"):
            raise HTTPException(409, "Este nó já está em initial sync.")
        n["status"] = "yellow"
        n["state"] = "STARTUP2"
        n["lag"] = "sync"
        n["resync_until"] = time.time() + nucleo.RESYNC_SECONDS
        apoio._log_activity(nucleo.ADMIN, "RESYNC", c["name"], f"Initial sync iniciado em {n['host']}")
    return {"ok": True, "seconds": nucleo.RESYNC_SECONDS, "cluster": c}


@nucleo.app.post("/api/clusters/{cid}/upgrade")
def upgrade_cluster(cid: str, req: apoio.UpgradeReq):
    ciclo._advance_all()
    with nucleo.STATE_LOCK:
        c = apoio.find_cluster(cid)
        if not c:
            raise HTTPException(404, "Cluster não encontrado")
        seconds = ciclo._start_upgrade(c, req.target_version, nucleo.ADMIN, "deployments")
    return {"ok": True, "seconds": seconds, "cluster": c}
