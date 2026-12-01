#!/usr/bin/env bash
#
# adopt-inventory.sh — list the knowledge a project already carries from agentic coding, so that the
# harvest session (/adopt-project; the kit's docs/adopting.md) knows what to read and the owner can say
# what still counts (PLANNING/WORKFLOW.md §12 Q13).
#
#   scripts/adopt-inventory.sh [--repo <checkout>] [--also <folder or name>]… [--all]
#                                            # prints a Markdown inventory; reads only, changes nothing
#
# --also names another folder the work happened in before the project lived here (an old workspace,
# another repository whose worktrees ran the sessions, the project's earlier name). Auto memory and
# transcripts are filed by the folder a session STARTED in, so a project that was moved, renamed or
# assembled from several clones has its history under those names, not under this checkout's.
#
# Sources: instruction files in the checkout; Claude Code's auto-memory directories and transcripts
# under ~/.claude/projects whose folder name is this checkout's path or holds the project's name (the
# owner says which are really this project's); the machine's other ones are counted, and listed with
# --all (a checkout that had another name); branches with unpushed commits and remote branches; open PRs and issues (gh, when it answers);
# roadmap, TODO, plan, decision and operations files in the checkout. Secrets are never printed: only
# paths, counts and dates. ENV: CLAUDE_CONFIG_DIR [~/.claude].
set -uo pipefail

REPO="$(cd "$(dirname "$0")/.." && pwd)"; ALL=no; ALSO=()
while [[ $# -gt 0 ]]; do
  case "$1" in
    --repo) REPO="$(cd "${2:?--repo <checkout>}" && pwd)"; shift 2 ;;
    --also) ALSO+=("${2:?--also <folder or name>}"); shift 2 ;;
    --all) ALL=yes; shift ;;
    *) echo "unknown argument: $1" >&2; exit 2 ;;
  esac
done
CLAUDE_HOME="${CLAUDE_CONFIG_DIR:-$HOME/.claude}"
shopt -s nullglob

lines() { wc -l < "$1" 2>/dev/null | tr -d ' '; }

# Claude Code's folder of a project is its path with every character but letters and digits as "-".
slug() { printf '%s' "$1" | tr -c 'A-Za-z0-9\n' '-' | tr 'A-Z' 'a-z'; }
main="$REPO"; c="$(git -C "$REPO" rev-parse --path-format=absolute --git-common-dir 2>/dev/null || true)"
[[ "$(basename "$c")" == .git ]] && main="$(dirname "$c")"
SLUGS=("$(slug "$(basename "$main")")")   # the checkout's name and the GitHub repository's
url="$(git -C "$REPO" remote get-url origin 2>/dev/null || true)"; url="${url%.git}"
[[ -z "$url" ]] || SLUGS+=("$(slug "${url##*/}")")
for a in ${ALSO[@]+"${ALSO[@]}"}; do a="${a%/}"; SLUGS+=("$(slug "$(basename "$a")")"); done
elsewhere="--all lists them; --also <folder or name> adds the ones of a folder the work happened in before"
ours() {   # $1 a folder under projects/: is it this project's, by its name? (the checkout, its worktrees, <name>-memory, …)
  local d s; d="-$(slug "$(basename "$1")")-"
  if [[ $ALL == yes ]]; then return 0; fi
  for s in "${SLUGS[@]}"; do [[ -n "$s" && "$d" == *"-$s-"* ]] && return 0; done
  return 1
}

echo "# Inventory of existing knowledge: $(basename "$REPO"), $(date +%F)"
echo
echo "## Instruction files (the rules the agent followed)"
n=0
for f in CLAUDE.md CLAUDE.local.md .claude/CLAUDE.md AGENTS.md .cursorrules .github/copilot-instructions.md; do
  [[ -f "$REPO/$f" ]] && { echo "- \`$f\` ($(lines "$REPO/$f") lines)"; n=$((n+1)); }
done
while IFS= read -r f; do
  rel="${f#"$REPO"/}"; echo "- \`$rel\` ($(lines "$f") lines)"; n=$((n+1))
done < <(find "$REPO" -mindepth 2 -name CLAUDE.md -not -path '*/.git/*' -not -path '*/node_modules/*' -not -path '*/.claude/worktrees/*' 2>/dev/null | sort)
for f in "$REPO"/.claude/rules/*.md "$REPO"/.claude/rules/*/*.md "$REPO"/.cursor/rules/*; do
  rel="${f#"$REPO"/}"; echo "- \`$rel\` ($(lines "$f") lines)"; n=$((n+1))
done
[[ $n -gt 0 ]] || echo "- none"

echo
echo "## Claude Code auto memory on this machine (the owner says which is this project's)"
n=0; other=0
for d in "$CLAUDE_HOME"/projects/*/memory; do
  [[ -f "$d/MEMORY.md" ]] || continue
  ours "$(dirname "$d")" || { other=$((other+1)); continue; }
  files=0; for f in "$d"/*.md; do files=$((files+1)); done
  newest="$(ls -t "$d" 2>/dev/null | head -1)"
  echo "- \`$d\`: $(lines "$d/MEMORY.md") index lines, $files files, newest \`$newest\`"; n=$((n+1))
done
[[ $n -gt 0 ]] || echo "- none"
[[ $other -eq 0 ]] || echo "- ($other more on this machine, by their names other projects': $elsewhere)"

echo
echo "## Transcripts on this machine (read once by the harvest session; never committed)"
n=0; other=0
for d in "$CLAUDE_HOME"/projects/*/; do
  c=0; for f in "$d"*.jsonl; do c=$((c+1)); done
  [[ $c -gt 0 ]] || continue
  ours "${d%/}" || { other=$((other+1)); continue; }
  first="$(ls -tr "$d"*.jsonl | head -1)"; last="$(ls -t "$d"*.jsonl | head -1)"
  echo "- \`$d\`: $c transcript(s), $(date -r "$first" +%F 2>/dev/null || echo ?) to $(date -r "$last" +%F 2>/dev/null || echo ?)"; n=$((n+1))
done
[[ $n -gt 0 ]] || echo "- none"
[[ $other -eq 0 ]] || echo "- ($other more on this machine, by their names other projects': $elsewhere)"
[[ $n -eq 0 ]] || echo "- to read one: \`scripts/transcript-text.py <folder or file> --out <dir outside the repo>\` keeps the owner's words, the agent's prose and the questions asked, and leaves the tool output out"

echo
echo "## Work in flight"
n=0
if git -C "$REPO" rev-parse --git-dir >/dev/null 2>&1; then
  while IFS= read -r b; do
    [[ -n "$b" ]] || continue
    if git -C "$REPO" rev-parse --verify -q "origin/$b" >/dev/null 2>&1; then
      ahead="$(git -C "$REPO" rev-list --count "origin/$b..$b" 2>/dev/null || echo 0)"
      [[ "$ahead" != 0 ]] && { echo "- local branch \`$b\`: $ahead commit(s) not on origin"; n=$((n+1)); }
    else
      echo "- local branch \`$b\`: not on origin ($(git -C "$REPO" log -1 --format=%cs "$b" 2>/dev/null))"; n=$((n+1))
    fi
  done < <(git -C "$REPO" for-each-ref --format='%(refname:short)' refs/heads 2>/dev/null)
  while IFS= read -r line; do
    [[ -n "$line" && "${line% *}" != origin && "$line" != *"/HEAD "* ]] || continue   # not the HEAD pointer
    echo "- remote branch \`${line% *}\` (last commit ${line##* })"; n=$((n+1))
  done < <(git -C "$REPO" for-each-ref --format='%(refname:short) %(committerdate:short)' refs/remotes/origin 2>/dev/null | grep -v -E '^origin/(main|master) ' || true)
  if command -v gh >/dev/null 2>&1; then
    prs="$(cd "$REPO" && gh pr list --state open --limit 100 --json number,title,headRefName,author \
           --jq '.[] | "- open PR #\(.number) \(.title) (`\(.headRefName)`, \(.author.login))"' 2>/dev/null || true)"
    [[ -z "$prs" ]] || { echo "$prs"; n=$((n+1)); }
    issues="$(cd "$REPO" && gh issue list --state open --limit 100 --json number,title \
              --jq '.[] | "- open issue #\(.number) \(.title)"' 2>/dev/null || true)"
    [[ -z "$issues" ]] || { echo "$issues"; n=$((n+1)); }
  fi
fi
[[ $n -gt 0 ]] || echo "- none found (gh may not have answered: check PRs and issues by hand)"

if [[ -d "$REPO/PLANNING" && ! -f "$REPO/PLANNING/check_planning.py" ]]; then
  echo
  echo "## A PLANNING/ folder that predates the kit (owner question 8 decides what happens to it)"
  n=0
  while IFS= read -r f; do
    rel="${f#"$REPO"/}"; echo "- \`$rel\` ($(lines "$f") lines)"; n=$((n+1))
  done < <(find "$REPO/PLANNING" -maxdepth 3 -type f -not -name '*.pyc' 2>/dev/null | sort)
  [[ $n -gt 0 ]] || echo "- empty"
fi

echo
echo "## Plans, roadmaps, decisions and operations notes in the checkout"
n=0
while IFS= read -r f; do
  rel="${f#"$REPO"/}"; echo "- \`$rel\` ($(lines "$f") lines)"; n=$((n+1))
done < <(find "$REPO" -maxdepth 4 -type f \( -iname 'ROADMAP*' -o -iname 'TODO*.md' -o -iname 'PLAN*.md' -o -iname 'DECISIONS*' \
         -o -iname 'ADR*' -o -ipath '*/adr/*' -o -ipath '*/adrs/*' -o -ipath '*/decisions/*' -o -ipath '*/rfcs/*' \
         -o -iname 'DEPLOY*' -o -iname 'RUNBOOK*' -o -iname 'OPERATIONS*' -o -iname 'CHANGELOG*' \) \
         -not -path '*/.git/*' -not -path '*/.github/*' -not -path '*/node_modules/*' -not -path "$REPO/PLANNING/*" -not -path '*/.claude/worktrees/*' 2>/dev/null | sort)
[[ $n -gt 0 ]] || echo "- none"
echo
echo "Next: the owner says which sources still count (Q13); then /adopt-project harvests them (the kit's docs/adopting.md)."
