/**
 * Birth against death of each feature. With `epsilon`, the diagram is that of the filtration
 * stopped at ε (ADR 07 D11): a feature born after ε is not reached and is faded; one still alive at
 * ε never dies there, so it is drawn at death ε, on the horizontal line, and ringed. The region
 * born by ε (left of the vertical line) is shaded. The axes keep the full diagram's range, so they
 * stay put as ε moves.
 */
export default function PersistenceDiagram({
  points,
  size = 320,
  epsilon,
}: {
  points: { birth: number; death: number; dim: 0 | 1 }[]
  size?: number
  epsilon?: number
}) {
  const max = Math.max(1, ...points.map((p) => p.death), epsilon ?? 0) * 1.1
  const pad = 36
  const scale = (v: number) => pad + (v / max) * (size - pad * 1.5)
  const state = (p: { birth: number; death: number }) =>
    epsilon === undefined ? 'full' : p.birth > epsilon ? 'unborn' : p.death > epsilon ? 'alive' : 'dead'

  return (
    <svg viewBox={`0 0 ${size} ${size}`} className="mx-auto block w-full" style={{ maxWidth: size }}>
      {epsilon !== undefined && (
        <g data-testid="diagram-epsilon">
          <rect
            x={pad}
            y={10}
            width={Math.max(0, scale(epsilon) - pad)}
            height={Math.max(0, size - pad - 10)}
            fill="var(--color-accent)"
            opacity={0.06}
          />
          <line x1={scale(epsilon)} y1={size - pad} x2={scale(epsilon)} y2={10} stroke="var(--color-text-muted)" strokeDasharray="3 3" />
          <line x1={pad} y1={size - scale(epsilon)} x2={size - 10} y2={size - scale(epsilon)} stroke="var(--color-text-muted)" strokeDasharray="3 3" />
          <text x={scale(epsilon) + 4} y={size - pad - 4} fontSize={9} fill="var(--color-text-muted)">
            ε
          </text>
        </g>
      )}
      <line x1={pad} y1={size - pad} x2={size - 10} y2={size - pad} stroke="var(--color-border-strong)" />
      <line x1={pad} y1={size - pad} x2={pad} y2={10} stroke="var(--color-border-strong)" />
      {/* diagonal birth = death reference line */}
      <line x1={pad} y1={size - pad} x2={size - 10} y2={10} stroke="var(--color-border)" strokeDasharray="4 4" />

      <text x={size / 2} y={size - 6} fontSize={10} textAnchor="middle" fill="var(--color-text-muted)">
        Birth
      </text>
      <text x={10} y={size / 2} fontSize={10} textAnchor="middle" fill="var(--color-text-muted)" transform={`rotate(-90 10 ${size / 2})`}>
        Death
      </text>

      {points.map((p, i) => {
        const at = state(p)
        const death = at === 'alive' && epsilon !== undefined ? epsilon : p.death
        const r = p.dim === 0 ? 4 : 5.5
        const color = p.dim === 0 ? 'var(--color-accent-strong)' : 'var(--color-risk-high)'
        return (
          <g key={i} data-state={epsilon === undefined ? undefined : at} data-alive={at === 'alive' ? 'true' : undefined}>
            <circle cx={scale(p.birth)} cy={size - scale(death)} r={r} fill={color} opacity={at === 'unborn' ? 0.15 : 0.85} />
            {at === 'alive' && (
              <circle cx={scale(p.birth)} cy={size - scale(death)} r={r + 3} fill="none" stroke={color} strokeWidth={1.2} />
            )}
          </g>
        )
      })}

      <g transform={`translate(${size - 130}, 16)`}>
        <circle cx={0} cy={0} r={4} fill="var(--color-accent-strong)" />
        <text x={8} y={3} fontSize={9} fill="var(--color-text-muted)">H0 — components</text>
        <circle cx={0} cy={14} r={5.5} fill="var(--color-risk-high)" />
        <text x={8} y={17} fontSize={9} fill="var(--color-text-muted)">H1 — loops</text>
      </g>
    </svg>
  )
}
