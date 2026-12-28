import { type Proposal } from '../../lib/api'
import { Icon } from '../../lib/icons'
import { navigate } from '../../lib/nav'
import { stripEmoji } from '../../lib/rich'
import { btn } from '../../lib/ui'
import { TAP } from './Ext'

type Choice = { label: string; kind: 'ask' | 'open'; value: string }

export function ChoicesCard({ p, busy, onAsk }: { p: Proposal; busy: boolean; onAsk: (text: string) => void }) {
  const { question, options } = p.input as { question: string; options: Choice[] }
  // only console pages: the server already drops other values, this is defence in depth
  const usable = options.filter((o) => o.kind === 'ask' || /^\/app\//.test(o.value))
  if (!usable.length) return null
  return (
    <div role="group" aria-label={question || '다음 단계'} className="mt-2.5 grid gap-1.5 pl-1">
      {question && <p className="text-[12px] font-semibold text-sub">{stripEmoji(question)}</p>}
      <div className="flex flex-wrap gap-1.5">
        {usable.map((o) => (
          <button key={o.label + o.value} type="button" disabled={busy} className={`${btn(o.kind === 'open' ? 'weak' : 'grey', 'sm')} ${TAP}`}
            onClick={() => (o.kind === 'ask' ? onAsk(o.value) : navigate(o.value))}>
            {stripEmoji(o.label)}{o.kind === 'open' && <Icon name="arrow" className="size-3.5" />}
          </button>
        ))}
      </div>
    </div>
  )
}
