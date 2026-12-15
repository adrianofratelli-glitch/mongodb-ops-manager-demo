"""Automação (pendências), agentes e logs de agente."""

from __future__ import annotations

from datetime import datetime, timedelta

from fastapi import HTTPException

from . import apoio, ciclo, nucleo

# ════════════════════════════════════════════════════════════
# AUTOMATION / AGENTS
# ════════════════════════════════════════════════════════════
@nucleo.app.get("/api/automation")
def get_automation():
    ciclo._advance_all()
    return {
        "agents_active": len(nucleo.STATE["agents"]),
        "pending": nucleo.STATE["pending_changes"],
        "history": nucleo.STATE["automation_history"],
    }


@nucleo.app.post("/api/automation/pending/{pid}/apply")
def apply_pending(pid: str):
    ciclo._advance_all()
    with nucleo.STATE_LOCK:
        pc = next((p for p in nucleo.STATE["pending_changes"] if p["id"] == pid), None)
        if not pc:
            raise HTTPException(404, "Mudança não encontrada")
        c = apoio.find_cluster(pc["cluster"])
        if not c:
            raise HTTPException(409, f'Cluster "{pc["cluster"]}" não existe mais; descarte a mudança.')
        seconds = 0
        if pc.get("target_version"):
            # Mesmo caminho do botão Upgrade: valida e vira rolling upgrade.
            seconds = ciclo._start_upgrade(c, pc["target_version"], pc.get("by", nucleo.ADMIN), "automation")
        else:
            c.setdefault("config", {}).update(pc.get("config", {}))
            nucleo.STATE["automation_history"].insert(0, {
                "time": apoio._now_str(), "cluster": pc["cluster"], "change": pc["desc"],
                "status": "success", "duration": "aplicado (simulado)", "by": "admin",
            })
            apoio._log_activity(nucleo.ADMIN, "EDIT", pc["cluster"], f"Automation aplicou: {pc['desc']}")
        nucleo.STATE["pending_changes"].remove(pc)
    return {"ok": True, "pending": nucleo.STATE["pending_changes"], "rolling": bool(seconds), "seconds": seconds}


@nucleo.app.delete("/api/automation/pending/{pid}")
def discard_pending(pid: str):
    with nucleo.STATE_LOCK:
        pc = next((p for p in nucleo.STATE["pending_changes"] if p["id"] == pid), None)
        if not pc:
            raise HTTPException(404, "Mudança não encontrada")
        nucleo.STATE["pending_changes"].remove(pc)
    return {"ok": True, "pending": nucleo.STATE["pending_changes"]}


@nucleo.app.get("/api/agents")
def get_agents():
    versions = {a["version"] for a in nucleo.STATE["agents"]}
    current = sorted(versions)[0] if versions else nucleo.STATE.get("agent_version", nucleo.AGENT_SEED)
    running = sum(1 for a in nucleo.STATE["agents"] if a["status"] == "Running")
    return {"agents": nucleo.STATE["agents"], "version": current, "latest": nucleo.AGENT_LATEST, "running": running}


@nucleo.app.get("/api/agents/{host}/logs")
def get_agent_logs(host: str):
    a = next((x for x in nucleo.STATE["agents"] if x["host"] == host), None)
    if not a:
        raise HTTPException(404, "Agent não encontrado")
    now = datetime.now()
    linhas = [
        (0, "INFO", f"Agent {a['version']} iniciado em {a['host']}"),
        (3, "INFO", f"Registrado no grupo do projeto {nucleo.STATE['project']} (cluster {a['cluster']})"),
        (9, "INFO", "Plano de automação recebido: nenhuma mudança pendente"),
        (14, "INFO", f"Ping de monitoramento enviado ({a['ping']})"),
        (26, "INFO", "Coleta de métricas: 42 métricas publicadas"),
        (41, "WARN", "Latência do ping acima de 250ms — reavaliando na próxima janela"),
        (58, "INFO", "Backup daemon: oplog slice aplicado"),
    ]
    return {
        "host": a["host"], "cluster": a["cluster"], "version": a["version"], "simulated": True,
        "lines": [
            {"ts": (now - timedelta(seconds=off)).strftime("%H:%M:%S"), "level": lvl, "msg": msg}
            for off, lvl, msg in linhas
        ],
    }


@nucleo.app.post("/api/agents/upgrade")
def upgrade_agents():
    with nucleo.STATE_LOCK:
        if nucleo.STATE["agents"] and all(a["version"] == nucleo.AGENT_LATEST for a in nucleo.STATE["agents"]):
            raise HTTPException(409, f"Todos os agents já estão em {nucleo.AGENT_LATEST}.")
        for a in nucleo.STATE["agents"]:
            a["version"] = nucleo.AGENT_LATEST
        nucleo.STATE["agent_version"] = nucleo.AGENT_LATEST
        apoio._log_activity(nucleo.ADMIN, "AGENT UPGRADE", "Automation", f"{len(nucleo.STATE['agents'])} agent(s) em {nucleo.AGENT_LATEST}")
    return {"ok": True, "version": nucleo.AGENT_LATEST}
