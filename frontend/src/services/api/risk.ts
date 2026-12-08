// Risk service calls on the generated types: TDA analyses, their windows, each window's stored
// artifacts, the scores and the regime transitions. Every number is a stored row; the page only
// converts some of them for display.

import type { RiskComponents } from '../generated'
import { apiGet, apiPost, type RequestOptions } from './typed'

type Schemas = RiskComponents['schemas']
export type Analysis = Schemas['AnalysisOut']
export type AnalysisCreate = Schemas['AnalysisCreate']
export type AnalysisAccepted = Schemas['AnalysisAccepted']
export type TdaWindow = Schemas['WindowOut']
export type Distance = Schemas['DistanceOut']
export type Diagram = Schemas['DiagramOut']
export type Betti = Schemas['BettiOut']
export type Landscape = Schemas['LandscapeOut']
export type Complex = Schemas['ComplexOut']
export type Signal = Schemas['SignalOut']
export type WindowSignal = Schemas['WindowSignalOut']
export type Score = Schemas['ScoreOut']
export type Transition = Schemas['TransitionOut']
export type AnalysisStatus = Analysis['status']

/** The artifacts stored for every analysed window, by the name of their route. */
export interface Artifacts {
  distance: Distance
  diagram: Diagram
  betti: Betti
  landscape: Landscape
}
export type ArtifactKind = keyof Artifacts

const BASE = '/api/risk/tda'
/** The largest page each list allows: 200 analyses, 1000 windows (a 40-name analysis has ~570). */
export const ANALYSES_PAGE = 200
export const WINDOWS_PAGE = 1000

/** Every page of a list, following `next_cursor` (a bound stops a cursor that never ends). */
async function allPages<T>(
  read: (cursor: string | undefined) => Promise<{ items: T[]; next_cursor: string | null }>,
): Promise<T[]> {
  const items: T[] = []
  let cursor: string | undefined
  for (let page = 0; page < 50; page += 1) {
    const answer = await read(cursor)
    items.push(...answer.items)
    if (!answer.next_cursor) break
    cursor = answer.next_cursor
  }
  return items
}

const keyed = (key?: string) => (key ? { headers: { 'Idempotency-Key': key } } : undefined)

/** The newest analyses first, one page: enough for the picker (older ones stay in the API). */
export async function listAnalyses(options: RequestOptions = {}): Promise<Analysis[]> {
  const page = await apiGet(`${BASE}/analyses`, { query: { limit: ANALYSES_PAGE }, ...options })
  return page.items
}

export const getAnalysis = (id: string, options: RequestOptions = {}): Promise<Analysis> =>
  apiGet(`${BASE}/analyses/{analysis_id}`, { path: { analysis_id: id }, ...options })

/** Every window of an analysis in order, following `next_cursor` until it is null. */
export function listWindows(id: string, options: RequestOptions = {}): Promise<TdaWindow[]> {
  return allPages((cursor) =>
    apiGet(`${BASE}/analyses/{analysis_id}/windows`, {
      path: { analysis_id: id },
      query: { limit: WINDOWS_PAGE, cursor },
      ...options,
    }),
  )
}

/** One stored artifact of one window. A skipped window has none: the service answers 409. */
export function getArtifact<K extends ArtifactKind>(
  id: string,
  windowId: string,
  kind: K,
  options: RequestOptions = {},
): Promise<Artifacts[K]> {
  const path = { analysis_id: id, window_id: windowId }
  const calls: { [P in ArtifactKind]: () => Promise<Artifacts[P]> } = {
    distance: () => apiGet(`${BASE}/analyses/{analysis_id}/windows/{window_id}/distance`, { path, ...options }),
    diagram: () => apiGet(`${BASE}/analyses/{analysis_id}/windows/{window_id}/diagram`, { path, ...options }),
    betti: () => apiGet(`${BASE}/analyses/{analysis_id}/windows/{window_id}/betti`, { path, ...options }),
    landscape: () => apiGet(`${BASE}/analyses/{analysis_id}/windows/{window_id}/landscape`, { path, ...options }),
  }
  return calls[kind]() as Promise<Artifacts[K]>
}

/**
 * A window's Vietoris-Rips complex at the scale ε: its edges, triangles, components and the loops
 * alive there, each with one cycle of assets. The one read the service computes, from the stored
 * distance matrix; 422 for a scale outside [0, 2], 409 for a skipped window.
 */
export const getComplex = (id: string, windowId: string, scale: number, options: RequestOptions = {}): Promise<Complex> =>
  apiGet(`${BASE}/analyses/{analysis_id}/windows/{window_id}/complex`, {
    path: { analysis_id: id, window_id: windowId },
    query: { scale },
    ...options,
  })

/**
 * Every window's complexity, regime-shift score and flag at the scale ε, from the stored
 * diagrams cut at ε (ADR 07 D11). Without a scale the service uses the analysis's default ε and
 * says which it is (`default_scale`).
 */
export const getSignal = (id: string, scale: number | null, options: RequestOptions = {}): Promise<Signal> =>
  apiGet(`${BASE}/analyses/{analysis_id}/signal`, {
    path: { analysis_id: id },
    query: scale === null ? {} : { scale },
    ...options,
  })

/** A window's landscape of its diagram cut at ε (the stored one when ε is 2). */
export const getLandscapeAt = (id: string, windowId: string, scale: number, options: RequestOptions = {}): Promise<Landscape> =>
  apiGet(`${BASE}/analyses/{analysis_id}/windows/{window_id}/landscape`, {
    path: { analysis_id: id, window_id: windowId },
    query: { scale },
    ...options,
  })

export const getScores = (id: string, options: RequestOptions = {}): Promise<Score[]> =>
  apiGet(`${BASE}/analyses/{analysis_id}/scores`, { path: { analysis_id: id }, ...options })

export const getTransitions = (id: string, options: RequestOptions = {}): Promise<Transition[]> =>
  apiGet(`${BASE}/analyses/{analysis_id}/transitions`, { path: { analysis_id: id }, ...options })

/** Start an analysis. The same key returns the first answer, so a double click starts one. */
export const startAnalysis = (body: AnalysisCreate, idempotencyKey?: string): Promise<AnalysisAccepted> =>
  apiPost(`${BASE}/analyses`, body, keyed(idempotencyKey))

/** Where an analysis ends: nothing more will change, so polling stops. */
export const isFinished = (status: AnalysisStatus): boolean => status === 'succeeded' || status === 'failed'
