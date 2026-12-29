import { memo } from 'react'
import { Handle, Position, type NodeProps } from '@xyflow/react'
import { Icon } from '../../lib/icons'
import { type Cfg, type StepData, type Step, KINDS, OPS, list } from './model'

function summary(d: StepData): string {
  const c = d.config
  switch (d.type) {
    case 'source.dataset': case 'source.sql': return String(c.label ?? '설정 필요')
    case 'source.table': return c.table ? `${c.label ?? ''} · ${c.schema ?? 'public'}.${c.table}` : `${c.label ?? ''} · 표를 고르세요`
    case 'filter': return c.column ? `${c.column} ${OPS.find((o) => o[0] === (c.op ?? 'eq'))?.[1] ?? ''} ${c.value ?? ''}` : '조건을 정하세요'
    case 'select': return list(c.columns).join(', ') || '열을 고르세요'
    case 'rename': return Object.entries((c.mapping as Cfg) ?? {}).map(([a, b]) => `${a}→${b}`).join(', ') || '바꿀 이름을 정하세요'
    case 'join': return c.left_key ? `${c.left_key} = ${c.right_key ?? '?'} (${c.how === 'left' ? '왼쪽 모두' : '양쪽 일치'})` : '키를 정하세요'
    case 'aggregate': return list(c.group_by).length ? `${list(c.group_by).join(', ')}별` : '전체 집계'
    case 'sort': return c.column ? `${c.column} ${c.desc ? '내림차순' : '오름차순'}` : '열을 정하세요'
    case 'limit': return `${c.n ?? 100}행`
    case 'ai': return String(c.instruction || '원하는 결과를 적어 주세요')
    default: return KINDS[d.type].about
  }
}

// memo: while one block is dragged, the others keep their props and skip rendering
export const StepNode = memo(function StepNode({ data, selected }: NodeProps<Step>) {
  const k = KINDS[data.type]
  const s = data.status
  return (
    <div className={`w-[220px] rounded-xl border bg-white px-3 py-2.5 shadow-[0_1px_2px_rgba(0,0,0,0.06)] transition-shadow ${selected ? 'border-primary ring-2 ring-primary/20' : s?.state === 'error' ? 'border-err/40' : 'border-grey-200'}`}>
      {data.type === 'join'
        ? <><Handle type="target" id="left" position={Position.Left} style={{ top: '35%' }} /><Handle type="target" id="right" position={Position.Left} style={{ top: '72%' }} /></>
        : k.inputs > 0 && <Handle type="target" position={Position.Left} />}
      <div className="flex min-w-0 items-center gap-1.5 text-[13px] font-bold text-ink"><Icon name={k.icon} className="size-3.5 shrink-0 text-primary" /><span className="min-w-0 truncate">{k.label}</span></div>
      <div className="mt-0.5 truncate text-[12px] text-sub" title={summary(data)}>{summary(data)}</div>
      {data.type === 'join' && <div className="mt-1 text-[12px] text-sub">위 점: 왼쪽 · 아래 점: 오른쪽</div>}
      {s && <div className="mt-1.5 border-t border-grey-100 pt-1.5 text-[12px] font-semibold">
        {s.state === 'ok' ? <span className="tabular-nums text-ok">{s.rows?.toLocaleString('ko-KR')}행{s.truncated ? ' (잘림)' : ''}</span>
          : s.state === 'error' ? <span className="line-clamp-2 text-err" title={s.message}>오류: {s.message}</span> : <span className="text-sub">앞 단계 오류로 건너뜀</span>}
      </div>}
      {data.type !== 'output' && <Handle type="source" position={Position.Right} />}
    </div>
  )
})
