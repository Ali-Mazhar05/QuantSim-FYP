import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useEffect, useRef } from 'react'
import { useDemoStore } from '../demo/demoState'
import {
  type Analysis,
  type AnalysisCreate,
  type ArtifactKind,
  getAnalysis,
  getArtifact,
  getComplex,
  getLandscapeAt,
  getSignal,
  getScores,
  getTransitions,
  isFinished,
  listAnalyses,
  listWindows,
  startAnalysis,
} from '../services/api/risk'
import { classifyError } from './apiError'
import { riskKeys } from './keys/risk'

/** An analysis being followed is read once a second, and never once it has ended. */
export const POLL_MS = 1000
/** While an analysis runs, its windows, scores and transitions are read every 5 seconds. */
export const RUNNING_REFRESH_MS = 5000

const finished = (analysis: Analysis | undefined) => analysis !== undefined && isFinished(analysis.status)

// Every read is idle while signed out and reports a failure as a classified error (a 403 is
// `kind === 'forbidden'`), so the page shows its states the same way for each resource.
function view<T>(query: { data: T | undefined; error: unknown; isPending: boolean; refetch: () => unknown }) {
  return {
    data: query.data ?? null,
    loading: query.isPending && !query.error,
    error: query.error ? classifyError(query.error) : null,
    retry: () => void query.refetch(),
  }
}

export function useAnalyses() {
  const signedIn = useDemoStore((s) => s.authenticated)
  const query = useQuery({
    queryKey: riskKeys.analyses(),
    queryFn: ({ signal }) => listAnalyses({ signal }),
    enabled: signedIn,
  })
  return view(query)
}

/**
 * One analysis, read every second until it has succeeded or failed. When it ends, everything
 * read under it (windows, scores, transitions) is read once more, so the last windows show.
 */
export function useAnalysis(id: string | undefined) {
  const signedIn = useDemoStore((s) => s.authenticated)
  const queryClient = useQueryClient()
  const query = useQuery({
    queryKey: riskKeys.analysis(id ?? ''),
    queryFn: ({ signal }) => getAnalysis(id as string, { signal }),
    enabled: signedIn && Boolean(id),
    refetchInterval: (q) => (finished(q.state.data) || q.state.error ? false : POLL_MS),
  })
  const status = query.data?.status
  const seen = useRef<string | undefined>(undefined)
  useEffect(() => {
    const before = seen.current
    seen.current = status
    if (id && status && before && !isFinished(before as Analysis['status']) && isFinished(status)) {
      void queryClient.invalidateQueries({ queryKey: riskKeys.analysis(id) })
    }
  }, [id, status, queryClient])
  return view(query)
}

/** Every window of the analysis (pages of 1000 until `next_cursor` is null). */
export function useWindows(id: string | undefined, running: boolean) {
  const signedIn = useDemoStore((s) => s.authenticated)
  const query = useQuery({
    queryKey: riskKeys.windows(id ?? ''),
    queryFn: ({ signal }) => listWindows(id as string, { signal }),
    enabled: signedIn && Boolean(id),
    refetchInterval: running ? RUNNING_REFRESH_MS : false,
  })
  return view(query)
}

/** One stored artifact of one window; stored rows never change, so it is read once. */
export function useArtifact<K extends ArtifactKind>(
  id: string | undefined,
  windowId: string | undefined,
  kind: K,
  enabled = true,
) {
  const signedIn = useDemoStore((s) => s.authenticated)
  const query = useQuery({
    queryKey: riskKeys.artifact(id ?? '', windowId ?? '', kind),
    queryFn: ({ signal }) => getArtifact(id as string, windowId as string, kind, { signal }),
    enabled: signedIn && Boolean(id) && Boolean(windowId) && enabled,
    staleTime: Infinity,
  })
  return view(query)
}

/** The slider reads the complex this long after it stops moving, not at every step it passes. */
export const COMPLEX_DEBOUNCE_MS = 200

/**
 * One window's complex at the scale ε, computed by the service from the stored distance matrix.
 * The page passes ε once the slider has settled (COMPLEX_DEBOUNCE_MS). Until the new complex
 * arrives the last one of the same window stays drawn (never another window's: its assets may
 * differ). A complex never changes, so each is read once.
 */
export function useComplex(id: string | undefined, windowId: string | undefined, scale: number, enabled = true) {
  const signedIn = useDemoStore((s) => s.authenticated)
  const query = useQuery({
    queryKey: riskKeys.complex(id ?? '', windowId ?? '', scale),
    queryFn: ({ signal }) => getComplex(id as string, windowId as string, scale, { signal }),
    enabled: signedIn && Boolean(id) && Boolean(windowId) && enabled,
    staleTime: Infinity,
    placeholderData: (previous) => (previous?.window_id === windowId ? previous : undefined),
  })
  return view(query)
}

/**
 * Every window's scores and flag at ε (the analysis's default when `scale` is null). Read again
 * every 5 seconds while the analysis runs, as new windows are stored; once it has ended, a scale's
 * results never change. The last answer stays shown while another scale is read.
 */
export function useSignal(id: string | undefined, scale: number | null, running: boolean, enabled = true) {
  const signedIn = useDemoStore((s) => s.authenticated)
  const query = useQuery({
    queryKey: riskKeys.signal(id ?? '', scale),
    queryFn: ({ signal }) => getSignal(id as string, scale, { signal }),
    enabled: signedIn && Boolean(id) && enabled,
    staleTime: running ? 0 : Infinity,
    refetchInterval: running ? RUNNING_REFRESH_MS : false,
    placeholderData: (previous) => (previous?.analysis_id === id ? previous : undefined),
  })
  return view(query)
}

/** One window's landscape of its diagram cut at ε. It never changes, so it is read once. */
export function useLandscapeAt(id: string | undefined, windowId: string | undefined, scale: number, enabled = true) {
  const signedIn = useDemoStore((s) => s.authenticated)
  const query = useQuery({
    queryKey: riskKeys.landscapeAt(id ?? '', windowId ?? '', scale),
    queryFn: ({ signal }) => getLandscapeAt(id as string, windowId as string, scale, { signal }),
    enabled: signedIn && Boolean(id) && Boolean(windowId) && enabled,
    staleTime: Infinity,
    placeholderData: (previous) => (previous?.window_id === windowId ? previous : undefined),
  })
  return view(query)
}

export function useScores(id: string | undefined, running: boolean) {
  const signedIn = useDemoStore((s) => s.authenticated)
  const query = useQuery({
    queryKey: riskKeys.scores(id ?? ''),
    queryFn: ({ signal }) => getScores(id as string, { signal }),
    enabled: signedIn && Boolean(id),
    refetchInterval: running ? RUNNING_REFRESH_MS : false,
  })
  return view(query)
}

export function useTransitions(id: string | undefined, running: boolean) {
  const signedIn = useDemoStore((s) => s.authenticated)
  const query = useQuery({
    queryKey: riskKeys.transitions(id ?? ''),
    queryFn: ({ signal }) => getTransitions(id as string, { signal }),
    enabled: signedIn && Boolean(id),
    refetchInterval: running ? RUNNING_REFRESH_MS : false,
  })
  return view(query)
}

/** Start an analysis. The key makes a double click return the same analysis, not a second one. */
export function useStartAnalysis() {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: ({ body, key }: { body: AnalysisCreate; key: string }) => startAnalysis(body, key),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: riskKeys.analyses() }),
  })
}
