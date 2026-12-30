import { useMemo } from 'react'
import { Background, Controls, Handle, MarkerType, Position, ReactFlow, type Edge, type Node, type NodeProps } from '@xyflow/react'
import { go, type Definition } from './model'
import '@xyflow/react/dist/style.css'

type Kind = Node<{ label: string; api_name: string; count: number }>
function KindNode({ data }: NodeProps<Kind>) {
  return (
    <div className="pointer-events-auto w-[180px] rounded-xl border border-grey-300 bg-white shadow-[0_1px_2px_rgba(0,0,0,0.06)] transition-colors hover:border-primary">
      <Handle type="target" position={Position.Left} className="invisible!" />
      <button type="button" className="grid w-full px-3.5 py-2.5 text-left" onClick={() => go({ type: data.api_name })}>
        <span className="truncate text-[15px] font-semibold">{data.label}</span><span className="text-[12px] text-sub">속성 {data.count}개</span>
      </button>
      <Handle type="source" position={Position.Right} className="invisible!" />
    </div>
  )
}
const nodeTypes = { kind: KindNode }

/** Columns by how far a kind is down the chain of links (주문상품 → 주문 → 고객). */
function layout(d: Definition): [Kind[], Edge[]] {
  const depth = new Map(d.object_types.map((o) => [o.id, 0]))
  const last = Math.min(d.object_types.length - 1, 5)  // links in a circle would push forever
  for (let i = 0; i < last; i++) for (const l of d.link_types) if (l.from_id !== l.to_id) depth.set(l.to_id, Math.min(last, Math.max(depth.get(l.to_id)!, depth.get(l.from_id)! + 1)))
  const rows: number[] = []
  const name = new Map(d.object_types.map((o) => [o.id, o.label]))
  return [d.object_types.map((o) => {
    const x = depth.get(o.id)!
    rows[x] = (rows[x] ?? 0) + 1
    return { id: o.id, type: 'kind', position: { x: x * 330, y: (rows[x] - 1) * 110 }, data: { label: o.label, api_name: o.api_name, count: o.properties.length } }
  }), d.link_types.map((l) => ({ id: l.id, ariaLabel: `${name.get(l.from_id)}에서 ${name.get(l.to_id)}(으)로: ${l.label}`, source: l.from_id, target: l.to_id, label: l.label, markerEnd: { type: MarkerType.ArrowClosed }, labelStyle: { fontSize: 12 } }))]
}

export function Graph({ definition }: { definition: Definition }) {
  const [nodes, edges] = useMemo(() => layout(definition), [definition])
  return (
    <div className="h-[420px] overflow-hidden rounded-[var(--radius-card)] border border-grey-200 bg-white" role="group" aria-label="관계 그림">
      <ReactFlow nodes={nodes} edges={edges} nodeTypes={nodeTypes} fitView fitViewOptions={{ maxZoom: 1 }} minZoom={0.2} nodesDraggable={false} nodesConnectable={false} nodesFocusable={false}
        edgesFocusable={false} elementsSelectable={false} zoomOnScroll={false} preventScrolling={false} proOptions={{ hideAttribution: true }}
        ariaLabelConfig={{ 'controls.ariaLabel': '보기 조절', 'controls.zoomIn.ariaLabel': '확대', 'controls.zoomOut.ariaLabel': '축소', 'controls.fitView.ariaLabel': '전체 보기' }}>
        <Background /><Controls showInteractive={false} />
      </ReactFlow>
    </div>
  )
}
