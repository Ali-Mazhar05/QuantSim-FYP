// Every window of the analysis at ε (C-FR-24): the regime-shift score, and beneath it the loops
// (H1) born by ε that the score is built from, on one shared time axis. Two measures with different
// ranges, so each gets its own row rather than a second y-axis. Each row's title sits in its own
// band above the plot, and flagged windows are marked in a strip of their own above the score, so
// no line runs through a label or a mark. The window shown on the page is a dashed line. Every
// window is a hover target with its values, and a click selects it. Values are drawn exactly as the
// risk service sent them; nothing is computed here (C-FR-16).

import type { WindowSignal } from '../../services/api/risk'

const WIDTH = 600
const ROW = 90
const PAD_LEFT = 32
const PAD_RIGHT = 8
const GAP = 18
const TITLE = 16
const FLAGS = 12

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

function Axis({ top, max, title, titleY }: { top: number; max: number; title: string; titleY: number }) {
  return (
    <>
      <text x={PAD_LEFT} y={titleY} fontSize={10} fill="var(--color-text-secondary)">
        {title}
      </text>
      <line x1={PAD_LEFT} x2={WIDTH - PAD_RIGHT} y1={top} y2={top} stroke="var(--color-border)" />
      <line x1={PAD_LEFT} x2={WIDTH - PAD_RIGHT} y1={top + ROW} y2={top + ROW} stroke="var(--color-border-strong)" />
      <text x={PAD_LEFT - 6} y={top + 4} fontSize={10} textAnchor="end" fill="var(--color-text-muted)">
        {max}
      </text>
      <text x={PAD_LEFT - 6} y={top + ROW} fontSize={10} textAnchor="end" fill="var(--color-text-muted)">
        0
      </text>
    </>
  )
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
  const shiftTop = TITLE + FLAGS
  const loopTop = shiftTop + ROW + GAP + TITLE
  const height = loopTop + ROW + 24
  const loopMax = Math.max(1, ...windows.map((w) => w.loops ?? 0))
  const yShift = (v: number) => shiftTop + ROW - (v / 100) * ROW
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
        <Axis top={shiftTop} max={100} title="Regime-shift score" titleY={TITLE - 5} />
        <line x1={PAD_LEFT} x2={WIDTH - PAD_RIGHT} y1={yShift(50)} y2={yShift(50)} stroke="var(--color-border)" strokeDasharray="2 3" />
        <text x={PAD_LEFT - 6} y={yShift(50) + 3} fontSize={10} textAnchor="end" fill="var(--color-text-muted)">50</text>
        <path d={brokenPath(windows.map((w) => w.shift), x, yShift)} fill="none" stroke={SHIFT_COLOR} strokeWidth={1.5} data-testid="shift-path" />

        {/* the flagged windows, in their own strip above the score */}
        {windows.map((w, i) =>
          w.flagged ? (
            <path
              key={`flag-${w.window_id}`}
              data-testid="shift-flag"
              d={`M ${(x(i) - 3.5).toFixed(1)} ${TITLE + 2} h 7 l -3.5 7 z`}
              fill={FLAG_COLOR}
            />
          ) : null,
        )}

        {/* row 2: the loops born by ε in each window */}
        <Axis top={loopTop} max={loopMax} title="Loops (H1) born by ε" titleY={loopTop - 5} />
        <path d={brokenPath(windows.map((w) => w.loops), x, yLoops)} fill="none" stroke={LOOP_COLOR} strokeWidth={1.5} data-testid="loops-path" />

        {at >= 0 && (
          <line
            x1={x(at)}
            x2={x(at)}
            y1={TITLE}
            y2={loopTop + ROW}
            stroke="var(--color-text-muted)"
            strokeDasharray="3 3"
            data-testid="shift-selected"
          />
        )}

        {/* hover and click targets, one full-height column per window */}
        {windows.map((w, i) => (
          <rect
            key={w.window_id}
            x={x(i) - step / 2}
            y={TITLE}
            width={step}
            height={loopTop + ROW - TITLE}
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
