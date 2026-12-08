// The stored Betti curves of one window (C-FR-16, stage 5 "Betti" of the guide's pipeline):
// β0 and β1 against the filtration scale ε, exactly as the risk service stored them. A Betti curve
// is a step function, β_k(ε) = #{(b, d) ∈ Dgm_k : b ≤ ε < d}, so each value holds until the next
// grid point. β0 and β1 have very different ranges (up to the basket size against a few loops),
// so each gets its own row and its own count axis, on one shared ε axis. Colours match the
// persistence diagram's H0 and H1 marks. `epsilon` marks the slider's scale on both rows.

const WIDTH = 600
const ROW = 90
const PAD_LEFT = 32
const PAD_RIGHT = 8
const GAP = 22
// Each row's title sits in its own band above the plot, so no curve runs through it
const TITLE = 16

const SERIES = [
  { key: 'beta0', label: 'β0 — components', color: 'var(--color-accent-strong)' },
  { key: 'beta1', label: 'β1 — loops', color: 'var(--color-risk-high)' },
] as const

/** The step path of one curve: value i holds from grid[i] to grid[i + 1]. */
function stepPath(grid: number[], values: number[], x: (v: number) => number, y: (v: number) => number): string {
  const n = Math.min(grid.length, values.length)
  if (n === 0) return ''
  const parts = [`M ${x(grid[0]).toFixed(1)} ${y(values[0]).toFixed(1)}`]
  for (let i = 1; i < n; i += 1) {
    parts.push(`H ${x(grid[i]).toFixed(1)}`, `V ${y(values[i]).toFixed(1)}`)
  }
  return parts.join(' ')
}

export default function BettiCurves({
  grid,
  beta0,
  beta1,
  epsilon,
}: {
  grid: number[]
  beta0: number[]
  beta1: number[]
  epsilon?: number
}) {
  const lo = grid[0] ?? 0
  const hi = grid.at(-1) ?? 1
  const span = hi > lo ? hi - lo : 1
  const x = (v: number) => PAD_LEFT + ((v - lo) / span) * (WIDTH - PAD_LEFT - PAD_RIGHT)
  const curves = { beta0, beta1 }
  const height = SERIES.length * (TITLE + ROW) + (SERIES.length - 1) * GAP + 24

  return (
    <div className="w-full overflow-x-auto" data-testid="betti-curves">
      <svg viewBox={`0 0 ${WIDTH} ${height}`} className="w-full" style={{ minWidth: 480 }} role="img" aria-label="Betti curves β0 and β1 against the filtration scale ε">
        {SERIES.map((s, row) => {
          const values = curves[s.key]
          const block = row * (TITLE + ROW + GAP)
          const top = block + TITLE
          const max = Math.max(1, ...values)
          const y = (v: number) => top + ROW - (v / max) * ROW
          return (
            <g key={s.key} data-testid={`betti-${s.key}`}>
              <line x1={PAD_LEFT} x2={WIDTH - PAD_RIGHT} y1={top} y2={top} stroke="var(--color-border)" />
              <line x1={PAD_LEFT} x2={WIDTH - PAD_RIGHT} y1={top + ROW} y2={top + ROW} stroke="var(--color-border-strong)" />
              <text x={PAD_LEFT - 6} y={top + 4} fontSize={10} textAnchor="end" fill="var(--color-text-muted)" data-testid={`betti-${s.key}-max`}>
                {max}
              </text>
              <text x={PAD_LEFT - 6} y={top + ROW} fontSize={10} textAnchor="end" fill="var(--color-text-muted)">
                0
              </text>
              <text x={PAD_LEFT} y={block + 11} fontSize={10} fill="var(--color-text-secondary)">
                {s.label}
              </text>
              <path d={stepPath(grid, values, x, y)} fill="none" stroke={s.color} strokeWidth={1.75} data-testid={`betti-${s.key}-path`} />
            </g>
          )
        })}
        {epsilon !== undefined && epsilon >= lo && epsilon <= hi && (
          <g data-testid="betti-epsilon">
            <line x1={x(epsilon)} x2={x(epsilon)} y1={TITLE} y2={height - 24} stroke="var(--color-text-muted)" strokeDasharray="3 3" />
            <text x={x(epsilon) + 3} y={TITLE + 10} fontSize={10} fill="var(--color-text-muted)">
              ε
            </text>
          </g>
        )}
        <text x={PAD_LEFT} y={height - 4} fontSize={10} textAnchor="start" fill="var(--color-text-muted)">
          ε = {lo}
        </text>
        <text x={(PAD_LEFT + WIDTH - PAD_RIGHT) / 2} y={height - 4} fontSize={10} textAnchor="middle" fill="var(--color-text-muted)">
          Filtration scale ε (distance threshold)
        </text>
        <text x={WIDTH - PAD_RIGHT} y={height - 4} fontSize={10} textAnchor="end" fill="var(--color-text-muted)">
          ε = {hi}
        </text>
      </svg>
    </div>
  )
}
