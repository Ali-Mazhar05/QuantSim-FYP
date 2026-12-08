# ADR 06: Prototype UI additions only

Status: Accepted. Date: 2026-11-17. Owner: Lane B.

## Context

The prototype pages are already approved as the product's look. Iteration 2 wires them to real services. Redesigning them would cost time and would re-open an approved layout.

## Decision

- Router, navigation and layout stay as they are. Lane B changes pages only by adding: a strategy-type select, an interval selector (daily, weekly, monthly, yearly) with a date range, and replay controls (play, pause, 1x/5x/20x, seek), and the run size on Configure (paths, time steps with horizon shortcuts, an optional seed; DL-045). No other layout change.
- Every Lane B page shows loading, empty, error and 403 states, never conveys status by colour alone, and has stable test ids for the end-to-end tests.
- Other lanes add their routes and navigation entries by small pull requests straight to `develop`, reviewed by Lane B within a day.
- The replay clock lives on the server: a session stores an anchor session index, the server time of that anchor, the speed (1, 5 or 20) and the state. Position is computed on read as `min(anchor_index + floor(elapsed_seconds x speed), last_index)` while playing, so a reload resumes at the server position and no background task is needed. Pause, speed change and seek each write a new anchor.
- Regime switching stays visible as an Extended item on the Models page.

## Consequences

- The Replay page can poll the session; a live stream is optional and cut-able.
- Controls are disabled with a readable explanation for roles that lack the capability.

**Amendment (Lane C), 2026-12-02.** On the TDA Analysis page only, Lane C may add an analysis picker, a window picker, a start form and a threshold slider on stage 4. They let users choose which stored analysis and window to view, start an analysis and explore the Vietoris–Rips threshold. All four use the prototype's existing styles, and the rest of the page layout stays as it is.

**Amendment (Lane C), 2026-12-08.** The stage 4 threshold slider becomes the filtration scale ε, shown on stages 4, 5 and 6 (complex, persistent homology, landscape) and shared by them, with a button that returns it to the window's default. Inside those panels Lane C may add: the complex the risk service computes at ε, with filled triangles and the loops alive there traced and listed (stages 4 and 5); a marker at ε on the persistence diagram, the Betti curves and the landscape; and the landscape's λ1 to λ5 read at ε (C-FR-23, DL-054). They use the prototype's existing styles, and the page layout stays as it is.

**Amendment (Lane C), 2026-12-08, second.** The scale ε becomes one value for the whole analysis instead of one per window. It starts at the analysis default and is kept in the demo store, so the risk pages read the same value. The slider is shown on stages 4 to 7, with a button that returns it to the analysis default and one that sets it to 2. A note marks any other ε as exploratory. Within the existing panels, Lane C may also show the persistence diagram cut at ε, with live features ringed and features born after ε faded, and a line counting the loops reached. The landscape and its norms are now computed at ε, with a message when the landscape is flat; the λ readout at ε is removed. On stage 7, the regime-shift score replaces the stored score as the headline, and the complexity score is shown beneath it with its level inverted. The flag sentence and the timeline use the signal at ε, and the window picker marks flagged windows (C-FR-24, DL-055). These additions use the prototype's existing styles, and the page layout does not change.

**Amendment (Lane C), 2026-12-08, third.** Inside the existing panels of the TDA Analysis page, Lane C may also add the following (C-FR-24):

- On stage 5, a table of the window's loops (H1). Each row gives the loop's birth, the scale at which it is filled in, and its state at ε. Each row also has a button that draws the complex at that loop's birth, while ε stays as it is for the analysis.
- On stage 5, when a window has no loop, a message that says so, with a button that goes to the nearest window that has loops at ε.
- On stage 7, one "what changed" line: the loops born by ε and their total persistence in the previous window and in this one.
- On stage 7, a chart of every window at ε, in two rows on one time axis: the regime-shift score and the loops born by ε. Flagged windows are marked, and clicking a window selects it.
- On stage 7, a button that goes to the window flagged last.

These additions use the prototype's existing styles, and the page layout does not change. The page's text stays at the prototype's level: a short label or one line per element, with longer explanations kept in the Explain buttons and in tooltips.
