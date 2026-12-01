#!/usr/bin/env bash
#
# planning-repo.sh — the planning files live in their own private repo (epifanio/metviz-memory;
# PLANNING/WORKFLOW.md §12 Q12), cloned at ~/dev/metviz-memory and linked into this checkout and its
# worktrees as PLANNING/ (a symlink, git-ignored here), so that everyone who plans can write without
# merge rights on the project. Every path, script, hook and skill reads PLANNING/ as before.
#
#   scripts/planning-repo.sh init <git-url>   # first time on a machine: clone, link PLANNING/ in the main
#                                             # checkout (and in this worktree, when run from one)
#   scripts/planning-repo.sh link [<dir>]     # link PLANNING/ in a worktree (scripts/session.sh start and the
#                                             # session-start hook do it by themselves)
#   scripts/planning-repo.sh status           # the clone, the link, changes, ahead/behind
#
# Edits to PLANNING/ are commits in the clone, checked by python3 PLANNING/check_planning.py, pulled with
# rebase and pushed to its main (scripts/session.sh claim|close do it); its CI runs the checker on every
# push. ENV: PLANNING_CLONE [~/dev/metviz-memory].
set -euo pipefail

REPO="$(cd "$(dirname "$0")/.." && pwd)"
main_checkout() {
  local c
  c="$(git -C "$1" rev-parse --path-format=absolute --git-common-dir 2>/dev/null)" || { printf '%s' "$1"; return; }
  if [[ "$(basename "$c")" == .git ]]; then dirname "$c"; else printf '%s' "$1"; fi
}
PLANNING_CLONE="${PLANNING_CLONE:-$HOME/dev/metviz-memory}"

link_in() {   # $1: a checkout or worktree
  local d="$1"
  if [[ -L "$d/PLANNING" ]]; then
    [[ "$(readlink "$d/PLANNING")" == "$PLANNING_CLONE/PLANNING" ]] \
      && echo ">> linked: $d/PLANNING -> $PLANNING_CLONE/PLANNING" \
      || { echo "!! $d/PLANNING links elsewhere ($(readlink "$d/PLANNING")): fix by hand" >&2; return 1; }
  elif [[ -e "$d/PLANNING" ]]; then
    echo "!! $d/PLANNING exists and is not a link: the planning files live in $PLANNING_CLONE (Q12); move or remove it" >&2
    return 1
  else
    ln -s "$PLANNING_CLONE/PLANNING" "$d/PLANNING"; echo ">> linked $d/PLANNING -> $PLANNING_CLONE/PLANNING"
  fi
}

cmd="${1:-}"; shift || true
case "$cmd" in
  init)
    url="${1:?usage: planning-repo.sh init <git-url>}"
    if [[ -d "$PLANNING_CLONE/.git" ]]; then echo ">> clone exists: $PLANNING_CLONE"
    else mkdir -p "$(dirname "$PLANNING_CLONE")"; git clone -q "$url" "$PLANNING_CLONE"; echo ">> cloned $url -> $PLANNING_CLONE"; fi
    [[ -d "$PLANNING_CLONE/PLANNING" ]] || { echo "!! $PLANNING_CLONE has no PLANNING/ directory: is it the planning repo?" >&2; exit 1; }
    main="$(main_checkout "$REPO")"
    link_in "$main"
    [[ "$REPO" == "$main" ]] || link_in "$REPO"
    "$0" status
    ;;
  link)
    d="${1:-$REPO}"
    [[ -d "$PLANNING_CLONE/PLANNING" ]] || { echo "!! no clone at $PLANNING_CLONE: $0 init <git-url>" >&2; exit 1; }
    link_in "$d"
    ;;
  status)
    echo "clone:   $PLANNING_CLONE"
    main="$(main_checkout "$REPO")"
    echo "link:    $main/PLANNING -> $(readlink "$main/PLANNING" 2>/dev/null || echo '(not a link)')"
    [[ -d "$PLANNING_CLONE/.git" ]] || { echo "(no clone yet: $0 init <git-url>)"; exit 0; }
    git -C "$PLANNING_CLONE" status -sb
    ;;
  -h|--help|"") sed -n '2,/^set -euo/p' "$0" | sed '$d' ;;
  *) echo "unknown command: $cmd" >&2; exit 2 ;;
esac
