import type { ArtifactKind } from '../../services/api/risk'

// Query keys of the risk service, in the shape every service uses: [service, resource, ...params].
// Details sit under the list prefix, so invalidating analyses() refreshes everything.
export const riskKeys = {
  all: () => ['risk'] as const,
  analyses: () => [...riskKeys.all(), 'analyses'] as const,
  analysis: (id: string) => [...riskKeys.analyses(), id] as const,
  windows: (id: string) => [...riskKeys.analysis(id), 'windows'] as const,
  artifact: (id: string, wid: string, kind: ArtifactKind) => [...riskKeys.analysis(id), 'artifact', wid, kind] as const,
  complex: (id: string, wid: string, scale: number) => [...riskKeys.analysis(id), 'complex', wid, scale] as const,
  signal: (id: string, scale: number | null) => [...riskKeys.analysis(id), 'signal', scale ?? 'default'] as const,
  landscapeAt: (id: string, wid: string, scale: number) => [...riskKeys.analysis(id), 'landscape-at', wid, scale] as const,
  scores: (id: string) => [...riskKeys.analysis(id), 'scores'] as const,
  transitions: (id: string) => [...riskKeys.analysis(id), 'transitions'] as const,
}
