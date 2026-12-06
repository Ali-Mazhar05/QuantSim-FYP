#!/usr/bin/env bash
# Checks where .claude/skills/quantsim-git-flow/scripts/pr.sh sends each kind of branch
# (A-FR-21), with its --dry-run mode: no GitHub, no network.
#   usage: pr-routing-check.sh
source "$(dirname "$0")/lib.sh"

pr="$REPO_ROOT/.claude/skills/quantsim-git-flow/scripts/pr.sh"
failures=0

expect() {
  local want=$1; shift
  local got
  got="$(bash "$pr" --dry-run "$@" 2>&1)" || got="FAILED: $got"
  if [[ "$got" == "$want" ]]; then
    log "ok    pr.sh $* -> $got"
  else
    log "FAIL  pr.sh $*: wanted '$want', got '$got'"
    failures=$((failures + 1))
  fi
}

refuses() {
  if bash "$pr" --dry-run "$@" >/dev/null 2>&1; then
    log "FAIL  pr.sh $* was accepted"
    failures=$((failures + 1))
  else
    log "ok    pr.sh $* is refused"
  fi
}

expect "feature/a-paced lane/a-trading --merge --delete-branch" --head feature/a-paced
expect "bugfix/b-replay lane/b-simulation --merge --delete-branch" --head bugfix/b-replay
expect "feature/c-tda lane/c-quant --merge --delete-branch" --head feature/c-tda
expect "feature/k-kit develop --merge --delete-branch" --head feature/k-kit
expect "hotfix/login main --merge --delete-branch" --head hotfix/login
expect "feature/a-kit develop --merge --delete-branch" --head feature/a-kit --base develop
expect "lane/a-trading develop --merge" lane a
expect "lane/b-simulation develop --merge" lane b
expect "lane/c-quant develop --merge" lane c
expect "develop test --merge" promote develop test
expect "test acceptance --merge" promote test acceptance
expect "acceptance main --merge" promote acceptance main
expect "main develop --merge" promote main develop

refuses --head develop
refuses --head main
refuses --head feature/a-x --base main
refuses lane d
refuses promote develop main
refuses promote test develop

(( failures == 0 )) || die "pr.sh routes $failures case(s) wrongly"
log "pr.sh routes every branch kind to its base"
