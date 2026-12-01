#!/usr/bin/env bash
#
# ci-wait.sh — wait for a PR's checks and exit with their status (PLANNING/WORKFLOW.md §6.3).
#
#   scripts/ci-wait.sh <pr-number>    exit 0 when every check passed; 1 when one failed or the wait
#                                     could not be done; one line of output either way
#
# Uses `gh pr checks --watch --fail-fast` where gh has it; on an older gh, `gh run watch
# --exit-status` for every run of the PR's head commit. Checks take a moment to appear after a push:
# while the repo has workflows and GitHub reports none yet, it retries for up to a minute. A repo
# with no workflows (kit.config CI=none) has nobody else to ask, so the planning checker runs here, on
# this checkout, which must be at the PR's head with PLANNING/ committed: green means it is clean, and
# nothing more (the lane's own tests are the session's to run and report). Read this script's exit
# status; never pipe it (`| tail` under `set -e` once hid a red run and a merge went ahead).
set -uo pipefail

n="${1:?usage: ci-wait.sh <pr-number>}"
root="$(cd "$(dirname "$0")/.." && pwd)"
# MODE=overlay: this script lives in the private repo; the PR belongs to the checkout it is run from.
if [[ "project" == overlay ]]; then root="$(git rev-parse --show-toplevel 2>/dev/null || pwd)"; fi
has_workflows=0; [[ -d "$root/.github/workflows" ]] && has_workflows=1
st=1

no_ci() {   # the repo has no workflows: the checker on this checkout, at PR #$n's head, is the gate
  local head want checker="$root/PLANNING/check_planning.py"
  want="$(cd "$root" && gh pr view "$n" --json headRefOid -q .headRefOid 2>/dev/null)" || { echo "ci-wait: cannot read PR #$n"; exit 1; }
  if [[ "project" == overlay || ! -f "$checker" ]]; then
    echo "ci-wait: PR #$n: the repo has no workflows and no checker here: nothing was checked, green"; exit 0
  fi
  head="$(git -C "$root" rev-parse HEAD)"
  [[ "$head" == "$want" ]] || { echo "ci-wait: this checkout is at ${head:0:10}, PR #$n at ${want:0:10}: push, or run this from the PR's worktree"; exit 1; }
  # __pycache__ is left out: running queue.py or the checker's tests makes it, the checker never reads
  # it, and a project that does not ignore it would be red for nothing
  if [[ ! -L "$root/PLANNING" && -n "$(git -C "$root" status --porcelain -uall -- PLANNING ':(exclude,glob)**/__pycache__/**')" ]]; then
    echo "ci-wait: uncommitted changes under PLANNING/: the checker would read them instead of PR #$n"; exit 1
  fi
  if out="$("${PYTHON:-python3}" "$checker" 2>&1)"; then
    echo "ci-wait: PR #$n: the repo has no workflows; the planning checker is clean at ${head:0:10}: green"; exit 0
  fi
  printf '%s\n' "$out"; echo "ci-wait: PR #$n: the repo has no workflows and the planning checker reports errors: RED"; exit 1
}

if gh pr checks --help 2>/dev/null | grep -q -- '--watch'; then
  out=""
  for _ in 1 2 3 4 5 6 7 8 9 10 11 12; do
    out="$(gh pr checks "$n" 2>&1 || true)"
    if grep -qi 'no checks reported' <<<"$out"; then
      [[ $has_workflows -eq 1 ]] || no_ci
      sleep 5; continue
    fi
    break
  done
  if grep -qi 'no checks reported' <<<"$out"; then echo "ci-wait: PR #$n: no checks reported after a minute"; exit 1; fi
  gh pr checks "$n" --watch --fail-fast >/dev/null 2>&1; st=$?
else
  sha="$(gh pr view "$n" --json headRefOid -q .headRefOid 2>/dev/null)" || { echo "ci-wait: cannot read PR #$n"; exit 1; }
  ids=""
  for _ in 1 2 3 4 5 6 7 8 9 10 11 12; do
    ids="$(gh api "repos/{owner}/{repo}/actions/runs?head_sha=$sha" -q '.workflow_runs[].id' 2>/dev/null || true)"
    [[ -n "$ids" || $has_workflows -eq 0 ]] && break
    sleep 5
  done
  if [[ -z "$ids" ]]; then
    [[ $has_workflows -eq 1 ]] && { echo "ci-wait: no runs for ${sha:0:10} after a minute"; exit 1; }
    no_ci
  fi
  st=0
  for id in $ids; do gh run watch "$id" --exit-status >/dev/null 2>&1 || st=1; done
fi

if [[ $st -eq 0 ]]; then echo "ci-wait: PR #$n checks green"; else echo "ci-wait: PR #$n checks RED (exit $st)"; fi
exit "$st"
