"""
MongoDB Ops Manager — Demo Backend (FastAPI)
Estado em memória, sem banco real. Serve os dados para o frontend React/LeafyGreen.
Rode com:  uvicorn main:app --reload --host 127.0.0.1 --port 8077

Tudo aqui é SIMULADO: nenhuma rota fala com um Ops Manager real. As regras de
negócio (rolling upgrade, backup só de replica set/sharded, janela de PIT,
eleição só com secundário elegível) seguem o comportamento documentado do
Ops Manager para que a demo não mostre algo que o produto real recusaria.

Exceção deliberada e opcional: o laboratório do Performance Advisor (`lab.py`,
rotas `/api/lab/*`) executa explain/createIndex de verdade num MongoDB quando
`MONGODB_URI` está definido. Sem ele, fica desligado e o resto não muda.
"""

from __future__ import annotations

import sys
import types

# Ordem de import = ordem de registro das rotas (e do OpenAPI).
from . import nucleo, apoio, ciclo, rotas_clusters, automacao, metricas, laboratorio, backups, alertas_acesso  # noqa: F401

# Nome de topo -> submódulo dono. Leitura de `api.X` resolve no dono (sempre o valor atual);
# troca (monkeypatch) tem de ser feita no dono, senão não vale para quem chama.
_DONO = {
    **dict.fromkeys(('ADMIN', 'AGENT_LATEST', 'AGENT_SEED', 'OPS_MANAGER_VERSION', 'PRODUCT', 'RELEASE_SERIES', 'RESYNC_SECONDS', 'STATE', 'STATE_LOCK', 'SUPPORT_MATRIX', 'TS_FORMATS', 'UPGRADE_SECONDS_PER_NODE', 'VERSION_PATTERN', 'app'), 'nucleo'),
    **dict.fromkeys(('EditCluster', 'NewAlertConfig', 'NewCluster', 'NewIP', 'NewNode', 'NewRestore', 'NewRole', 'NewUser', 'ROLE_NAME_RE', 'USER_NAME_RE', 'UpgradeReq', '_check_known_version', '_log_activity', '_now_str', '_parse_ts', '_series', '_support_warning', '_utcnow', '_vtuple', 'find_cluster', 'health_live'), 'apoio'),
    **dict.fromkeys(('_UPGRADE_ORDER', '_active_restore', '_advance_all', '_advance_upgrades', '_agent_type', '_busy_reason', '_check_upgrade', '_close_alerts_for', '_drop_agents', '_expire_resyncs', '_register_agents', '_restore_into', '_start_upgrade', '_top_alert', '_update_restore_jobs', 'get_dashboard', 'get_meta'), 'ciclo'),
    **dict.fromkeys(('add_node', 'create_cluster', 'delete_cluster', 'edit_cluster', 'list_clusters', 'resync_node', 'step_down', 'upgrade_cluster'), 'rotas_clusters'),
    **dict.fromkeys(('apply_pending', 'discard_pending', 'get_agent_logs', 'get_agents', 'get_automation', 'upgrade_agents'), 'automacao'),
    **dict.fromkeys(('WINDOW', '_PERF_LAST_AVG_MS', '_RT_KINDS', '_RT_NS', '_RT_OPS', '_WALKS', '_flatten', '_lag_base', '_point', '_rt_new_op', '_short', '_walk', 'create_index', 'get_metrics', 'get_metrics_tick', 'get_perf_advisor', 'get_realtime', 'kill_op'), 'metricas'),
    **dict.fromkeys(('_lab_action', '_lab_call', 'lab_create_index', 'lab_explain', 'lab_reset', 'lab_seed', 'lab_status'), 'laboratorio'),
    **dict.fromkeys(('RESTORE_RUNNING_SECONDS', 'RESTORE_TOTAL_SECONDS', '_pit_windows', '_public_job', '_public_windows', '_size_gb', 'delete_snapshot', 'get_backup', 'get_restore_jobs', 'start_restore', 'take_snapshot'), 'backups'),
    **dict.fromkeys(('ACK_MINUTES', '_expire_acks', '_same_network', 'acknowledge_alert', 'add_alert_config', 'add_ip', 'add_role', 'add_user', 'delete_alert_config', 'delete_ip', 'delete_role', 'delete_user', 'get_activity', 'get_alerts', 'get_audit', 'get_ips', 'get_roles', 'get_users', 'reset_demo', 'resolve_alert', 'root'), 'alertas_acesso'),
}

# Nome importado -> submódulos que o usam. Leitura no pacote devolve o do primeiro; troca no pacote
# não alcançaria nenhum deles, então é recusada: troque em cada submódulo (ou no módulo de origem).
_IMPORTADOS = {
    'BaseModel': ('apoio',),
    'CORSMiddleware': ('nucleo',),
    'Depends': ('laboratorio',),
    'FastAPI': ('nucleo',),
    'Field': ('apoio',),
    'HTTPException': ('alertas_acesso', 'apoio', 'automacao', 'backups', 'ciclo', 'laboratorio', 'metricas', 'rotas_clusters'),
    'Header': ('laboratorio',),
    'Literal': ('apoio',),
    'Optional': ('apoio', 'laboratorio'),
    'Query': ('alertas_acesso',),
    'RLock': ('nucleo',),
    'data': ('alertas_acesso', 'nucleo'),
    'datetime': ('apoio', 'automacao'),
    'field_validator': ('apoio',),
    'ip_network': ('alertas_acesso', 'apoio'),
    'lab': ('laboratorio',),
    'random': ('metricas',),
    're': ('apoio', 'rotas_clusters'),
    'time': ('alertas_acesso', 'backups', 'ciclo', 'metricas', 'rotas_clusters'),
    'timedelta': ('automacao', 'backups'),
    'timezone': ('apoio',),
}

class _Pacote(types.ModuleType):
    def __getattr__(self, nome):
        modulo = _DONO.get(nome) or (_IMPORTADOS.get(nome) or (None,))[0]
        if modulo is None:
            raise AttributeError(f"module {__name__!r} has no attribute {nome!r}")
        # the package's own submodule, not sys.modules: a re-import elsewhere must not cross the wires
        return getattr(self.__dict__[modulo], nome)

    def __setattr__(self, nome, valor):
        if nome in _DONO:
            raise AttributeError(
                f"{nome!r} mora em {__name__}.{_DONO[nome]}: troque lá, senão quem chama não vê a troca"
            )
        if nome in _IMPORTADOS:
            raise AttributeError(
                f"{nome!r} é importado por {', '.join(f'{__name__}.{m}' for m in _IMPORTADOS[nome])}: troque em cada um"
            )
        super().__setattr__(nome, valor)


sys.modules[__name__].__class__ = _Pacote
