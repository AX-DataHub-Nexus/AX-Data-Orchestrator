import { useState, type FormEvent } from 'react'
import { Dialog, dialogFooter } from '../../lib/dialog'
import { Select } from '../../lib/select'
import { btn, Chip, ErrorBox, Field, inputMd, inputSm } from '../../lib/ui'
import { isLink, isRule, SEVERITY, type Entry, type LinkType, type ObjectType, type RuleProposal, type Value } from './model'

const H3 = 'text-[15px] font-semibold text-body'

/** Change a proposal before approving it, or something that is already in. Names and settings only; the data stays as it is. */
export function EditEntry({ entry, named, fixed, onSave, onClose }: {
  entry: Entry; named: (id: string) => string; fixed: boolean; onSave: (v: Value) => Promise<void>; onClose: () => void
}) {
  const [v, setV] = useState<Value>(entry.value)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<unknown>(null)
  const save = async (e: FormEvent) => {
    e.preventDefault()
    setBusy(true); setError(null)
    try { await onSave(v) } catch (err) { setError(err); setBusy(false) }
  }
  const decided = entry.state !== 'PROPOSED' && entry.state !== 'REJECTED'
  const noKey = !isRule(v) && !isLink(v) && !v.key.length
  return (
    <Dialog open onClose={onClose} title={isRule(v) ? '규칙 고치기' : isLink(v) ? '관계 고치기' : '객체 고치기'}>
      <form onSubmit={(e) => void save(e)} className="grid gap-5">
        {isRule(v) ? <RuleFields v={v} set={setV} /> : <>
          <Field label="이름" hint={isLink(v) ? '예: 주문한 고객' : '예: 고객, 주문'}><input className={inputMd} required maxLength={100} value={v.label} onChange={(e) => setV({ ...v, label: e.target.value })} /></Field>
          <Field label="설명 (선택)"><input className={inputMd} maxLength={500} value={v.description} onChange={(e) => setV({ ...v, description: e.target.value })} /></Field>
          {isLink(v) ? <LinkFields v={v} set={setV} named={named} /> : <ObjectFields v={v} set={setV} />}
          <details>
            <summary className="min-h-11 content-center text-[14px] font-semibold text-sub">앱과 연동할 때 쓰는 영문 이름</summary>
            <div className="pt-2"><Field label="영문 이름" hint={fixed ? '이미 게시해서 바꿀 수 없어요. 앱이 이 이름으로 읽고 있을 수 있어요.' : '영문 소문자로 시작하고 소문자, 숫자, 밑줄(_)만 쓸 수 있어요. 다른 것과 겹치면 안 돼요.'}>
              <input className={`${inputMd} font-mono`} required pattern="[a-z][a-z0-9_]{0,59}" title="영문 소문자로 시작하고 소문자, 숫자, 밑줄만 써 주세요" disabled={fixed} value={v.api_name} onChange={(e) => setV({ ...v, api_name: e.target.value })} /></Field></div>
          </details>
        </>}
        <div className={dialogFooter}>
          {!!error && <div className="col-span-2"><ErrorBox error={error} /></div>}
          <button type="button" className={btn('grey', 'lg')} onClick={onClose}>취소</button>
          <button type="submit" className={btn('primary', 'lg')} disabled={busy || noKey}>{busy ? '저장하는 중…' : decided ? '저장' : '고쳐서 승인'}</button>
        </div>
      </form>
    </Dialog>
  )
}

function ObjectFields({ v, set }: { v: ObjectType; set: (v: ObjectType) => void }) {
  const columns = v.properties.filter((p) => p.source_column).map((p) => ({ value: p.source_column!, label: p.label, hint: p.label === p.source_column ? undefined : p.source_column! }))
  const [all] = useState(v.rules)  // unticked rules stay on screen until saved
  const kept = new Set(v.rules.map((r) => r.id))
  const setKey = (i: number, c: string) => set({ ...v, key: c ? [...v.key.slice(0, i), c, ...v.key.slice(i + 1)] : v.key.slice(0, i) })
  return (
    <>
      <div role="group" aria-label="하나씩 구분하는 열" className="grid gap-2">
        <p className={H3}>하나씩 구분하는 열(키)</p>
        <p className="text-[13px] leading-relaxed text-sub">고객번호처럼 값이 겹치지 않고 비어 있지 않은 열이에요. 하나로 구분이 안 되면 열을 더 골라 주세요.</p>
        {[0, 1, 2].filter((i) => i <= v.key.length).map((i) => (
          <Select key={i} label={i ? `함께 볼 열 ${i}` : '구분하는 열'} value={v.key[i] ?? ''} placeholder={i ? '함께 볼 열 더하기 (선택)' : '열을 골라 주세요'} onChange={(c) => setKey(i, c)}
            options={[...(i && v.key[i] ? [{ value: '', label: '빼기' }] : []), ...columns.filter((c) => c.value === v.key[i] || !v.key.includes(c.value))]} />
        ))}
      </div>
      <div className="grid gap-2">
        <p className={H3}>목록에서 이름으로 보여 줄 것</p>
        <Select label="이름으로 보여 줄 것" value={v.title_property ?? ''} onChange={(p) => set({ ...v, title_property: p || null })}
          options={[{ value: '', label: '구분하는 열의 값' }, ...v.properties.map((p) => ({ value: p.api_name, label: p.label }))]} />
      </div>
      <fieldset className="grid gap-2">
        <legend className={H3}>속성 이름</legend>
        <p className="text-[13px] leading-relaxed text-sub">왼쪽은 데이터셋의 열, 오른쪽은 화면에 보일 이름이에요.</p>
        <ul className="grid gap-2">
          {v.properties.map((p, i) => (
            <li key={p.id} className="grid grid-cols-[minmax(0,2fr)_minmax(0,3fr)] items-center gap-3">
              <span className="min-w-0 text-[13px] text-sub"><span className="block truncate" title={p.source_column ?? undefined}>{p.source_column ?? '계산한 값'}</span>{p.pii && <Chip tone="warn">개인정보</Chip>}</span>
              <input className={`${inputSm} max-sm:h-11`} required maxLength={100} aria-label={`${p.source_column ?? p.label} 속성 이름`} value={p.label}
                onChange={(e) => set({ ...v, properties: v.properties.map((x, n) => (n === i ? { ...x, label: e.target.value } : x)) })} />
            </li>
          ))}
        </ul>
      </fieldset>
      {all.length > 0 && (
        <fieldset className="grid gap-1">
          <legend className={H3}>함께 넣을 규칙</legend>
          <p className="text-[13px] leading-relaxed text-sub">지금 데이터에서 보인 모습이에요. 맞지 않는 객체에 표시만 하고, 데이터를 막거나 바꾸지 않아요.</p>
          {all.map((r) => (
            <label key={r.id} className="flex min-h-11 items-center gap-3 text-[14px]">
              <input type="checkbox" className="size-5 shrink-0 accent-primary" checked={kept.has(r.id)}
                onChange={(e) => set({ ...v, rules: all.filter((x) => (x.id === r.id ? e.target.checked : kept.has(x.id))) })} />{r.label}
            </label>
          ))}
        </fieldset>
      )}
    </>
  )
}

function LinkFields({ v, set, named }: { v: LinkType; set: (v: LinkType) => void; named: (id: string) => string }) {
  return (
    <label className="flex min-h-11 items-center gap-3 text-[15px]">
      <input type="checkbox" className="size-5 shrink-0 accent-primary" checked={v.cardinality === 'N:1'} onChange={(e) => set({ ...v, cardinality: e.target.checked ? 'N:1' : '1:1' })} />
      {named(v.to_id)} 하나에 {named(v.from_id)} 여러 개가 이어질 수 있어요
    </label>
  )
}

function RuleFields({ v, set }: { v: RuleProposal; set: (v: RuleProposal) => void }) {
  return (
    <>
      <Field label="규칙 이름"><input className={inputMd} required maxLength={100} value={v.rule.label} onChange={(e) => set({ ...v, rule: { ...v.rule, label: e.target.value } })} /></Field>
      <div className="grid gap-2">
        <p className={H3}>맞지 않을 때 표시</p>
        <Select label="맞지 않을 때 표시" value={v.rule.severity} onChange={(s) => set({ ...v, rule: { ...v.rule, severity: s as RuleProposal['rule']['severity'] } })}
          options={Object.entries(SEVERITY).map(([value, [label]]) => ({ value, label }))} />
        <p className="text-[13px] leading-relaxed text-sub">화면에 표시만 해요. 데이터를 막거나 바꾸지 않아요.</p>
      </div>
    </>
  )
}
