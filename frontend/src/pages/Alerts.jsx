import { useEffect, useState } from 'react'
import Card from '@leafygreen-ui/card'
import Badge from '@leafygreen-ui/badge'
import Button from '@leafygreen-ui/button'
import Toggle from '@leafygreen-ui/toggle'
import { Tabs, Tab } from '@leafygreen-ui/tabs'
import { Body, Subtitle } from '@leafygreen-ui/typography'
import { spacing } from '@leafygreen-ui/tokens'
import { palette } from '@leafygreen-ui/palette'
import { PageHeader, DataTable, EmptyState, Loading, useBusy } from '../components/ui'
import { API, errMsg } from '../api/client'

const SEV = { crit: palette.red.base, warn: palette.yellow.dark2, info: palette.blue.base }

export default function Alerts({ toast, refreshCounts }) {
  const [loadError, setLoadError] = useState(false)
  const [data, setData] = useState(null)
  const [tab, setTab] = useState(0)
  const [busy, run] = useBusy()
  const reload = () => API.alerts().then(setData).then(() => refreshCounts?.()).catch(() => setLoadError(true))
  useEffect(() => { reload() }, [])
  if (loadError) return <div role="alert">Backend indisponível. <Button onClick={() => { setLoadError(false); reload() }}>Tentar novamente</Button></div>
  if (!data) return <Loading />

  const resolve = (id) => run(async () => {
    try { await API.resolveAlert(id); toast('Alerta resolvido', 'Movido para fechados.', 'success'); reload() }
    catch (e) { toast('Erro', errMsg(e), 'warning') }
  })
  const ack = (id) => run(async () => {
    try {
      const r = await API.acknowledgeAlert(id)
      toast('Alerta reconhecido', `Notificações silenciadas por ${r.minutes} min.`, 'note')
      reload()
    } catch (e) { toast('Erro', errMsg(e), 'warning') }
  })
  const delCfg = (i) => run(async () => {
    try { await API.deleteAlertConfig(i); toast('Config deletada', '', 'warning'); reload() }
    catch (e) { toast('Erro', errMsg(e), 'warning') }
  })

  const cfgCols = [
    { header: 'Condition', render: (r) => <b>{r.cond}</b> },
    { header: 'Target', key: 'target' },
    { header: 'Threshold', key: 'thresh' },
    { header: 'Notify', key: 'notify' },
    { header: 'Status', render: (r) => <Toggle size="small" checked={r.on} onChange={() => toast('Alerta', r.cond, 'note')} aria-label="toggle" /> },
    { header: 'Actions', render: (r) => <Button size="xsmall" variant="dangerOutline" disabled={busy} onClick={() => delCfg(r.id)}>Delete</Button> },
  ]

  return (
    <div>
      <PageHeader title="Alerts" subtitle={`${data.open.length} open alert${data.open.length !== 1 ? 's' : ''} · Project: Production`} />
      <Tabs value={tab} onValueChange={setTab} aria-label="Alerts">
        <Tab name={`Open Alerts (${data.open.length})`}>
          <div style={{ paddingTop: spacing[400] }}>
            {data.open.length === 0 ? (
              <Card><EmptyState title="Tudo sob controle ✨">Nenhum alerta aberto. Todos os clusters estão saudáveis.</EmptyState></Card>
            ) : data.open.map((a) => (
              <Card key={a.id} style={{ marginBottom: spacing[300], borderLeft: `4px solid ${SEV[a.sev]}`, display: 'flex', alignItems: 'center', gap: 14 }}>
                <div style={{ fontSize: 22 }}>{a.sev === 'crit' ? '🔴' : a.sev === 'warn' ? '🟡' : '🔵'}</div>
                <div style={{ flex: 1 }}>
                  <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
                    <Subtitle style={{ fontSize: 14 }}>{a.title}</Subtitle>
                    {a.acked && <Badge variant="blue">Acknowledged</Badge>}
                  </div>
                  <Body style={{ fontSize: 13, color: palette.gray.base }}>
                    {a.target} · {a.detail}
                    {a.acked && a.acked_by ? ` · silenciado por ${a.acked_by}` : ''}
                  </Body>
                </div>
                <Body style={{ fontSize: 12, color: palette.gray.base }}>{a.time}</Body>
                <Button size="small" disabled={!!a.acked || busy} onClick={() => ack(a.id)}>Acknowledge</Button>
                <Button size="small" variant="primary" disabled={busy} onClick={() => resolve(a.id)}>Resolve</Button>
              </Card>
            ))}
          </div>
        </Tab>
        <Tab name={`Closed (${data.closed_count})`}>
          <div style={{ paddingTop: spacing[400] }}>
            <Card><Body style={{ color: palette.gray.base }}>{data.closed_count} alertas resolvidos historicamente.</Body></Card>
          </div>
        </Tab>
        <Tab name={`Alert Settings (${data.configs.length})`}>
          <div style={{ paddingTop: spacing[400] }}>
            <Card style={{ padding: 0, overflow: 'hidden' }}>
              <DataTable columns={cfgCols} rows={data.configs} />
            </Card>
          </div>
        </Tab>
      </Tabs>
    </div>
  )
}
