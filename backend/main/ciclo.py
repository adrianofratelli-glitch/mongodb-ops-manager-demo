"""Meta, dashboard, agentes, upgrades e restores em andamento, motivos de ocupado."""

from __future__ import annotations

import time

from fastapi import HTTPException

from . import apoio, nucleo

# ════════════════════════════════════════════════════════════
# META / DASHBOARD
# ════════════════════════════════════════════════════════════
@nucleo.app.get("/api/meta")
def get_meta():
    return {
        "org": nucleo.STATE["org"], "project": nucleo.STATE["project"], "ops_manager_version": nucleo.OPS_MANAGER_VERSION,
        "agent_latest": nucleo.AGENT_LATEST, "support_matrix": nucleo.SUPPORT_MATRIX, "checked_on": nucleo.PRODUCT["checked_on"],
        "simulated": True,
    }


@nucleo.app.get("/api/dashboard")
def get_dashboard():
    _advance_all()
    clusters = nucleo.STATE["clusters"]
    return {
        "total_clusters": len(clusters),
        "healthy": sum(1 for c in clusters if c["status"] == "healthy"),
        "warning": sum(1 for c in clusters if c["status"] in ("warning", "critical")),
        "hosts": sum(len(c["nodes"]) for c in clusters),
        "open_alerts": len(nucleo.STATE["alerts_open"]),
        "top_alert": _top_alert(),
        "snapshots": len(nucleo.STATE["snapshots"]) + nucleo.STATE["snapshot_base"],
        "clusters": clusters,
        "activity": nucleo.STATE["activity"][:3],
    }


# ── Coerência entre cluster, agents e alertas ────────────────
def _agent_type(role):
    return "Automation + Monitoring" if role in ("mongos", "Config Server", "Standalone") else "Automation + Monitoring + Backup"


def _register_agents(cluster):
    """Todo nó provisionado ganha um agent — como no Ops Manager real."""
    for n in cluster["nodes"]:
        host = n["host"].split(":")[0]
        if any(a["host"] == host for a in nucleo.STATE["agents"]):
            continue
        nucleo.STATE["agents"].append({
            "host": host, "status": "Running", "version": nucleo.STATE.get("agent_version", nucleo.AGENT_SEED),
            "type": _agent_type(n["role"]), "ping": "just now", "cluster": cluster["name"],
        })


def _drop_agents(cluster):
    hosts = {n["host"].split(":")[0] for n in cluster["nodes"]}
    nucleo.STATE["agents"] = [a for a in nucleo.STATE["agents"] if a["host"] not in hosts]


def _close_alerts_for(cluster_name):
    """Alerta de cluster que não existe mais vira ruído na demo: fecha junto."""
    keep, closed = [], 0
    for a in nucleo.STATE["alerts_open"]:
        if a["target"].split(" / ")[0] == cluster_name:
            closed += 1
        else:
            keep.append(a)
    nucleo.STATE["alerts_open"] = keep
    nucleo.STATE["alerts_closed_count"] += closed
    return closed


def _expire_resyncs():
    """Resync é temporário: passado o prazo, o nó volta a green sozinho."""
    now = time.time()
    with nucleo.STATE_LOCK:
        for c in nucleo.STATE["clusters"]:
            for n in c["nodes"]:
                until = n.get("resync_until")
                if until and now >= until:
                    n.pop("resync_until", None)
                    n["status"] = "green"
                    n["state"] = None
                    n["lag"] = "0.0s" if n["role"] == "SECONDARY" else "—"


# Ordem do rolling upgrade no Ops Manager: config servers, depois secundários,
# depois primários (após step down), e os mongos por último. Um processo por vez.
_UPGRADE_ORDER = {"Config Server": 0, "SECONDARY": 1, "Shard PRIMARY": 2, "PRIMARY": 2, "Standalone": 2, "mongos": 3}


def _check_upgrade(c, target):
    if c.get("upgrade"):
        raise HTTPException(409, f'Rolling upgrade para {c["upgrade"]["target"]} já está em andamento em {c["name"]}; aguarde concluir.')
    if _restore_into(c["name"]):
        raise HTTPException(409, f"Upgrade bloqueado: {_busy_reason(c)}.")
    if any(n.get("resync_until") for n in c["nodes"]):
        raise HTTPException(409, f"{c['name']} tem um nó em initial sync; aguarde terminar antes do upgrade.")
    apoio._check_known_version(target)
    current, wanted = apoio._vtuple(c["version"]), apoio._vtuple(target)
    if wanted == current:
        raise HTTPException(409, f"{c['name']} já está na versão {target}.")
    if wanted < current:
        raise HTTPException(409, "Downgrade não é suportado nesta demo (no Ops Manager exige featureCompatibilityVersion compatível).")
    s_cur, s_new = apoio._series(c["version"]), apoio._series(target)
    if s_cur in nucleo.RELEASE_SERIES and nucleo.RELEASE_SERIES.index(s_new) - nucleo.RELEASE_SERIES.index(s_cur) > 1:
        nxt = nucleo.RELEASE_SERIES[nucleo.RELEASE_SERIES.index(s_cur) + 1]
        raise HTTPException(409, f"Upgrade de {s_cur} para {s_new} pula uma release series: passe por {nxt} antes.")


def _start_upgrade(c, target, by, source):
    """Inicia um rolling upgrade simulado: um processo por vez, sem downtime no RS."""
    _check_upgrade(c, target)
    order = sorted(range(len(c["nodes"])), key=lambda i: _UPGRADE_ORDER.get(c["nodes"][i]["role"], 2))
    c["upgrade"] = {
        "from": c["version"], "target": target, "order": order, "done": 0, "total": len(order),
        "seconds_per_node": nucleo.UPGRADE_SECONDS_PER_NODE, "by": by, "source": source,
        "_started_at": time.time(),
    }
    c["nodes"][order[0]]["state"] = "UPGRADING"
    apoio._log_activity(by, "UPGRADE", c["name"], f"Rolling upgrade {c['version']} → {target} iniciado ({len(order)} processo(s), um por vez)")
    return c["upgrade"]["total"] * nucleo.UPGRADE_SECONDS_PER_NODE


def _advance_upgrades():
    now = time.time()
    with nucleo.STATE_LOCK:
        for c in nucleo.STATE["clusters"]:
            u = c.get("upgrade")
            if not u:
                continue
            done = min(u["total"], int((now - u["_started_at"]) // u["seconds_per_node"]))
            for k in range(u["done"], done):
                node = c["nodes"][u["order"][k]]
                node["version"] = u["target"]
                node["state"] = None
            u["done"] = done
            if done < u["total"]:
                c["nodes"][u["order"][done]]["state"] = "UPGRADING"
                continue
            c["version"] = u["target"]
            c.pop("upgrade")
            secs = u["total"] * u["seconds_per_node"]
            nucleo.STATE["automation_history"].insert(0, {
                "time": apoio._now_str(), "cluster": c["name"], "change": f"Version upgrade {u['from']} → {u['target']} (rolling)",
                "status": "success", "duration": f"{secs}s (simulado)", "by": u["by"],
            })
            apoio._log_activity("System", "UPGRADE", c["name"], f"Rolling upgrade concluído: {u['from']} → {u['target']}")


def _update_restore_jobs():
    """Evolui os jobs por relógio, mas revalida origem e destino antes de cada
    transição: um job nunca termina `completed` para um cluster que não existe.
    (Com as recusas de delete abaixo isso não deveria ocorrer; fica como defesa.)"""
    now = time.time()
    with nucleo.STATE_LOCK:
        for j in nucleo.STATE["restore_jobs"]:
            if j["status"] not in ("queued", "running"):
                continue
            gone = [n for n in (j["cluster"], j.get("target_cluster")) if n and not apoio.find_cluster(n)]
            if gone:
                j["status"] = "failed"
                j["error"] = f'Cluster "{gone[0]}" não existe mais; restore interrompido.'
                apoio._log_activity("System", "RESTORE FAILED", j["cluster"], f'{j["id"]}: {j["error"]}')
                continue
            running_at = j.get("_running_at")
            done_at = j.get("_done_at")
            if j["status"] == "queued" and running_at and now >= running_at:
                j["status"] = "running"
            if done_at and now >= done_at:
                j["status"] = "completed"


def _advance_all():
    _expire_resyncs()
    _advance_upgrades()
    _update_restore_jobs()


def _restore_into(name):
    """Job de restore ativo cujo DESTINO é o cluster `name` (target same ou
    target_cluster). Restore automatizado reescreve os dados do destino via
    Automation; enquanto isso, nenhuma outra mudança de Automation entra nele."""
    return next((j for j in nucleo.STATE["restore_jobs"] if j["status"] in ("queued", "running")
                 and (j.get("target_cluster") == name or (j["cluster"] == name and j["target"] == "same"))), None)


def _busy_reason(c):
    if c.get("upgrade"):
        return f"rolling upgrade para {c['upgrade']['target']} em andamento"
    job = _restore_into(c["name"])
    if job:
        return f"restore {job['id']} em andamento com {c['name']} como destino"
    return None


def _top_alert():
    """O alerta que o banner deve mostrar: o mais severo ainda não reconhecido."""
    ordem = {"crit": 0, "warn": 1, "info": 2}
    abertos = [a for a in nucleo.STATE["alerts_open"] if not a.get("acked")]
    if not abertos:
        return None
    a = sorted(abertos, key=lambda x: ordem.get(x["sev"], 9))[0]
    return {"id": a["id"], "sev": a["sev"], "title": a["title"], "target": a["target"], "detail": a["detail"]}


def _active_restore(name):
    return next((j for j in nucleo.STATE["restore_jobs"] if j["status"] in ("queued", "running")
                 and (j["cluster"] == name or j.get("target_cluster") == name)), None)
