# ADR 10: Scope cut

Status: Accepted. Date: 2026-12-02. Owner: Lane C. Consumers: all lanes (the demo and the report), and Lane B as owner of the frontend's shared files.

## Context

Iteration 2 delivers real trading, simulation and TDA results. The prototype also has pages for features with no service behind them yet. Building news ingestion and dashboard projections now would add load, and would take time from proving the features that are being delivered.

## Decision

News ingestion and dashboard projections move to Iteration 3. The reasons are load, and evidence over breadth. These six pages stay on mock data in Iteration 2. Every value they show is fixed in the frontend or calculated there from fixed values:

| Page | Route | What it shows | Says it is mock data |
|---|---|---|---|
| Risk Overview | `/risk/overview` | Fixed portfolio figures. Once a module has been run in the demo, also its fixed score and metrics, including a TDA score of 84. With two or more, also a comparison | No |
| Composite (Risk Hub) | `/risk/composite` | Once a module has been run, a weighted average of the fixed scores, with drivers and an interpretation | No |
| Stress Testing | `/risk/stress-testing` | Five scenarios and a timed progress display. Every scenario gives the same fixed loss, VaR, CVaR, recovery time and contributions | No |
| Attribution | `/risk/attribution` | Once a module has been run, drivers calculated from the fixed scores. After a stress test, also the fixed loss contributions | No |
| Explanations | `/risk/explanations` | Once a module has been run, fixed text for each one, and drivers calculated from the fixed scores | Yes, once a module has been run: "illustrative narrative text generated from the demo scenario" |
| News Extraction | `/ml/news-extraction` | Five fixed headlines with their source, sentiment and entities | Yes: "static mock output rather than a live extraction pipeline" |

Risk Overview is not connected to the real TDA score in Iteration 2.

## Consequences

- **Known limit: missing labels.** Each of the six pages should say that its data is mock, but only Explanations and News Extraction do. The other four can be mistaken for real results. Labels for them would be a separate change, approved by Lane B.
- **Known limit: two TDA scores.** Once the TDA Analysis page uses stored results (C15), it can show a different score from the fixed 84 on Risk Overview. Only the TDA Analysis page's score is real. The demo and the report must say so.
- The TDA Analysis page also uses mock data until C15, and says so on its last stage. It is not part of this cut.
- A check of where every routed page gets its data, on 2026-12-01 (`lane/c-quant` at `f1add5c`) found eight more pages that show mock or placeholder values. None of them says so. They are listed to make the record complete. Apart from the dashboard projections moved above, this record makes no decision about them:

| Page | Route | What it shows today |
|---|---|---|
| Dashboard | `/dashboard` | A fixed portfolio and run, generated equity and drawdown curves, and risk scores and alerts based on the fixed module scores |
| Alerts | `/alerts` | Alerts based on the fixed module scores, and a fixed alert history |
| Reports | `/reports` | Six fixed report descriptions. Print, Share and Export PDF only show a message |
| ML Models | `/ml/models` | Four fixed models with their accuracy and training dates |
| Predictions | `/ml/predictions` | A timed progress display, then a fixed forecast |
| Features | `/ml/features` | Fixed feature importance and descriptions |
| Settings | `/settings` | Fixed values on every tab except Security. Save Changes on those tabs only shows a message. The Security tab is real: it changes the user's password |
| Architecture | `/architecture` | A conceptual diagram with fixed service activity, such as "1,204 requests / min" |

- Outside the pages, the System Activity panel shows a fixed event list, labelled "Illustrative event stream". The top bar's alert information comes from the same mock alerts as the Alerts page.

**Amendment (Lane C), 2026-12-08.** Risk Overview and Composite (Risk Hub) are connected to the real TDA result (C-FR-24, DL-055). When the TDA Analysis page reaches its signal stage, it publishes the result for the window it shows: the regime-shift score at the chosen ε, the latest window flagged up to that one, ε, and whether ε is exploratory. The TDA card on Risk Overview, the composite weighting and breakdown, the TDA alert, and the Dashboard's breakdown use that result in place of the fixed 84, which is no longer shown. If the window has no score, the card gives the reason, and the composite leaves TDA out and says so. This resolves the "two TDA scores" limit. Stress Testing and ML Prediction keep their fixed scores, so the composite combines one real score with fixed ones, and Risk Overview and Composite still do not label those two as mock. The change touches files Lane B owns: the risk module registry, the composite and alert builders, the two risk hooks, Risk Overview, Composite, Dashboard and the shared types.

**Amendment (Lane C), 2026-12-08, second.** The published TDA result also includes the following, so the risk pages can say what the score means:

- the analysis it came from (names and dates) and its completion time;
- the number of windows flagged up to the one shown;
- the loops (H1) born by ε in that window and in the window before it;
- the landscape distance and its flag threshold.

On Risk Overview, the TDA card shows the loops before and now, ε, the window and the analysis. It explains the score by the change in the loops (H1), against the flag threshold. The composite interpretation and the TDA alert each add one sentence, built from the same result, saying whether a regime shift is flagged and which window it ends in. The alert's time is the analysis's completion time. Stress Testing and ML Prediction are unchanged.
