#!/usr/bin/env bash
# Opens the right pull request for the QuantSim flow and prints how to merge it.
#
#   pr.sh                         current feature/, bugfix/ or hotfix/ branch into its target
#   pr.sh --title "<one line>"    same, with an explicit title (default: first commit)
#   pr.sh --base <branch>         same, into <branch> (e.g. develop for a lane's kit or CI task)
#   pr.sh lane <a|b|c>            weekly lane PR: lane/<lane> into develop
#   pr.sh promote <from> <to>     promotion: develop test | test acceptance |
#                                 acceptance main | main develop (after a hotfix)
#   pr.sh --dry-run [--head <branch>] [any of the above]
#                                 print "<head> <base> <merge method>" and stop, without
#                                 GitHub (ci/scripts/pr-routing-check.sh tests the routing)
#
# Task branches go to their lane: feature/a-* and bugfix/a-* into lane/a-trading,
# b-* into lane/b-simulation, c-* into lane/c-quant. Every other feature/ or bugfix/
# branch (contracts and kit, feature/k-*) goes to develop.
#
# Prints the URL of an existing open PR instead of opening a duplicate.
set -euo pipefail

repo="Ali-Mazhar05/QuantSim-FYP"
fail() { echo "PR FAIL: $*" >&2; exit 1; }

dry_run=0
head_override=""
while [[ "${1:-}" == "--dry-run" || "${1:-}" == "--head" ]]; do
  if [[ "$1" == "--dry-run" ]]; then dry_run=1; shift
  else head_override="${2:?--head needs a branch}"; shift 2; fi
done
[[ -z "$head_override" || $dry_run -eq 1 ]] || fail "--head is only for --dry-run"

if (( ! dry_run )); then
  command -v gh >/dev/null || fail "GitHub CLI (gh) is not installed"
  gh api "repos/$repo" --silent 2>/dev/null \
    || fail "cannot reach $repo; run gh auth status (active account must have access)"
fi

lane_branch() {
  case "$1" in
    a) echo "lane/a-trading" ;;
    b) echo "lane/b-simulation" ;;
    c) echo "lane/c-quant" ;;
    *) return 1 ;;
  esac
}

title=""
base_override=""
if [[ "${1:-}" == "lane" ]]; then
  lane="${2:?usage: pr.sh lane <a|b|c>}"
  head="$(lane_branch "$lane")" || fail "unknown lane '$lane' (use a, b or c)"
  base="develop"; method="--merge"
  sha="$(git rev-parse --short "origin/$head" 2>/dev/null || echo unknown)"
  title="addition to lane $lane: weekly lane merge"
  body="Weekly lane PR: \`$head\` at \`$sha\` into \`develop\`.

Merge only when the Jenkins check is green and a member of another lane has approved it.
Merge with **Create a merge commit**."
  needs="Jenkins check and a review from another lane"
elif [[ "${1:-}" == "promote" ]]; then
  from="${2:?usage: pr.sh promote <from> <to>}"
  to="${3:?usage: pr.sh promote <from> <to>}"
  case "$from>$to" in
    "develop>test")       needs="Jenkins check and quantsim/dev-verified" ;;
    "test>acceptance")    needs="Jenkins check and quantsim/test-verified" ;;
    "acceptance>main")    needs="Jenkins check and quantsim/acceptance-signoff" ;;
    "main>develop")       needs="Jenkins check (brings a hotfix back into develop)" ;;
    *) fail "not a promotion: $from -> $to (allowed: develop>test, test>acceptance, acceptance>main, main>develop)" ;;
  esac
  head="$from"; base="$to"; method="--merge"
  sha="$(git rev-parse --short "origin/$from" 2>/dev/null || echo unknown)"
  [[ "$to" == "develop" ]] && verb="Bring" || verb="Promote"
  title="$verb $from into $to"
  body="$verb \`$from\` at \`$sha\` into \`$to\`.

Merge only when these are green on this PR: $needs.
Merge with **Create a merge commit** so the built images carry through unchanged."
else
  while (( $# )); do
    case "$1" in
      --title) title="${2:?--title needs a value}"; shift 2 ;;
      --base)  base_override="${2:?--base needs a branch}"; shift 2 ;;
      *) fail "unknown argument: $1" ;;
    esac
  done
  head="${head_override:-$(git branch --show-current)}"
  case "$head" in
    feature/[abc]-*|bugfix/[abc]-*)
      lane="${head#*/}"; lane="${lane%%-*}"
      base="$(lane_branch "$lane")"; method="--merge --delete-branch" ;;
    feature/*|bugfix/*) base="develop"; method="--merge --delete-branch" ;;
    hotfix/*)           base="main";    method="--merge --delete-branch" ;;
    *) fail "run from a feature/, bugfix/ or hotfix/ branch, or use: pr.sh lane <a|b|c> | pr.sh promote <from> <to>" ;;
  esac
  if [[ -n "$base_override" ]]; then
    case "$base_override" in
      develop|lane/a-trading|lane/b-simulation|lane/c-quant) base="$base_override" ;;
      *) fail "--base must be develop or a lane branch, got $base_override" ;;
    esac
  fi
  if (( dry_run )); then echo "$head $base $method"; exit 0; fi
  # Ask the GitHub API (retried: home connections drop git traffic now and then)
  remote_sha=""
  for _ in 1 2 3; do
    remote_sha="$(gh api "repos/$repo/branches/$head" --jq .commit.sha 2>/dev/null)" && break
    sleep 3
  done
  [[ -n "$remote_sha" ]] \
    || fail "$head is not on GitHub yet; run preflight.sh, then git push -u origin $head"
  [[ "$(git rev-parse HEAD)" == "$remote_sha" ]] \
    || fail "local $head differs from GitHub; push your latest commits first"
  fork="$(git merge-base "origin/$base" HEAD)"
  [[ -n "$title" ]] || title="$(git log --reverse --format=%s "$fork..HEAD" | head -1)"
  commits="$(git log --reverse --format='- %s' "$fork..HEAD")"
  body="Commits:
$commits

Preflight passed locally."
  needs="Jenkins check"
fi

if (( dry_run )); then echo "$head $base $method"; exit 0; fi
existing="$(gh pr list --repo "$repo" --head "$head" --base "$base" --state open --json url --jq '.[0].url')"
if [[ -n "$existing" ]]; then
  url="$existing"
  echo "already open: $url"
else
  url="$(gh pr create --repo "$repo" --head "$head" --base "$base" --title "$title" --body "$body")"
  echo "opened: $url"
fi

number="${url##*/}"
cat <<EOF

next:
  gh pr checks $number --repo $repo --watch      wait for: $needs
  gh pr merge $number --repo $repo $method$( [[ "$base" != "develop" || "$head" == main ]] && echo "      only after the user approves" )
EOF
