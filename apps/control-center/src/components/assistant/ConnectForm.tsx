import { useState } from 'react'
import { Icon } from '../../lib/icons'
import { stripEmoji } from '../../lib/rich'
import { btn, input } from '../../lib/ui'
import { TAP, Ext } from './Ext'
import { fieldError, fill, type Form, type Values } from './form'

// The form's fields with live Korean validation (shown once a field was touched or a submit was tried)
export function FormFields({ form, vals, setVals, id, tried, disabled }: { form: Form; vals: Values; setVals: (v: Values) => void; id: string; tried: boolean; disabled?: boolean }) {
  const [touched, setTouched] = useState<Record<string, boolean>>({})
  return (
    <div className="grid gap-2 sm:grid-cols-2">
      {form.fields.map((f) => {
        const err = (tried || touched[f.name]) ? fieldError(f, vals[f.name]) : null
        const fid = `${id}-${f.name}`
        const common = { id: fid, disabled, 'aria-invalid': !!err, 'aria-describedby': `${fid}-h`, onBlur: () => setTouched({ ...touched, [f.name]: true }) }
        const wide = f.raw || f.name === 'records_path' || f.options
        return (
          <div key={f.name} className={`grid gap-1 ${wide ? 'sm:col-span-2' : ''}`}>
            <label htmlFor={fid} className="text-[12px] font-semibold text-sub">{stripEmoji(f.label)}{!f.required && <span className="font-normal"> (선택)</span>}</label>
            {f.options ? (
              <select {...common} className={`${input} h-11 text-[14px]`} value={vals[f.name] ?? ''} onChange={(e) => setVals({ ...vals, [f.name]: e.target.value })}>
                {(!f.required || !vals[f.name]) && <option value="">{f.required ? '골라 주세요' : '선택 안 함'}</option>}
                {f.options.map(([v, l]) => <option key={v} value={v}>{stripEmoji(l)}</option>)}
              </select>
            ) : (
              <input {...common} className={`${input} h-11 font-mono text-[13px] ${err ? 'border-err' : ''}`} spellCheck={false} autoComplete="off"
                value={vals[f.name] ?? ''} onChange={(e) => setVals({ ...vals, [f.name]: e.target.value })} />
            )}
            <p id={`${fid}-h`} className={`text-[12px] ${err ? 'text-err' : 'text-sub'}`} role={err ? 'alert' : undefined}>{err ?? stripEmoji(f.help)}</p>
          </div>
        )
      })}
    </div>
  )
}

// access "guide": no programmatic read here. The fields fill the official download commands and links.
export function GuideSteps({ form, vals, setVals, id, signup, approval }: { form: Form; vals: Values; setVals: (v: Values) => void; id: string; signup: string | null; approval: string | null }) {
  const [copied, setCopied] = useState<number | null>(null)
  const lines = form.guide.map((g) => fill(g, form, vals))
  const copy = async (n: number, t: string) => {
    try { await navigator.clipboard.writeText(t); setCopied(n) } catch { setCopied(null) }
  }
  return (
    <div className="grid gap-3">
      <div className="flex flex-wrap items-center gap-2">
        <Ext href={signup} kind="weak"><Icon name="key" className="size-4" />키 발급·이용 신청</Ext>
        {approval && <span className="text-[13px] text-sub">{stripEmoji(approval)}</span>}
      </div>
      <FormFields form={form} vals={vals} setVals={setVals} id={id} tried={false} />
      {lines.length > 0 && (
        <ol className="grid gap-1.5">
          {lines.map((l, n) => l ? (
            <li key={n} className="flex items-center gap-2 rounded-lg bg-grey-50 px-3 py-2">
              <code className="min-w-0 flex-1 break-all font-mono text-[12.5px] text-body">{l}</code>
              <button type="button" className={`${btn('grey', 'sm')} ${TAP} shrink-0`} onClick={() => void copy(n, l)}>{copied === n ? '복사됨' : '복사'}</button>
            </li>
          ) : <li key={n} className="rounded-lg border border-dashed border-grey-200 px-3 py-2 text-[12.5px] text-sub">위 항목을 채우면 명령이 만들어져요.</li>)}
        </ol>
      )}
      <div className="flex flex-wrap gap-2">
        {form.links.map((k) => { const u = fill(k.url, form, vals); return u && <Ext key={k.label} href={u}>{stripEmoji(k.label)}</Ext> })}
      </div>
    </div>
  )
}
