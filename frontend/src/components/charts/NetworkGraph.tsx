import { useMemo } from 'react'

const LOOP_COLOR = 'var(--color-risk-high)'

/**
 * Assets on a circle, joined where their distance is at most the threshold. When `edges` is
 * given (index pairs, as the risk service computes them) those are drawn instead, with any
 * `triangles` filled and each cycle in `loops` traced in the H1 colour of the persistence diagram.
 */
export default function NetworkGraph({
  assets,
  distanceMatrix,
  threshold,
  size = 320,
  edges: given,
  triangles = [],
  loops = [],
}: {
  assets: string[]
  distanceMatrix: number[][]
  threshold: number
  size?: number
  edges?: number[][]
  triangles?: number[][]
  loops?: number[][]
}) {
  const nodes = useMemo(() => {
    const r = size / 2 - 40
    const cx = size / 2
    const cy = size / 2
    return assets.map((a, i) => {
      const angle = (i / assets.length) * Math.PI * 2 - Math.PI / 2
      return { symbol: a, x: cx + r * Math.cos(angle), y: cy + r * Math.sin(angle) }
    })
  }, [assets, size])

  const edges: { a: number; b: number; d: number }[] = []
  if (given) {
    for (const [a, b] of given) edges.push({ a, b, d: distanceMatrix[a]?.[b] ?? 0 })
  } else {
    for (let i = 0; i < assets.length; i++) {
      for (let j = i + 1; j < assets.length; j++) {
        const d = distanceMatrix[i][j]
        if (d <= threshold) edges.push({ a: i, b: j, d })
      }
    }
  }

  const onLoop = new Set(loops.flat())
  const loopEdges = loops.flatMap((cycle) => cycle.map((a, i) => [a, cycle[(i + 1) % cycle.length]] as const))

  return (
    <svg viewBox={`0 0 ${size} ${size}`} className="mx-auto block w-full" style={{ maxWidth: size }}>
      {/* One light tint for the union of the filled triangles: drawn opaque inside a translucent
          group, so thousands of overlapping triangles don't build up into a solid disk */}
      <g opacity={0.14}>
        {triangles.map(([a, b, c]) => (
          <polygon
            key={`t${a}-${b}-${c}`}
            data-testid="complex-triangle"
            points={[a, b, c].map((k) => `${nodes[k].x},${nodes[k].y}`).join(' ')}
            fill="var(--color-accent)"
          />
        ))}
      </g>
      {edges.map((e) => (
        <line
          key={`e${e.a}-${e.b}`}
          data-testid="complex-edge"
          x1={nodes[e.a].x}
          y1={nodes[e.a].y}
          x2={nodes[e.b].x}
          y2={nodes[e.b].y}
          stroke="var(--color-accent)"
          strokeWidth={Math.max(0.6, 2.2 - e.d * 1.8)}
          opacity={0.55}
        />
      ))}
      {loopEdges.map(([a, b], i) => (
        <line
          key={`l${i}`}
          data-testid="loop-edge"
          x1={nodes[a].x}
          y1={nodes[a].y}
          x2={nodes[b].x}
          y2={nodes[b].y}
          stroke={LOOP_COLOR}
          strokeWidth={3}
          strokeLinecap="round"
          opacity={0.9}
        />
      ))}
      {nodes.map((n, i) => (
        <g key={n.symbol}>
          <circle
            cx={n.x}
            cy={n.y}
            r={16}
            fill="var(--color-bg-2)"
            stroke={onLoop.has(i) ? LOOP_COLOR : 'var(--color-accent-strong)'}
            strokeWidth={onLoop.has(i) ? 2.5 : 1.5}
          />
          <text x={n.x} y={n.y + 4} fontSize={9.5} textAnchor="middle" fill="var(--color-text-primary)" fontWeight={600}>
            {n.symbol}
          </text>
        </g>
      ))}
    </svg>
  )
}
