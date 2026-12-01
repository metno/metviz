#!/usr/bin/env bash
# SessionStart hook (.claude/settings.json): sync the memory repo, then say what the queue runs next
# and which worktrees exist. What it prints becomes context for the session, so it stays short. It
# never fails the session start.
root="${CLAUDE_PROJECT_DIR:-$(cd "$(dirname "$0")/../.." && pwd)}"
cd "$root" 2>/dev/null || exit 0
scripts=scripts; planning=PLANNING
if [[ "project" == overlay ]]; then   # the kit's files are in the private repo's overlay/, linked in
  scripts="$(cd -P "$(dirname "$0")/.." && pwd -P)"; planning="$(dirname "$(dirname "$scripts")")/PLANNING"
  "$(dirname "$scripts")/link.sh" --check "$root" >/dev/null 2>&1 \
    || echo "overlay: NOT fully linked (no hooks, no exclude?): $(dirname "$scripts")/link.sh $root"
fi
PLANNING_CLONE="$HOME/dev/metviz-memory"   # the planning repo's clone when PLANNING_HOME=separate, else empty
if [[ -n "$PLANNING_CLONE" ]]; then
  if [[ -d "$PLANNING_CLONE/.git" ]]; then
    git -C "$PLANNING_CLONE" pull -q --rebase --autostash 2>/dev/null || echo "planning: pull failed (scripts/planning-repo.sh status)"
    [[ -e PLANNING ]] || { ln -s "$PLANNING_CLONE/PLANNING" PLANNING && echo "planning: linked PLANNING -> $PLANNING_CLONE/PLANNING"; }
  else
    echo "planning: no clone at $PLANNING_CLONE; run scripts/planning-repo.sh init <url>"
  fi
fi
if [[ -x "$scripts/memory-repo.sh" ]]; then
  if out="$("$scripts/memory-repo.sh" sync 2>&1)"; then
    echo "memory: ${out##*$'\n'}"
  else
    echo "memory: NOT synced (${out##*$'\n'}); run scripts/memory-repo.sh status"
  fi
fi
# A checkout on the default branch that is behind origin shows an old CLAUDE.md, old skills and an old
# queue, and nothing on screen says so: a merge made a minute ago is enough. Say it, with the way out.
default="main"
if [[ "$(git rev-parse --abbrev-ref HEAD 2>/dev/null)" == "$default" ]]; then
  # bounded three ways, since `timeout` is not on every machine: git's own stall limit, ssh's connect limit
  fetch=(git -c http.lowSpeedLimit=1000 -c http.lowSpeedTime=10 fetch -q origin "$default")
  if command -v timeout >/dev/null 2>&1; then fetch=(timeout 15 "${fetch[@]}"); fi
  GIT_SSH_COMMAND="${GIT_SSH_COMMAND:-ssh} -o ConnectTimeout=10" "${fetch[@]}" 2>/dev/null || true
  behind="$(git rev-list --count "HEAD..origin/$default" 2>/dev/null || echo 0)"
  if [[ "$behind" != 0 ]]; then
    echo "checkout: $behind commit(s) BEHIND origin/$default: this CLAUDE.md, the skills and the queue below are old."
    if [[ -z "$(git status --porcelain 2>/dev/null)" ]]; then echo "  it is clean: git pull --ff-only origin $default, then start again"
    else echo "  it has local changes: paste the catch-up prompt (WORKFLOW.md §2.1) rather than trusting what follows"; fi
  fi
fi
if [[ -f "$planning/queue.py" ]]; then
  echo "queue (scripts/session.sh next):"
  python3 "$planning/queue.py" next 2>/dev/null | sed 's/^/  /' || true
fi
echo "worktrees:"
git worktree list 2>/dev/null | sed 's/^/  /' || true
exit 0
