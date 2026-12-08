// Every window of the analysis at ε (C-FR-24): the regime-shift score, and beneath it the loops
// (H1) born by ε that the score is built from, on one shared time axis. Two measures with different
// ranges, so each gets its own row rather than a second y-axis. Flagged windows carry a triangle and
// the word "shift" as well as a colour; the window shown on the page is a dashed line. Every window
// is a hover target with its values, and a click selects it. Values are drawn exactly as the risk
// service sent them; nothing is computed here (C-FR-16).

import type { WindowSignal } from '../../services/api/risk'

const WIDTH = 600
const ROW = 90
const PAD_LEFT = 32
const PAD_RIGHT = 8
const GAP = 22

const SHIFT_COLOR = 'var(--color-accent-strong)'
const LOOP_COLOR = 'var(--color-risk-high)'
const FLAG_COLOR = 'var(--color-risk-severe)'

/** A path through the defined values, broken where a value is missing. */
function brokenPath(values: (number | null)[], x: (i: number) => number, y: (v: number) => number): string {
  const parts: string[] = []
  let open = false
  values.forEach((v, i) => {
    if (v === null) {
      open = false
      return
    }
    parts.push(`${open ? 'L' : 'M'} ${x(i).toFixed(1)} ${y(v).toFixed(1)}`)
    open = true
  })
  return parts.join(' ')
}

function describe(w: WindowSignal): string {
  const shift = w.shift === null ? `no score (${w.shift_reason ?? 'none'})` : `${w.shift.toFixed(1)} / 100`
  const loops = w.loops === null ? 'skipped' : `${w.loops} ${w.loops === 1 ? 'loop' : 'loops'}`
  return `Window ending ${w.window_end}: regime shift ${shift}; ${loops} born by ε${w.flagged ? '; flagged as a regime shift' : ''}`
}

export default function ShiftChart({
  windows,
  selected,
  onSelect,
}: {
  windows: WindowSignal[]
  selected?: string
  onSelect?: (windowId: string) => void
}) {
  const n = windows.length
  const step = (WIDTH - PAD_LEFT - PAD_RIGHT) / Math.max(1, n)
  const x = (i: number) => PAD_LEFT + step * (i + 0.5)
  const height = 2 * ROW + GAP + 24
  const loopTop = ROW + GAP
  const loopMax = Math.max(1, ...windows.map((w) => w.loops ?? 0))
  const yShift = (v: number) => ROW - (v / 100) * ROW
  const yLoops = (v: number) => loopTop + ROW - (v / loopMax) * ROW
  const at = windows.findIndex((w) => w.window_id === selected)

  return (
    <div className="w-full overflow-x-auto" data-testid="shift-chart">
      <svg
        viewBox={`0 0 ${WIDTH} ${height}`}
        className="w-full"
        style={{ minWidth: 480 }}
        role="img"
        aria-label="Regime-shift score and loops born by ε for every window of the analysis"
      >
        {/* row 1: the regime-shift score, 0 to 100, with 50 (a typical move) dashed */}
        <line x1={PAD_LEFT} x2={WIDTH - PAD_RIGHT} y1={0} y2={0} stroke="var(--color-border)" />
        <line x1={PAD_LEFT} x2={WIDTH - PAD_RIGHT} y1={ROW} y2={ROW} stroke="var(--color-border-strong)" />
        <line x1={PAD_LEFT} x2={WIDTH - PAD_RIGHT} y1={yShift(50)} y2={yShift(50)} stroke="var(--color-border)" strokeDasharray="2 3" />
        <text x={PAD_LEFT - 6} y={4} fontSize={10} textAnchor="end" fill="var(--color-text-muted)">100</text>
        <text x={PAD_LEFT - 6} y={yShift(50) + 3} fontSize={10} textAnchor="end" fill="var(--color-text-muted)">50</text>
        <text x={PAD_LEFT - 6} y={ROW} fontSize={10} textAnchor="end" fill="var(--color-text-muted)">0</text>
        <text x={PAD_LEFT + 4} y={12} fontSize={10} fill="var(--color-text-muted)">Regime-shift score</text>
        <path
          d={brokenPath(windows.map((w) => w.shift), x, yShift)}
          fill="none"
          stroke={SHIFT_COLOR}
          strokeWidth={2}
          data-testid="shift-path"
        />

        {/* row 2: the loops born by ε in each window */}
        <line x1={PAD_LEFT} x2={WIDTH - PAD_RIGHT} y1={loopTop} y2={loopTop} stroke="var(--color-border)" />
        <line x1={PAD_LEFT} x2={WIDTH - PAD_RIGHT} y1={loopTop + ROW} y2={loopTop + ROW} stroke="var(--color-border-strong)" />
        <text x={PAD_LEFT - 6} y={loopTop + 4} fontSize={10} textAnchor="end" fill="var(--color-text-muted)">{loopMax}</text>
        <text x={PAD_LEFT - 6} y={loopTop + ROW} fontSize={10} textAnchor="end" fill="var(--color-text-muted)">0</text>
        <text x={PAD_LEFT + 4} y={loopTop + 12} fontSize={10} fill="var(--color-text-muted)">Loops (H1) born by ε</text>
        <path
          d={brokenPath(windows.map((w) => w.loops), x, yLoops)}
          fill="none"
          stroke={LOOP_COLOR}
          strokeWidth={2}
          data-testid="loops-path"
        />

        {at >= 0 && (
          <line
            x1={x(at)}
            x2={x(at)}
            y1={0}
            y2={loopTop + ROW}
            stroke="var(--color-text-muted)"
            strokeDasharray="3 3"
            data-testid="shift-selected"
          />
        )}

        {windows.map((w, i) =>
          w.flagged ? (
            <g key={`flag-${w.window_id}`} data-testid="shift-flag">
              <path
                d={`M ${x(i)} ${yShift(w.shift ?? 100) - 9} l 5 8 h -10 z`}
                fill={FLAG_COLOR}
                stroke="var(--color-bg-1, white)"
                strokeWidth={1}
              />
              {(i === windows.length - 1 || !windows.slice(i + 1).some((v) => v.flagged)) && (
                <text x={x(i)} y={Math.max(9, yShift(w.shift ?? 100) - 12)} fontSize={9} textAnchor="middle" fill="var(--color-text-secondary)">
                  shift
                </text>
              )}
            </g>
          ) : null,
        )}

        {/* hover and click targets, one full-height column per window */}
        {windows.map((w, i) => (
          <rect
            key={w.window_id}
            x={x(i) - step / 2}
            y={0}
            width={step}
            height={loopTop + ROW}
            fill="transparent"
            className={onSelect ? 'cursor-pointer' : undefined}
            onClick={onSelect ? () => onSelect(w.window_id) : undefined}
            data-testid="shift-window"
            data-window={w.window_id}
          >
            <title>{describe(w)}</title>
          </rect>
        ))}

        {n > 0 && (
          <>
            <text x={PAD_LEFT} y={height - 4} fontSize={10} textAnchor="start" fill="var(--color-text-muted)">
              {windows[0].window_end}
            </text>
            <text x={(PAD_LEFT + WIDTH - PAD_RIGHT) / 2} y={height - 4} fontSize={10} textAnchor="middle" fill="var(--color-text-muted)">
              Window end
            </text>
            <text x={WIDTH - PAD_RIGHT} y={height - 4} fontSize={10} textAnchor="end" fill="var(--color-text-muted)">
              {windows[n - 1].window_end}
            </text>
          </>
        )}
      </svg>
    </div>
  )
}
