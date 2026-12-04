// The loading, error and 403 states of the TDA page (C-NFR-15), with the same markup as the
// trading pages' (pages/trading/tradingShared.tsx), copied so page folders stay independent.

import { Lock, RotateCw } from 'lucide-react'
import Button from '../../components/forms/Button'
import EmptyState from '../../components/status/EmptyState'
import type { ClassifiedError } from '../../hooks/apiError'

export function Loading({ what }: { what: string }) {
  return (
    <p className="text-sm text-[var(--color-text-muted)]" data-testid="loading">
      Loading {what}…
    </p>
  )
}

export function ErrorNotice({ message }: { message: string }) {
  return (
    <p role="alert" className="text-sm text-[var(--color-risk-severe)]">
      {message}
    </p>
  )
}

export function Forbidden({ message }: { message: string }) {
  return (
    <div data-testid="forbidden">
      <EmptyState icon={Lock} title="Your role cannot open this" description={message} />
    </div>
  )
}

/** A failed read: the 403 state (never a retry), or the message with a retry button. */
export function Failure({ error, onRetry }: { error: ClassifiedError; onRetry: () => void }) {
  if (error.kind === 'forbidden') return <Forbidden message={error.message} />
  return (
    <div className="flex flex-wrap items-center gap-3">
      <ErrorNotice message={error.message} />
      <Button variant="secondary" size="sm" icon={RotateCw} onClick={onRetry}>
        Retry
      </Button>
    </div>
  )
}
