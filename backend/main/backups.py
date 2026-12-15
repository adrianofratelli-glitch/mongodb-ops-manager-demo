"""Snapshots, janelas de PIT e jobs de restore."""

from __future__ import annotations

import time
from datetime import timedelta

from fastapi import HTTPException

from . import apoio, ciclo, nucleo

# ════════════════════════════════════════════════════════════
# BACKUP / RESTORE
# ════════════════════════════════════════════════════════════
def _size_gb(size: str) -> float:
    try:
        return float(str(size).split()[0])
    except (ValueError, IndexError):
        return 0.0


def _pit_windows():
    """Janela de point-in-time por cluster: do snapshot retido mais antigo ao
    mais recente (na linha do tempo fictícia do seed). Um snapshot manual novo
    estende a janela até agora."""
    windows = {}
    for s in nucleo.STATE["snapshots"]:
        ts = apoio._parse_ts(s["created"])
        if not ts:
            continue
        w = windows.setdefault(s["cluster"], {"from": ts, "to": ts, "snapshots": 0, "latest_size": s["size"]})
        w["snapshots"] += 1
        if ts < w["from"]:
            w["from"] = ts
        if ts >= w["to"]:
            w["to"] = ts
            w["latest_size"] = s["size"]
    return windows


def _public_windows():
    return {
        k: {"from": v["from"].strftime("%Y-%m-%d %H:%M"), "to": v["to"].strftime("%Y-%m-%d %H:%M"),
            "snapshots": v["snapshots"], "latest_size": v["latest_size"]}
        for k, v in _pit_windows().items()
    }


@nucleo.app.get("/api/backup")
def get_backup():
    protected = sum(1 for c in nucleo.STATE["clusters"] if c["type"] != "standalone")
    return {
        "protected": protected,
        "total_snapshots": len(nucleo.STATE["snapshots"]) + nucleo.STATE["snapshot_base"],
        "snapshots": nucleo.STATE["snapshots"],
        "storage_gb": round(sum(_size_gb(s["size"]) for s in nucleo.STATE["snapshots"]), 1),
        "pit_windows": _public_windows(),
        "simulated": True,
    }


@nucleo.app.post("/api/backup/snapshot")
def take_snapshot(cluster: str):
    with nucleo.STATE_LOCK:
        c = next((x for x in nucleo.STATE["clusters"] if x["name"] == cluster), None)
        if not c:
            raise HTTPException(404, f'Cluster "{cluster[:64]}" não encontrado.')
        if c["type"] == "standalone":
            raise HTTPException(409, "Backup vale para replica set e sharded cluster: standalone não tem oplog (sem backup contínuo nem PIT). Converta em replica set de um membro.")
        last_num = max((int(s["id"].split("-")[1]) for s in nucleo.STATE["snapshots"]), default=142)
        now = apoio._utcnow()
        previous = next((s for s in nucleo.STATE["snapshots"] if s["cluster"] == cluster), None)
        snap = {
            "id": f"snap-{str(last_num + 1).zfill(5)}", "cluster": cluster, "type": "Manual",
            "created": now.strftime("%Y-%m-%d %H:%M"), "size": previous["size"] if previous else "1 GB",
            "expires": (now + timedelta(days=30)).strftime("%Y-%m-%d"), "status": "ready",
        }
        nucleo.STATE["snapshots"].insert(0, snap)
        apoio._log_activity(nucleo.ADMIN, "SNAPSHOT", cluster, f"Snapshot manual {snap['id']} concluído")
    return snap


@nucleo.app.delete("/api/backup/snapshot/{sid}")
def delete_snapshot(sid: str):
    ciclo._update_restore_jobs()
    with nucleo.STATE_LOCK:
        s = next((x for x in nucleo.STATE["snapshots"] if x["id"] == sid), None)
        if not s:
            raise HTTPException(404, "Snapshot não encontrado")
        job = next((j for j in nucleo.STATE["restore_jobs"] if j["status"] in ("queued", "running") and j.get("_snapshot_id") == sid), None)
        if job:
            raise HTTPException(409, f"Snapshot {sid} está sendo usado pelo restore {job['id']} em andamento; aguarde concluir.")
        nucleo.STATE["snapshots"].remove(s)
        apoio._log_activity(nucleo.ADMIN, "SNAPSHOT DELETE", s["cluster"], f"Snapshot {sid} removido")
    return {"ok": True}


# ── Restore jobs: mesmo padrão do resync de nó (queued → running → completed
# ao longo de alguns segundos, evoluindo sozinho sem intervenção do cliente) ──
RESTORE_RUNNING_SECONDS = 3
RESTORE_TOTAL_SECONDS = 9


def _public_job(j):
    return {k: v for k, v in j.items() if not k.startswith("_")}


@nucleo.app.get("/api/restore")
def get_restore_jobs():
    ciclo._update_restore_jobs()
    return [_public_job(j) for j in nucleo.STATE["restore_jobs"]]


@nucleo.app.post("/api/restore")
def start_restore(req: apoio.NewRestore):
    ciclo._update_restore_jobs()
    with nucleo.STATE_LOCK:
        c = apoio.find_cluster(req.cluster)
        if not c:
            raise HTTPException(404, f'Cluster "{req.cluster}" não encontrado.')
        if c["type"] == "standalone":
            raise HTTPException(409, "Standalone não tem oplog nem backup contínuo; não há snapshot para restaurar.")
        window = _pit_windows().get(c["name"])
        if not window:
            raise HTTPException(409, f"{c['name']} não tem nenhum snapshot: faça um backup antes de restaurar.")

        target_cluster = None
        if req.target not in ("same", "download"):
            target_cluster = apoio.find_cluster(req.target)
            if not target_cluster:
                raise HTTPException(404, f'Cluster de destino "{req.target}" não encontrado.')
            if target_cluster["id"] == c["id"]:
                target_cluster = None
            elif target_cluster["type"] != c["type"]:
                raise HTTPException(409, "O destino precisa ter a mesma topologia da origem (replica set → replica set, sharded → sharded).")
        busy = ciclo._active_restore(c["name"]) or (target_cluster and ciclo._active_restore(target_cluster["name"]))
        if busy:
            raise HTTPException(409, f"Já existe um restore em andamento ({busy['id']}); aguarde concluir.")
        dest = target_cluster or (c if req.target == "same" else None)
        if dest and dest.get("upgrade"):
            raise HTTPException(409, f"Restore bloqueado: {dest['name']} está em {ciclo._busy_reason(dest)}; aguarde concluir.")

        if req.snapshot_id:
            snap = next((s for s in nucleo.STATE["snapshots"] if s["id"] == req.snapshot_id), None)
            if not snap or snap["cluster"] != c["name"]:
                raise HTTPException(404, f"Snapshot {req.snapshot_id} não encontrado para {c['name']}.")
            kind, point = "Snapshot", snap["created"]
        else:
            if not req.point:
                raise HTTPException(422, "Informe o ponto de restore (ou um snapshot_id).")
            ts = apoio._parse_ts(req.point)
            if not ts:
                raise HTTPException(422, "Ponto de restore inválido: use AAAA-MM-DDTHH:MM (UTC).")
            if not window["from"] <= ts <= window["to"]:
                raise HTTPException(
                    422,
                    f"Ponto fora da janela de PIT de {c['name']}: "
                    f"{window['from']:%Y-%m-%d %H:%M} → {window['to']:%Y-%m-%d %H:%M} UTC.",
                )
            kind, point = "PIT", ts.strftime("%Y-%m-%dT%H:%M")

        last_num = max((int(j["id"].split("-")[1]) for j in nucleo.STATE["restore_jobs"]), default=142)
        now = time.time()
        job = {
            "id": f"rst-{str(last_num + 1).zfill(5)}",
            "cluster": c["name"],
            "type": kind,
            "point": point,
            "target": req.target,
            "status": "queued",
            "started": apoio._now_str(),
            "_running_at": now + RESTORE_RUNNING_SECONDS,
            "_done_at": now + RESTORE_TOTAL_SECONDS,
        }
        if target_cluster:
            job["target_cluster"] = target_cluster["name"]
        if kind == "Snapshot":
            job["_snapshot_id"] = req.snapshot_id
        nucleo.STATE["restore_jobs"].insert(0, job)
        label = "Point-in-time" if kind == "PIT" else f"Snapshot {req.snapshot_id}"
        apoio._log_activity(nucleo.ADMIN, "RESTORE", c["name"], f"{label} restore iniciado ({point} → {req.target})")
    return {"ok": True, "seconds": RESTORE_TOTAL_SECONDS, "job": _public_job(job)}
