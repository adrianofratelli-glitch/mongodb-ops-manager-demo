import { useEffect, useState } from 'react'
import Card from '@leafygreen-ui/card'
import Button from '@leafygreen-ui/button'
import Toggle from '@leafygreen-ui/toggle'
import { Subtitle, Body, Description } from '@leafygreen-ui/typography'
import { spacing } from '@leafygreen-ui/tokens'
import { palette } from '@leafygreen-ui/palette'
import { PageHeader, Grid, DataTable, Loading, useBusy } from '../components/ui'
import { API, errMsg } from '../api/client'

function AuthRow({ title, desc, checked, onChange }) {
  return (
    <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', padding: '12px 0', borderBottom: `1px solid ${palette.gray.light2}` }}>
      <div>
        <Body weight="medium">{title}</Body>
        <Description>{desc}</Description>
      </div>
      <Toggle size="small" checked={checked} onChange={onChange} aria-label={title} />
    </div>
  )
}

export default function Auth({ toast }) {
  const [loadError, setLoadError] = useState(false)
  const [ips, setIps] = useState(null)
  const [mech, setMech] = useState({ scram256: true, scram1: false, x509: true, ldap: false, kerberos: false, tls: true, rest: true, kmip: false })
  const [busy, run] = useBusy()
  const reload = () => API.ips().then(setIps).catch(() => setLoadError(true))
  useEffect(() => { reload() }, [])
  if (loadError) return <div role="alert">Backend indisponível. <Button onClick={() => { setLoadError(false); reload() }}>Tentar novamente</Button></div>
  if (!ips) return <Loading />

  const flip = (k, name) => { setMech((m) => ({ ...m, [k]: !m[k] })); toast(name, mech[k] ? 'Desabilitado' : 'Habilitado', mech[k] ? 'warning' : 'success') }
  const delIp = (i) => run(async () => { try { await API.deleteIp(i); toast('IP removido', '', 'warning'); reload() } catch (e) { toast('Erro', errMsg(e), 'warning') } })

  const ipCols = [
    { header: 'IP / CIDR', render: (r) => <code>{r.ip}</code> },
    { header: 'Comment', key: 'comment' },
    { header: 'Added', key: 'added' },
    { header: 'Actions', render: (r) => <Button size="xsmall" variant="dangerOutline" disabled={busy} onClick={() => delIp(r.ip)}>Remove</Button> },
  ]

  return (
    <div>
      <PageHeader title="Authentication & Encryption" subtitle="Cluster-wide security mechanisms" />
      <Grid cols={2} gap={spacing[400]} style={{ marginBottom: spacing[600] }}>
        <Card>
          <Subtitle style={{ marginBottom: spacing[200] }}>🔐 Authentication Mechanisms</Subtitle>
          <AuthRow title="SCRAM-SHA-256" desc="Default password authentication" checked={mech.scram256} onChange={() => flip('scram256', 'SCRAM-SHA-256')} />
          <AuthRow title="SCRAM-SHA-1" desc="Legacy password authentication" checked={mech.scram1} onChange={() => flip('scram1', 'SCRAM-SHA-1')} />
          <AuthRow title="x.509 Certificates" desc="Client certificate authentication" checked={mech.x509} onChange={() => flip('x509', 'x.509')} />
          <AuthRow title="LDAP" desc="External directory authentication" checked={mech.ldap} onChange={() => flip('ldap', 'LDAP')} />
          <AuthRow title="Kerberos (GSSAPI)" desc="Enterprise SSO authentication" checked={mech.kerberos} onChange={() => flip('kerberos', 'Kerberos')} />
        </Card>
        <Card>
          <Subtitle style={{ marginBottom: spacing[200] }}>🔒 Encryption</Subtitle>
          <AuthRow title="TLS/SSL (in-transit)" desc="Encrypt client & intra-cluster traffic" checked={mech.tls} onChange={() => flip('tls', 'TLS')} />
          <AuthRow title="Encryption at Rest" desc="WiredTiger AES-256" checked={mech.rest} onChange={() => flip('rest', 'Encryption at Rest')} />
          <AuthRow title="KMIP Key Management" desc="External key management server" checked={mech.kmip} onChange={() => flip('kmip', 'KMIP')} />
          <div style={{ padding: '12px 0' }}>
            <Body weight="medium">CSFLE e Queryable Encryption</Body>
            <Description>Configurados no driver da aplicação (chaves e esquema de criptografia), não no Ops Manager. Por isso não há chave aqui.</Description>
          </div>
          <div style={{ marginTop: spacing[300] }}>
            <Button onClick={() => toast('Certificados rotacionados', 'Novos certs TLS ativos em todos os nós.', 'success')}>🔄 Rotate TLS Certificates</Button>
          </div>
        </Card>
      </Grid>
      <Card style={{ padding: 0, overflow: 'hidden' }}>
        <div style={{ padding: spacing[400], borderBottom: `1px solid #fdfff5` }}>
          <Subtitle>🌐 API Access List · Ops Manager Administration API</Subtitle>
          <Description>De onde as API keys podem chamar a Administration API (a organização pode exigir a lista). Não é uma lista de rede do banco: on-prem, o acesso ao <code>mongod</code> é firewall e <code>bindIp</code> do cliente.</Description>
        </div>
        <DataTable columns={ipCols} rows={ips} />
      </Card>
    </div>
  )
}
