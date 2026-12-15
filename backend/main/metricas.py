"""Métricas, Real-Time Panel e Performance Advisor simulado."""

from __future__ import annotations

import random
import time

from fastapi import HTTPException

from . import apoio, ciclo, nucleo

# ════════════════════════════════════════════════════════════
# MONITORING / PERFORMANCE / REAL-TIME (gerados dinamicamente)
# ════════════════════════════════════════════════════════════
WINDOW = 60  # pontos do gráfico = janela de 1 minuto a 1 ponto/segundo

# Random walk com reversão à média por cluster: as séries continuam de onde
# pararam, então o gráfico "anda" em vez de sortear tudo de novo a cada refresh.
_WALKS: dict = {}


def _walk(store, key, base, noise, mn=0.0, mx=None, nd=1):
    v = store.get(key, base)
    v += (base - v) * 0.12 + (random.random() - 0.5) * noise
    v = max(mn, v)
    if mx is not None:
        v = min(mx, v)
    store[key] = v
    return round(v, nd)


def _short(node):
    return node["host"].split(":")[0].split(".")[0]


def _lag_base(node):
    """Nó em resync ou degradado atrasa mais — o gráfico conta a mesma história da tabela."""
    if node.get("resync_until"):
        return 3.0
    if node.get("status") == "yellow":
        return 1.2
    try:
        return max(0.1, float(str(node.get("lag", "0.2s")).rstrip("s")))
    except ValueError:
        return 0.3


def _point(c):
    """Uma amostra instantânea de todas as métricas do cluster.

    As bases saem do estado do próprio cluster: um nó amarelo ou com disco
    cheio aparece com CPU e I/O mais altos, e um nó em resync dispara o lag.
    Assim as ações da demo (step down, resync, add node) mudam o gráfico.
    """
    ciclo._expire_resyncs()
    store = _WALKS.setdefault(c["id"], {})
    cpu = []
    for i, node in enumerate(c["nodes"]):
        base = store.setdefault(f"cpub{i}", 30 + random.random() * 20)
        if node.get("status") == "yellow":
            base += 22          # nó degradado trabalha mais
        if node.get("resync_until"):
            base += 30          # initial sync satura CPU e disco
        if node.get("disk", 0) >= 85:
            base += 8
        cpu.append({"label": _short(node), "value": _walk(store, f"cpu{i}", min(98, base), 12, 0, 100)})
    lag = [
        {"label": _short(s), "value": _walk(store, f"lag{i}", _lag_base(s), 0.4, 0, 8, 2)}
        for i, s in enumerate(n for n in c["nodes"] if "SECONDARY" in n["role"])
    ]
    # carga proporcional ao tamanho e à saúde do deployment
    conns = sum(n.get("conn", 0) for n in c["nodes"]) or 40
    peso = len(c["nodes"])
    resync = any(n.get("resync_until") for n in c["nodes"])
    return {
        "t": int(time.time() * 1000),
        "cpu": cpu,
        "lag": lag,
        "memory": {"resident": _walk(store, "memr", 4 + 2.6 * peso, 1.5, 0, 32), "virtual": _walk(store, "memv", 8 + 5 * peso, 2, 0, 32)},
        "ops": {
            "query": _walk(store, "opq", conns * 3.5, 200),
            "insert": _walk(store, "opi", conns * 1.1, 80),
            "update": _walk(store, "opu", conns * 0.4, 40),
            "delete": _walk(store, "opd", conns * 0.06, 8),
        },
        "connections": {"current": _walk(store, "conc", conns, max(10, conns * 0.12)), "available": _walk(store, "cona", 1000 - conns, 20)},
        "iops": {"read": _walk(store, "ior", 620 + (900 if resync else 0), 120), "write": _walk(store, "iow", 310 + (600 if resync else 0), 80)},
        "network": {"in": _walk(store, "neti", 12, 3), "out": _walk(store, "neto", 8, 2)},
        "cache": {"used": _walk(store, "cacu", 3.2, 0.3, 0, 4), "dirty": _walk(store, "cacd", 0.4, 0.15, 0, 4, 2)},
    }


def _flatten(points):
    """Converte a lista de amostras nas séries que o gráfico consome."""
    first = points[-1]
    col = lambda f: [f(p) for p in points]
    return {
        "t": col(lambda p: p["t"]),
        "cpu": [{"label": s["label"], "data": col(lambda p, i=i: p["cpu"][i]["value"])} for i, s in enumerate(first["cpu"])],
        "lag": [{"label": s["label"], "data": col(lambda p, i=i: p["lag"][i]["value"])} for i, s in enumerate(first["lag"])],
        "memory": {k: col(lambda p, k=k: p["memory"][k]) for k in ("resident", "virtual")},
        "ops": {k: col(lambda p, k=k: p["ops"][k]) for k in ("query", "insert", "update", "delete")},
        "connections": {k: col(lambda p, k=k: p["connections"][k]) for k in ("current", "available")},
        "iops": {k: col(lambda p, k=k: p["iops"][k]) for k in ("read", "write")},
        "network": {k: col(lambda p, k=k: p["network"][k]) for k in ("in", "out")},
        "cache": {k: col(lambda p, k=k: p["cache"][k]) for k in ("used", "dirty")},
    }


@nucleo.app.get("/api/metrics/{cid}")
def get_metrics(cid: str):
    """Histórico inicial: WINDOW amostras terminando agora."""
    c = apoio.find_cluster(cid)
    if not c:
        raise HTTPException(404, "Cluster não encontrado")
    _WALKS.pop(cid, None)
    now = int(time.time() * 1000)
    points = []
    for k in range(WINDOW):
        p = _point(c)
        p["t"] = now - (WINDOW - 1 - k) * 1000
        points.append(p)
    return {"cluster": c["name"], "node_count": len(c["nodes"]), "window": WINDOW, **_flatten(points)}


@nucleo.app.get("/api/metrics/{cid}/tick")
def get_metrics_tick(cid: str):
    """Próxima amostra — o frontend empurra no fim da janela e descarta a mais antiga."""
    c = apoio.find_cluster(cid)
    if not c:
        raise HTTPException(404, "Cluster não encontrado")
    return _point(c)


# Operações vivas por cluster: precisam persistir entre polls para o Kill valer.
_RT_OPS: dict = {}
_RT_NS = ["app_db.orders", "app_db.sessions", "analytics.events", "app_db.products", "app_db.users"]
_RT_KINDS = ["query", "insert", "update", "getmore", "command", "aggregate"]


def _rt_new_op():
    return {
        "opid": random.randint(10000, 99999),
        "op": random.choice(_RT_KINDS),
        "ns": random.choice(_RT_NS),
        "secs": round(random.random() * 0.4, 2),
        "client": f"10.0.{random.randint(1, 4)}.{random.randint(10, 200)}:{random.randint(40000, 60000)}",
    }


@nucleo.app.get("/api/realtime/{cid}")
def get_realtime(cid: str):
    c = apoio.find_cluster(cid)
    if not c:
        raise HTTPException(404, "Cluster não encontrado")
    ops = _RT_OPS.setdefault(cid, [_rt_new_op() for _ in range(3)])
    # operações avançam, terminam e novas entram — como no painel real
    for o in ops:
        o["secs"] = round(o["secs"] + 0.3 + random.random() * 0.7, 2)
    ops = [o for o in ops if o["secs"] < 4]
    while len(ops) < random.randint(2, 5):
        ops.append(_rt_new_op())
    _RT_OPS[cid] = ops

    store = _WALKS.setdefault(cid, {})
    hottest = sorted(
        ({"ns": ns, "ops": int(_walk(store, f"hot:{ns}", 120 + 90 * i, 90, 10))} for i, ns in enumerate(reversed(_RT_NS))),
        key=lambda x: -x["ops"],
    )
    conns = sum(n.get("conn", 0) for n in c["nodes"]) or 1
    return {
        "cluster": c["name"],
        "ops_per_sec": int(_walk(store, "rtops", 1800, 300, 100)),
        "connections": int(_walk(store, "rtconn", conns, max(10, conns * 0.1), 0)),
        "net_in": _walk(store, "neti", 12, 3),
        "net_out": _walk(store, "neto", 8, 2),
        "docs_per_sec": _walk(store, "rtdocs", 25, 6, 0),
        "in_progress": ops,
        "hottest": hottest,
    }


@nucleo.app.post("/api/realtime/{cid}/kill/{opid}")
def kill_op(cid: str, opid: int):
    with nucleo.STATE_LOCK:
        ops = _RT_OPS.get(cid, [])
        alvo = next((o for o in ops if o["opid"] == opid), None)
        if not alvo:
            raise HTTPException(404, "Operação já terminou ou não existe.")
        _RT_OPS[cid] = [o for o in ops if o["opid"] != opid]
        apoio._log_activity("admin@mongodb-brazil.com", "KILL OP", cid, f"db.killOp({opid}) em {alvo['ns']}")
    return {"ok": True, "killed": alvo}


# Última leitura do Performance Advisor, para calcular a variação "vs scan anterior"
# em vez de exibir um percentual fixo desconectado dos números mostrados.
_PERF_LAST_AVG_MS = {"value": None}


@nucleo.app.get("/api/perf-advisor")
def get_perf_advisor():
    """Números sintéticos, recalculados a cada chamada (inclui o "Re-scan" do
    frontend) dentro de uma faixa plausível — para não parecer um botão morto,
    mas sem fingir que uma varredura real aconteceu."""
    slow_count = random.randint(110, 145)
    avg_query_ms = round(random.uniform(6.5, 10.5), 1)
    collections_scanned = random.randint(38, 48)
    previous = _PERF_LAST_AVG_MS["value"]
    delta_pct = round((avg_query_ms - previous) / previous * 100, 1) if previous else 0.0
    _PERF_LAST_AVG_MS["value"] = avg_query_ms
    return {
        "index_suggestions": nucleo.STATE["perf_index_suggestions"],
        "slow_queries": nucleo.STATE["perf_slow_queries"],
        "slow_count": slow_count,
        "avg_query_ms": avg_query_ms,
        "avg_query_delta_pct": delta_pct,
        "collections_scanned": collections_scanned,
        "simulated": True,
    }


@nucleo.app.post("/api/perf-advisor/index/{sid}")
def create_index(sid: str):
    """Chave estável (id), não posição: duas abas não criam o índice errado."""
    with nucleo.STATE_LOCK:
        s = next((x for x in nucleo.STATE["perf_index_suggestions"] if x["id"] == sid), None)
        if not s:
            raise HTTPException(404, "Sugestão não encontrada (o índice pode já ter sido criado).")
        nucleo.STATE["perf_index_suggestions"].remove(s)
        # A slow query que motivou a sugestão passa a usar o índice novo: a
        # tabela não pode continuar mostrando COLLSCAN depois do Create Index.
        for q in nucleo.STATE["perf_slow_queries"]:
            if q.get("suggestion_id") == sid:
                q["idx"] = f"{s['name']} ✓"
                q["examined"] = s["examined_after"]
                q["time"] = s["time_after"]
        apoio._log_activity(nucleo.ADMIN, "CREATE INDEX", s["ns"], f"Rolling index build {s['idx']}")
    return {"ok": True, "created": s, "remaining": nucleo.STATE["perf_index_suggestions"]}
