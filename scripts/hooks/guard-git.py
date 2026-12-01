#!/usr/bin/env python3
"""PreToolUse hook on Bash (.claude/settings.json): block, before it runs, a command that would break
one of the git rules every session keeps (CLAUDE.md; WORKFLOW.md §10). Exit 2 blocks the call and
the line on stderr is what the session reads; exit 0 lets it through.

1. Never switch branches in a checkout you did not create: `git checkout <branch>` or `git switch`
   in the MAIN checkout (where .git is a directory, not a worktree's file). A session works in its
   own worktree (scripts/session.sh start). Restoring a file (`git checkout -- <path>`) is fine.
2. Never delete branches from `git branch` output: `git branch -d/-D` or `git push --delete` fed by
   a pipe, xargs, $(…), backticks or a for loop. Branches named one by one are fine.
3. A branch with an open PR is not rebased and force-pushed: `git push --force|-f|--force-with-lease`
   when `gh pr list` shows an open PR for the branch, or when gh cannot be asked.
4. No clean-up until the owner declares the session done: `git worktree remove|prune`, and `rm -r` of
   a registered worktree, unless the command carries SESSION_DONE=<session>, which a session writes
   only on the owner's word.
5. No merge by hand: `gh pr merge`, or the same call through `gh api .../pulls/<n>/merge`, unless the
   command carries OWNER_MERGE=<pr> naming that same PR, which a session writes only once the owner
   has said to merge that PR. `scripts/session.sh close … --merge` is the path, and the guard it
   carries (MERGE_POLICY, DOCS_PATHS) is the whole point: a hand-run `gh pr merge` walked past it
   twice (agent-session-kit's docs/lessons.md). The token does not make the merge safe; it makes it deliberate, named and
   greppable, the way SESSION_DONE= does for a worktree.
6. Where scripts/scan.py is installed (MODE=overlay, docs/overlay.md): a hand-typed `gh pr create`,
   `gh pr edit` or `gh pr comment` whose title, body, body file or branch breaks the deny-list. The
   checked path is `scripts/session.sh pr <session> create|edit …`, which scans the same way. Only a PR
   of the code repository is scanned: one aimed elsewhere (`-R/--repo <other>`, or run in a checkout
   whose origin is another GitHub repository, such as the kit's own) is not this deny-list's business.

What is NOT guarded, because it is not a session of this project doing something to it:

- Another repository. Rules 1 to 4 protect this project's sessions from each other, so they apply
  only where the command runs in a checkout of this project's repository (CLAUDE_PROJECT_DIR's git
  common dir: the main checkout and every worktree). A branch switch in an unrelated clone on the
  same machine is that clone's business. When CLAUDE_PROJECT_DIR is not set the guard cannot tell,
  and keeps guarding. Rule 5 stays machine-wide: a merge is outward-facing wherever it happens.
- Text that only quotes a command. A heredoc body is content, not a command, in two shapes only:
  the text `cat` or `tee` writes to a document (`cat > notes.md <<'EOF'`, a `.md`, `.txt`, `.json`,
  `.yml`… file, never a script) or just shows; and the text of a message (`git commit -m "$(cat
  <<'EOF'`, `gh pr create --body "$(cat <<'EOF'`, the same for `tag`, `issue`, `release`, `edit`,
  `comment`). So a plan, an issue, a commit message or this docstring can name what the rules forbid.
  Every other heredoc is read as before: one piped or fed to a shell or an interpreter, one written
  to a script, one whose delimiter is unquoted while its body holds `$(…)` or backticks (the shell
  runs those), and the line that introduces any heredoc. Rule 6 reads the PR text itself, bodies
  included.
- A command that merely contains the word. Rule 5 fires on the `merge` subcommand of `gh pr`, not on
  a `gh pr view --json mergedAt` or a jq filter that says `merge:`.

By hand:
  echo '{"tool_name":"Bash","tool_input":{"command":"git switch -c x"},"cwd":"."}' | python3 scripts/hooks/guard-git.py
"""

from __future__ import annotations

import json
import os
import re
import shlex
import subprocess
import sys
from pathlib import Path

SEG = r"[^|;&]*"   # within one simple command of a pipeline or list
SCAN = Path(__file__).resolve().parent.parent / "scan.py"   # installed with MODE=overlay only
CODE_REPO = "metno/metviz"   # the repository the deny-list guards (rule 6)
PROJECT_DIR = os.environ.get("CLAUDE_PROJECT_DIR")   # set by Claude Code for a hook; unset when run by hand
# `gh [flags] pr [flags] merge`: the subcommand itself, with any global or `pr` flags before it. It is
# matched on the command with its line continuations joined and the quotes around bare words removed:
# `gh pr "merge" 5`, and a `merge` on a continuation line, are the same command.
GH_VALUE = r"(?:\"[^\"]*\"|'[^']*'|(?!-)(?!pr\b)(?!merge\b)\S+)"
GH_FLAGS = r"(?:\s+-{1,2}[A-Za-z][\w-]*(?:=(?:\"[^\"]*\"|'[^']*'|\S+)|\s+" + GH_VALUE + r")?)*"
MERGE_CMD = re.compile(r"\bgh\b" + GH_FLAGS + r"\s+pr\b" + GH_FLAGS + r"\s+merge\b")
MERGE_API = re.compile(r"\bgh\b" + SEG + r"\bapi\b" + SEG + r"/pulls/\d+/merge\b")
BARE_QUOTED = re.compile(r"""(["'])([A-Za-z][\w-]*)\1""")
# A heredoc operator, `<<[-]['"]WORD['"]`, not the here-string `<<<`.
HEREDOC_OP = re.compile(r"(?<!<)<<(-?)[ \t]*(['\"]?)([A-Za-z_][A-Za-z0-9_]*)\2")
DOC_FILE = r"[\w./~+@%-]+\.(?:md|markdown|txt|rst|json|ya?ml|toml|ini|cfg|csv|tsv|html?|xml|log|patch|diff)"
# The whole line that introduces a heredoc which only writes or shows text: `cat`, `cat > notes.md`,
# `cat >> notes.md`, `tee [-a] notes.md [> /dev/null]`. No pipe, no second command, no script file.
WRITES_A_DOCUMENT = re.compile(r"(?:cat(?:\s*>{1,2}\s*" + DOC_FILE + r")?|tee(?:\s+-a)?\s+" + DOC_FILE
                               + r"(?:\s*>\s*/dev/null)?)")
# A heredoc that is the text of a message: `git commit -m "$(cat <<'EOF'`, `gh pr create --body "$(cat <<'EOF'`.
MESSAGE_TEXT = re.compile(r"(?:^|[;&|(])\s*(?:[A-Za-z_]\w*=\S*\s+)*(?:git(?:\s+-C\s+\S+)?\s+(?:commit|tag)"
                          r"|gh\s+(?:pr|issue|release)\s+(?:create|edit|comment))\b[^;&|`]*\$\(\s*cat\s*$")
GITHUB_SLUG = re.compile(r"github\.com[:/]+([^/\s]+/[^/\s]+?)(?:\.git)?/?$", re.IGNORECASE)


def run(args: list[str], cwd: str | None = None, timeout: int = 20) -> str | None:
    try:
        out = subprocess.run(args, cwd=cwd, capture_output=True, text=True, timeout=timeout)
    except (OSError, subprocess.TimeoutExpired):
        return None
    return out.stdout.strip() if out.returncode == 0 else None


def block(msg: str) -> None:
    print(f"blocked by scripts/hooks/guard-git.py: {msg}", file=sys.stderr)
    sys.exit(2)


def is_content(head: str, rest: str, quoted: bool, body: list[str]) -> bool:
    """A heredoc body that cannot run: text that `cat` or `tee` writes to a document or shows, or the
    text of a commit, tag, PR, issue or release message. Anything else is read as a command."""
    if not quoted and any("$(" in line or "`" in line for line in body):
        return False                       # the shell expands an unquoted heredoc: $(…) in it runs
    line = f"{head} {rest}".strip()
    if line.endswith("\\"):
        return False                       # the command goes on: a pipe may follow on the next line
    if WRITES_A_DOCUMENT.fullmatch(line):
        return True
    return not rest.strip() and bool(MESSAGE_TEXT.search(head))


def commands_only(cmd: str) -> str:
    """The command without the heredoc bodies that are only content (is_content): the sessions most
    likely to quote a forbidden command are the ones writing the rules that forbid it. Read line by
    line, so a long command costs its length and no more; an unterminated heredoc drops nothing."""
    lines, out, i = cmd.split("\n"), [], 0
    while i < len(lines):
        line = lines[i]
        m = HEREDOC_OP.search(line)
        if not m:
            out.append(line)
            i += 1
            continue
        dash, quoted, word = m.group(1), bool(m.group(2)), m.group(3)
        j = i + 1
        while j < len(lines) and (lines[j].lstrip("\t") if dash else lines[j]) != word:
            j += 1
        if j >= len(lines):
            out.extend(lines[i:])
            break
        if is_content(line[:m.start()], line[m.end():], quoted, lines[i + 1:j]):
            out.extend([line, word])
        else:
            out.extend(lines[i:j + 1])
        i = j + 1
    return "\n".join(out)


def common_dir(d: str) -> str | None:
    cd = run(["git", "-C", d, "rev-parse", "--path-format=absolute", "--git-common-dir"])
    return os.path.realpath(cd) if cd else None


def in_project(d: str) -> bool:
    """True when d is a checkout (the main one or a worktree) of this project's repository. Unknown on
    either side counts as the project: a guard that cannot tell keeps guarding."""
    if not PROJECT_DIR:
        return True
    here, there = common_dir(PROJECT_DIR), common_dir(d)
    return here is None or there is None or here == there


def is_main_checkout(d: str) -> bool:
    gd = run(["git", "-C", d, "rev-parse", "--path-format=absolute", "--git-dir"])
    cd = run(["git", "-C", d, "rev-parse", "--path-format=absolute", "--git-common-dir"])
    return bool(gd and cd) and os.path.realpath(gd) == os.path.realpath(cd)


def pushed_branch(cmd: str, d: str) -> str:
    """The branch a `git push` targets: the refspec's destination, else the current branch."""
    seg = next((s for s in re.split(r"[|;&]+", cmd) if re.search(r"\bgit\b.*\bpush\b", s)), "")
    toks = seg.split()
    if "push" in toks:
        rest = [t for t in toks[toks.index("push") + 1:] if not t.startswith("-")]
        if len(rest) >= 2:
            return rest[1].split(":")[-1].lstrip("+")
    return run(["git", "-C", d, "rev-parse", "--abbrev-ref", "HEAD"]) or ""


def pr_text(cmd: str, d: str) -> tuple[list[tuple[str, str]], list[str], str | None]:
    """For a `gh pr create|edit|comment`: ([(label, text)], [body files], a reason it cannot be read)."""
    m = re.search(r"\bgh\b" + SEG + r"\bpr\s+(create|edit|comment)\b", cmd)
    if not m:
        return [], [], None
    sub, tail = m.group(1), cmd[m.start():]
    try:
        toks = shlex.split(tail)
    except ValueError:
        return [("command", tail)], [], None          # unparsable: scan it whole
    for i, t in enumerate(toks):
        if t in ("&&", "||", ";", "|"):
            toks = toks[:i]
            break
    texts: list[tuple[str, str]] = []
    files: list[str] = []
    head = None
    flags = {"--title": "PR title", "-t": "PR title", "--body": "PR body", "-b": "PR body",
             "--head": "branch name", "-H": "branch name"}
    i = 0
    while i < len(toks):
        t = toks[i]
        key, _, val = t.partition("=")
        if t in flags and i + 1 < len(toks):
            texts.append((flags[t], toks[i + 1])); head = toks[i + 1] if flags[t] == "branch name" else head
            i += 2; continue
        if key in ("--title", "--body", "--head") and _:
            texts.append((flags[key], val)); head = val if key == "--head" else head
        elif t in ("--body-file", "-F") and i + 1 < len(toks):
            if toks[i + 1] == "-":
                return texts, files, "a body read from stdin cannot be checked: pass --body or --body-file <file>"
            files.append(os.path.join(d, os.path.expanduser(toks[i + 1]))); i += 2; continue
        elif key == "--body-file" and _:
            files.append(os.path.join(d, os.path.expanduser(val)))
        i += 1
    if sub == "create" and head is None:
        branch = run(["git", "-C", d, "rev-parse", "--abbrev-ref", "HEAD"])
        if branch:
            texts.append(("branch name", branch))
    return texts, files, None


def aims_elsewhere(cmd: str, d: str) -> bool:
    """True when the gh pr command targets a repository other than CODE_REPO: by -R/--repo, else by
    the GitHub origin of the checkout it runs in. A local or unknown origin counts as the code repo."""
    m = re.search(r"\bgh\b" + SEG + r"\s(?:-R|--repo)(?:\s+|=)(\S+)", cmd)
    if m:
        target = m.group(1).strip("\"'")
        slug = GITHUB_SLUG.search(target)
        target = slug.group(1) if slug else target
    else:
        url = run(["git", "-C", d, "remote", "get-url", "origin"]) or ""
        slug = GITHUB_SLUG.search(url.strip())
        if not slug:
            return False
        target = slug.group(1)
    return target.lower() != CODE_REPO.lower()


def scan_pr(cmd: str, d: str) -> None:
    """Rule 6: block a hand-typed gh pr create|edit|comment that breaks the deny-list."""
    if not SCAN.is_file():
        return
    if aims_elsewhere(cmd, d):
        return
    texts, files, why = pr_text(cmd, d)
    if why:
        block(why)
    if not texts and not files:
        return
    out = []
    for label, text in texts:
        r = subprocess.run([sys.executable, str(SCAN), "-q", "--label", label, "--text", text],
                           capture_output=True, text=True)
        if r.returncode:
            out.append((r.stdout + r.stderr).strip())
    for f in files:
        r = subprocess.run([sys.executable, str(SCAN), "-q", "--label", f"PR body ({f})", "--file", f],
                           capture_output=True, text=True)
        if r.returncode:
            out.append((r.stdout + r.stderr).strip())
    if out:
        block("this PR text breaks the deny-list (scripts/scan.py); nothing about the tools, the sessions "
              "or the plans goes to the code repo. Reword it:\n" + "\n".join(out))


def main() -> int:
    try:
        data = json.load(sys.stdin)
    except Exception:
        return 0
    if data.get("tool_name") != "Bash":
        return 0
    raw = (data.get("tool_input") or {}).get("command") or ""
    cmd = commands_only(raw)               # rules 1 to 5 read commands; rule 6 reads the PR text itself
    start = data.get("cwd") or os.getcwd()

    def at(base: str, p: str) -> str:
        return os.path.join(base, os.path.expanduser(p.strip("\"'")))

    cwd = start
    lead = re.match(r"\s*cd\s+(\S+)\s*(?:&&|;)", cmd)                 # `cd <dir> && git …`
    if lead:
        cwd = at(start, lead.group(1))
    named = re.search(r"\bgit\s+-C\s+(\S+)", cmd)                     # `git -C <dir> …`
    gitdir = at(cwd, named.group(1)) if named else cwd
    # Where the command may run: the checkout it names with -C, or else wherever a `cd` in it leads
    # (in a subshell, on a second line). Rules 1 to 4 are about this project's checkouts, and they ask
    # only once their own command has matched: a command with no git in it starts no git process.
    places = [gitdir] if named else [gitdir] + [at(start, d) for d in re.findall(r"(?:^|[;&|(\n])\s*cd\s+(\S+)", cmd)]
    seen: dict[str, bool] = {}

    def ours() -> bool:
        if "ours" not in seen:
            seen["ours"] = any(in_project(d) for d in places)
        return seen["ours"]

    def in_main() -> bool:
        return any(in_project(d) and is_main_checkout(d) for d in places)

    # 1. a branch switch in the main checkout
    if re.search(r"\bgit\b(?:\s+-C\s+\S+)?\s+(checkout|switch)\b", cmd) \
            and not re.search(r"\bcheckout\b" + SEG + r"\s--\s", cmd) and in_main():
        block("never switch branches in a checkout you did not create, and this is the main checkout. "
              "Work in your session's worktree (scripts/session.sh start <session>); to restore a file, "
              "`git checkout -- <path>`.")

    # 2. branches deleted from `git branch` output
    if (re.search(r"\bgit\b" + SEG + r"\bbranch\b" + SEG + r"\s(-[dD]|--delete)\b", cmd)
            or re.search(r"\bgit\b" + SEG + r"\bpush\b" + SEG + r"--delete\b", cmd)) and ours():
        fed = (re.search(r"\|\s*(xargs\s+)?git\b", cmd) or re.search(r"\$\(|`", cmd)
               or re.search(r"\bfor\b.*\bin\b.*\bgit\s+branch", cmd))
        if fed:
            block("never delete branches from `git branch` output: it lists every session's branches "
                  "(one loop once deleted 815). Delete only the branches you name, by name.")

    # 3. a force push onto an open PR
    if re.search(r"\bgit\b" + SEG + r"\bpush\b" + SEG + r"(\s--force\b|\s-f\b|\s--force-with-lease)", cmd) and ours():
        branch = pushed_branch(cmd, gitdir)
        prs = run(["gh", "pr", "list", "--head", branch, "--state", "open", "--json", "number",
                   "--jq", "length"], cwd=gitdir) if branch else None
        if prs is None:
            block(f"a force push of {branch or 'this branch'} cannot be checked against open PRs (gh did not "
                  "answer), and a branch with an open PR is never rebased and force-pushed (WORKFLOW.md §6.3). "
                  "Merge origin/<default branch> in and push normally.")
        if prs != "0":
            block(f"{branch} has an open PR: a branch with an open PR is never rebased and force-pushed "
                  "(WORKFLOW.md §6.3). Merge origin/<default branch> in and push normally.")

    # 4. a clean-up before the owner declared the session done
    if "SESSION_DONE=" not in cmd:
        if re.search(r"\bgit\b" + SEG + r"\bworktree\s+(remove|prune)\b", cmd) and ours():
            block("worktrees are live workspaces: no clean-up until the owner declares that session done. "
                  "On their word, prefix the command with SESSION_DONE=<session>.")
        m = re.search(r"\brm\s+-[a-zA-Z]*r[a-zA-Z]*\s+(\S+)", cmd)
        if m and ours():
            target = os.path.realpath(os.path.join(cwd, os.path.expanduser(m.group(1).strip("\"'"))))
            listing = run(["git", "worktree", "list", "--porcelain"], cwd=gitdir) or ""
            paths = [os.path.realpath(l[len("worktree "):]) for l in listing.splitlines() if l.startswith("worktree ")]
            if target in paths:
                block(f"{m.group(1)} is a registered worktree, a live workspace: no clean-up until the owner "
                      "declares that session done. On their word, prefix the command with SESSION_DONE=<session>.")

    # 5. a merge run by hand, past scripts/session.sh and past the owner's go-ahead
    flat = BARE_QUOTED.sub(r"\2", re.sub(r"\\\n\s*", " ", cmd))
    merges = [seg for seg in re.split(r"[|;&\n]+", flat) if MERGE_CMD.search(seg) or MERGE_API.search(seg)]
    if merges:
        want = re.search(r"\bOWNER_MERGE=(\d+)\b", flat)
        if not want:
            block("no session merges a PR by hand: `scripts/session.sh close <session> … --merge` is the "
                  "path, and the merge policy it enforces is the point of it (WORKFLOW.md §6.3, §7). Once "
                  "the owner has said to merge this PR, in so many words, prefix the command with "
                  "OWNER_MERGE=<pr> naming that same PR.")
        for seg in merges:                 # each merge in the command, not only the first
            m = re.search(r"\bmerge\s+(?:-\S+\s+)*(\d+)\b", seg) or re.search(r"/pulls/(\d+)/merge\b", seg)
            pr = m.group(1) if m else None
            if pr is None:
                block("a merge names its PR: OWNER_MERGE=<pr> is a go-ahead for one PR, so say which one "
                      "(`gh pr merge <pr> --merge`) rather than merging whatever PR this branch has.")
            if pr != want.group(1):
                block(f"OWNER_MERGE={want.group(1)} does not name PR #{pr}: a go-ahead is per PR (WORKFLOW.md "
                      "§7). Merge the PR the owner named, or ask them about this one.")

    # 6. a hand-typed PR text that names what stays private (MODE=overlay)
    scan_pr(raw, gitdir)
    return 0


if __name__ == "__main__":
    sys.exit(main())
