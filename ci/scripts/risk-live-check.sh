#!/usr/bin/env bash
# Live check of the risk service's TDA API on a deployed environment: through the gateway
# it checks the role rules, runs a small analysis of 8 names over the last 18 months, checks
# its artifacts and scores, and times artifact reads, score reads and submits against
# C-NFR-06 (ci/scripts/risk_live_check.py lists every step). It prints one evidence line.
# A failure fails the deploy, so the environment is not verified.
#   usage: risk-live-check.sh <env>
#
# DEV only: each run leaves 31 small analyses behind. It signs in as test.analyst, and
# checks the viewer rules as test.viewer (QS_LIVE_VIEWER_USERNAME= skips them); the
# platform's seed-test-users creates both on every DEV deploy with TEST_USERS_PASSWORD,
# which is decrypted here from deploy/secrets/<env>.enc.env (needs SOPS_AGE_KEY_FILE)
# unless QS_LIVE_PASSWORD is set, and passed on by name only, never printed.
source "$(dirname "$0")/lib.sh"

env="${1:?usage: risk-live-check.sh <env>}"
[[ "$env" == dev ]] || die "the risk live check writes analyses; it runs on DEV only, not $env"
load_env "$env"
# Same override as smoke.sh, for hosts that cannot reach host.docker.internal
SMOKE_BASE_URL="${SMOKE_BASE_URL_OVERRIDE:-${SMOKE_BASE_URL:-}}"
require_env SMOKE_BASE_URL

export QS_LIVE_BASE_URL="$SMOKE_BASE_URL"
export QS_LIVE_USERNAME="${QS_LIVE_USERNAME:-test.analyst}"
# Set but empty skips the viewer checks, as in trading-live-check.sh
export QS_LIVE_VIEWER_USERNAME="${QS_LIVE_VIEWER_USERNAME-test.viewer}"
export QS_LIVE_TIMEOUT_SECONDS="${QS_LIVE_TIMEOUT_SECONDS:-300}"
if [[ -z "${QS_LIVE_PASSWORD:-}" ]]; then
  read_secret "$env" TEST_USERS_PASSWORD QS_LIVE_PASSWORD
fi

log "risk live check on $env through $QS_LIVE_BASE_URL as $QS_LIVE_USERNAME"
# The gateway address (host.docker.internal) must resolve inside the check's container
# too; host-gateway maps it to the Docker host on Linux as Docker Desktop does
run_in_image "$UV_IMAGE" --add-host host.docker.internal:host-gateway \
  -e QS_LIVE_BASE_URL -e QS_LIVE_USERNAME -e QS_LIVE_VIEWER_USERNAME \
  -e QS_LIVE_PASSWORD -e QS_LIVE_TIMEOUT_SECONDS -- \
  python -I -B -u ci/scripts/risk_live_check.py \
  || die "risk live check failed on $env"
log "risk live check passed on $env"
