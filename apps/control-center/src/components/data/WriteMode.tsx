import { useId } from 'react'
import { Select } from '../../lib/select'
import { Field, input } from '../../lib/ui'
import { keyList, writeModeError, type WriteMode } from './writeRules'

// columns: the source's column names when known (checkboxes); otherwise a comma-separated text field.
export function WriteModeField({ value, onChange, columns }: { value: WriteMode; onChange: (w: WriteMode) => void; columns?: string[] }) {
  const id = useId()
  const err = writeModeError(value)
  const picked = new Set(keyList(value.keys))
  const toggle = (c: string) => {
    const next = new Set(picked)
    if (next.has(c)) next.delete(c)
    else next.add(c)
    onChange({ ...value, keys: [...next].join(',') })
  }
  return (
    <div className="grid gap-3">
      <Select label="새로 가져올 때" value={value.mode} onChange={(v) => onChange({ ...value, mode: v as WriteMode['mode'] })}
        options={[{ value: 'replace', label: '바꾸기', hint: '새로 읽은 행으로 통째로 바꿔요' },
          { value: 'append', label: '이어붙이기', hint: '이전 행 뒤에 새 행을 붙여요' },
          { value: 'upsert', label: '키로 갱신', hint: '키 열이 같은 행은 고치고, 없는 행은 더해요' }]} />
      {value.mode === 'upsert' && (columns?.length ? (
        <fieldset className="grid gap-2" aria-describedby={err ? `${id}-err` : undefined}>
          <legend className="mb-2 text-[15px] font-semibold text-body">키 열 (최대 10개)</legend>
          <div className="flex flex-wrap gap-x-4 gap-y-2">
            {columns.map((c) => (
              <label key={c} className="flex items-center gap-2 text-[14px] text-body">
                <input type="checkbox" className="size-4 accent-primary" checked={picked.has(c)} disabled={!picked.has(c) && picked.size >= 10} onChange={() => toggle(c)} />
                <span className="font-mono">{c}</span>
              </label>
            ))}
          </div>
        </fieldset>
      ) : (
        <Field label="키 열" hint="행을 구분하는 열 이름을 쉼표로 나눠 적어요. 최대 10개.">
          <input className={input} maxLength={1100} value={value.keys} onChange={(e) => onChange({ ...value, keys: e.target.value })}
            placeholder="예: id 또는 date,region" aria-invalid={!!err} aria-describedby={err ? `${id}-err` : undefined} />
        </Field>
      ))}
      {err && <span id={`${id}-err`} className="text-[13px] text-err">{err}</span>}
      {value.mode !== 'replace' && <p className="text-[13px] text-sub">10만 행을 넘으면 오래된 행부터 잘려요.</p>}
    </div>
  )
}
