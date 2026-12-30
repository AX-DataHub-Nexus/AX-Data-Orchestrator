import { api, type Connection, type DatasetSummary, type Preset } from './api'

// Connection and dataset names are unique in a workspace, and most are filled in for the person: a taken one gets a
// number instead of an error about a name they never typed.
export const freeName = (name: string, taken: string[]) => {
  let out = name.slice(0, 100)
  for (let n = 2; taken.includes(out); n++) out = `${name.slice(0, 94)} (${n})`
  return out
}

// A public source that needs neither a key nor an address: one press connects it.
export const oneClick = (p: Preset) => p.auth.length === 1 && p.auth[0] === 'none' && !p.custom && !p.endpoint_only

type NewConnection = { preset: string; name: string; auth_type?: string; config?: { endpoint?: string }; secret?: unknown }
const address = (c: { endpoint?: unknown } | undefined) => String(c?.endpoint ?? '').replace(/\/$/, '')

// The workspace's connection to this source: one without a key is made once and used again, whatever state it is in.
export async function connectionFor(tenant: string, body: NewConnection, keyless: boolean): Promise<Connection> {
  const all = await api<Connection[]>('/connections', { tenant })
  return (keyless && all.find((c) => c.auth_type === 'none' && c.preset === body.preset && address(c.config) === address(body.config)))
    || api<Connection>('/connections', { tenant, method: 'POST', body: JSON.stringify({ ...body, name: freeName(body.name, all.map((c) => c.name)) }) })
}

type NewDataset = { connection_id: string; name: string; path: string; records_path: string; page_param?: string; next_path?: string; max_pages?: number; proposal_id?: string }

// Brings the data in and gives the dataset's id: the same request on the same connection refreshes the dataset it made.
// exact: the person saw or wrote the name, so a taken one is said (409) instead of numbered.
export async function importData(tenant: string, body: NewDataset, exact = false): Promise<string> {
  const all = await api<DatasetSummary[]>('/datasets', { tenant })
  const same = all.find((d) => d.connection_id === body.connection_id && d.source.path === body.path && (d.source.records_path ?? '') === body.records_path)
  if (!same) return (await api<{ id: string }>('/datasets', { tenant, method: 'POST', body: JSON.stringify({ ...body, name: exact ? body.name : freeName(body.name, all.map((d) => d.name)) }) })).id
  if (!same.job_state || ['COMPLETED', 'FAILED', 'CANCELLED'].includes(same.job_state)) await api(`/datasets/${same.id}/refresh`, { tenant, method: 'POST' })
  return same.id
}
