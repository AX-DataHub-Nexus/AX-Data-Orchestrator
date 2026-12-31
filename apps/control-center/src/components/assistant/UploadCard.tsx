import { useEffect, useId, useRef, useState } from 'react'
import { api, errorCode } from '../../lib/api'
import { Icon } from '../../lib/icons'
import { btn, ErrorBox, input } from '../../lib/ui'
import { TAP } from './Ext'
import { RunStatus } from './RunStatus'

const PART = 1536 * 1024  // datasets.UPLOAD_PART: each request stays under the API's 2 MB body cap
const ACCEPT = '.csv,.tsv,.xlsx,.json,.jsonl,.ndjson,.zip'

// A file from the person's computer (an AI Hub or 서울 열린데이터광장 download, any CSV/XLSX/JSON/JSONL or a ZIP of
// them) becomes a dataset: sent in parts, read by the worker, then the same analysis → report → processing.
// onDone: the data page shows the new dataset itself; without it (the chat) the import is followed in place.
export function UploadCard({ tenant, edit, name, onAsk, onDone }: { tenant: string; edit: boolean; name?: string; onAsk?: (t: string) => void; onDone?: (id: string) => void }) {
  const uid = useId()
  const [file, setFile] = useState<File | null>(null)
  const [entry, setEntry] = useState('')
  const [sent, setSent] = useState(0)
  const half = useRef<{ file: File; upload: string; next: number } | null>(null)  // a retry goes on where it stopped
  const [busy, setBusy] = useState(false)
  const [id, setId] = useState<string | null>(null)
  const [error, setError] = useState<unknown>(null)
  const [max, setMax] = useState<number | null>(null)  // the server's limit; unknown: only the server checks
  useEffect(() => { api<{ upload_bytes: number }>('/meta/limits').then((l) => setMax(l.upload_bytes), () => setMax(null)) }, [])
  const mb = max && Math.floor(max / 1024 / 1024)
  const ext = file?.name.split('.').pop()?.toLowerCase() ?? ''
  const problem = !file ? null : !ACCEPT.split(',').includes(`.${ext}`) ? 'CSV, TSV, XLSX, JSON, JSONL 파일이나 ZIP만 올릴 수 있어요.'
    : file.size === 0 ? '빈 파일이에요.' : max && file.size > max ? `${mb}MB를 넘는 파일은 올릴 수 없어요. 필요한 부분만 나눠 올려 주세요.` : null
  const send = async () => {
    if (!file || problem || busy || id) return
    if (half.current?.file !== file) half.current = { file, upload: crypto.randomUUID(), next: 0 }
    const at = half.current
    setBusy(true); setError(null); setSent(Math.min(file.size, at.next * PART))
    try {
      const parts = Math.max(1, Math.ceil(file.size / PART))
      let made: { id: string } | null = null
      for (let n = at.next; n < parts; n++) {
        const q = new URLSearchParams({ name: (name ? `${name} · ${file.name}` : file.name).slice(0, 100), filename: file.name.slice(-200), entry: entry.trim(),
          upload_id: at.upload, part: String(n), parts: String(parts) })
        const r = await api<{ id?: string }>(`/datasets/upload?${q}`, { tenant, method: 'POST', body: file.slice(n * PART, (n + 1) * PART),
          headers: { 'Content-Type': 'application/octet-stream' } })
        setSent(Math.min(file.size, (n + 1) * PART))
        if (r.id) made = { id: r.id }
        else at.next = n + 1
      }
      if (made) half.current = null
      if (made && onDone) onDone(made.id)
      else if (made) setId(made.id)
    } catch (err) {
      if (/^(VAL|DATA)\./.test(errorCode(err) ?? '')) half.current = null  // the server dropped the parts: start over
      setError(err)
    } finally { setBusy(false) }
  }
  if (id) return <RunStatus tenant={tenant} id={id} onAsk={onAsk} />
  if (!edit) return <p className="text-[13px] text-sub">편집자 이상만 파일을 올릴 수 있어요.</p>
  return (
    <form className="grid gap-2" onSubmit={(e) => { e.preventDefault(); void send() }}>
      <label htmlFor={`${uid}-f`} className="text-[12px] font-semibold text-sub">파일 (CSV, XLSX, JSON, JSONL 또는 ZIP)</label>
      <input id={`${uid}-f`} type="file" accept={ACCEPT} aria-describedby={`${uid}-h`} className="min-h-11 text-[13px] file:mr-3 file:min-h-11 file:rounded-lg file:border-0 file:bg-grey-100 file:px-3 file:py-2 file:text-[13px] file:font-semibold"
        onChange={(e) => { setFile(e.target.files?.[0] ?? null); setError(null) }} />
      {ext === 'zip' && (
        <div className="grid gap-1">
          <label htmlFor={`${uid}-e`} className="text-[12px] font-semibold text-sub">ZIP 안의 파일 경로 (선택)</label>
          <input id={`${uid}-e`} className={`${input} h-10 font-mono text-[13px]`} spellCheck={false} placeholder="비우면 첫 번째 표 파일" value={entry} onChange={(e) => setEntry(e.target.value)} />
        </div>
      )}
      <p id={`${uid}-h`} className={`text-[12px] ${problem ? 'text-err' : 'text-sub'}`} role={problem ? 'alert' : undefined}>
        {problem ?? `${mb ? `${mb}MB까지 올릴 수 있어요. ` : ''}한글 CSV는 UTF-8과 CP949(EUC-KR) 모두 읽어요. 엑셀은 첫 번째 시트를 읽어요.`}
      </p>
      {busy && file && <progress className="h-1.5 w-full accent-primary" max={file.size} value={sent} aria-label="올리는 중" />}
      <ErrorBox error={error} />
      <button className={`${btn('primary', 'sm')} ${TAP} justify-self-start`} disabled={!file || !!problem || busy}><Icon name="plus" className="size-4" />{busy ? '올리는 중…' : '올리고 분석하기'}</button>
    </form>
  )
}
