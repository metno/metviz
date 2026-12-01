#!/usr/bin/env python3
"""Linked projects: a queue row that waits on another project's session (the kit's docs/linked.md).

    scripts/linked.py list                                   the linked projects and where their queues are
    scripts/linked.py check [--no-fetch]                     warnings L8–L10 (check_planning.py --live runs this too)
    scripts/linked.py handover <session> [--commit <sha>] [--dry-run] [--no-pull]
                                                             at <session>'s close: in each linked queue, a ⏸ row
                                                             whose waits are now all met turns ⬜; checked,
                                                             committed and pushed to that project's planning repo

A row in this project's queue names a wait on a linked project in its "Waits on" clause, either way:

    **Waits on** pysent:s2-l2a and pysent:s2-band-presets merged
    **Waits on** pysent `s2-l2a` and `s2-band-presets` merged (pysent's queue)

The project name is the one LINKED_PROJECTS gives (below, from kit.config); a backticked name in the clause
that is not a linked project's is a session of this queue. Done means ✅ or ◐ on the awaited row.

The other way round, handover <session> reads each linked project's queue for rows that wait on
LINK_NAME:<session> (LINK_NAME is how the other projects' queues name this one), and turns such a row ⬜
when every wait in its clause is met: the waits on this project by this queue (the closing session counts
as done), the waits on its own sessions by its queue. A wait it cannot read (a third project, a session
neither queue has) leaves the row ⏸ and says so. Prose waits (a machine, an answer) carry no backticks
and are not seen: a row that has one besides should not name a linked session until that wait is met.

Standard library only. Read-only except handover, which commits only the linked queue file.
"""

from __future__ import annotations

import argparse
import datetime as dt
import os
import re
import subprocess
import sys
from pathlib import Path

# Filled by bin/install.py from kit.config. LINKED_PROJECTS: space-separated name=path, path being the
# clone that holds that project's PLANNING/ (its memory repo in overlay mode, its planning repo with
# PLANNING_HOME=separate). LINK_NAME: this project as the linked queues name it.
LINKED_PROJECTS = ""
LINK_NAME = "metviz"

QUEUE = Path("PLANNING") / "TODO_session_sequence.md"
WAITING, LATER = "⏸", "⬜"
DONE = {"✅", "◐"}
MARKS = {"✅", "◐", "▶", "⏭", "⬜", "⏸", "💤", "🚫"}
WAITS_CLAUSE = re.compile(r"\*{0,2}waits on\*{0,2}[^·|]*", re.IGNORECASE)   # as check_planning.py reads it
TICKED = re.compile(r"`([^`\s]+)`")


def links(spec: str = LINKED_PROJECTS) -> dict[str, Path]:
    out: dict[str, Path] = {}
    for item in spec.replace(",", " ").split():
        name, sep, path = item.partition("=")
        if not sep or not name or not path:
            raise SystemExit(f"linked.py: LINKED_PROJECTS entry {item!r} is not name=path")
        out[name] = Path(os.path.expanduser(path))
    return out


def own_planning() -> Path:
    """PLANNING/ of this project: beside scripts/ (project mode) or beside overlay/ (MODE=overlay)."""
    here = Path(__file__).resolve().parent
    root = here.parent.parent if here.parent.name == "overlay" else here.parent
    return root / "PLANNING"


# ---------------------------------------------------------------------------- the queue

class Row:
    def __init__(self, index: int, cells: list[str], line: str):
        self.index, self.cells, self.line = index, cells, line
        self.mark = cells[0]
        self.session = cells[1].strip("`")

    def clause(self) -> str:
        return " ".join(WAITS_CLAUSE.findall(self.line))


def _cells(line: str) -> list[str]:
    return [c.strip() for c in line.strip().strip("|").split("|")]


def rows(text: str) -> list[Row]:
    """The session rows of §1 (every table there whose first cell is a mark and second a `session`)."""
    out, in_queue = [], False
    for i, line in enumerate(text.splitlines()):
        if line.startswith("## "):
            in_queue = line.startswith("## 1.")
            continue
        if not in_queue or not line.lstrip().startswith("|"):
            continue
        cells = _cells(line)
        if len(cells) >= 3 and cells[0] in MARKS and re.fullmatch(r"`[^`\s]+`", cells[1]):
            out.append(Row(i, cells, line))
    return out


def waits(clause: str, projects) -> tuple[list[tuple[str, str]], list[str]]:
    """(the waits on linked projects as (project, session), the other backticked names) of a clause."""
    linked: list[tuple[str, str]] = []
    rest = clause
    for name in sorted(projects, key=len, reverse=True):
        n = re.escape(name)
        for m in re.finditer(rf"(?<![\w-]){n}\s*:\s*`?([A-Za-z0-9][\w.-]*)`?", rest):
            linked.append((name, m.group(1)))
        rest = re.sub(rf"(?<![\w-]){n}\s*:\s*`?[A-Za-z0-9][\w.-]*`?", " ", rest)
        # "pysent `a` and `b`" / "pysent `a`, `b`": the project's name, then its sessions in backticks
        for m in re.finditer(rf"(?<![\w-]){n}((?:\s*(?:,|\band\b|&)?\s*`[^`\s]+`)+)", rest):
            linked += [(name, s) for s in TICKED.findall(m.group(1))]
        rest = re.sub(rf"(?<![\w-]){n}((?:\s*(?:,|\band\b|&)?\s*`[^`\s]+`)+)", " ", rest)
    return list(dict.fromkeys(linked)), TICKED.findall(rest)


def marks(text: str) -> dict[str, str]:
    return {r.session: r.mark for r in rows(text)}


def _git(path: Path, *args: str, check: bool = False) -> subprocess.CompletedProcess:
    return subprocess.run(["git", "-C", str(path), *args], capture_output=True, text=True, timeout=60, check=check)


def read_queue(path: Path, fetch: bool = True) -> str | None:
    """A linked queue as its planning repo's main has it (fetched; the clone's working tree is not
    touched), else as the clone has it, else None."""
    if fetch and (path / ".git").exists():
        try:
            _git(path, "fetch", "-q", "origin")
            up = _git(path, "rev-parse", "--abbrev-ref", "@{upstream}").stdout.strip() or "origin/main"
            out = _git(path, "show", f"{up}:{QUEUE.as_posix()}")
            if out.returncode == 0:
                return out.stdout
        except (OSError, subprocess.SubprocessError):
            pass
    f = path / QUEUE
    return f.read_text(encoding="utf-8") if f.is_file() else None


# ---------------------------------------------------------------------------- check (L8–L10)

def check(planning: Path | None = None, fetch: bool = True, spec: str = LINKED_PROJECTS,
          read=read_queue) -> list[tuple[str, str]]:
    """Warnings as (rule, message). L8: a ⏸ row whose waits are all met. L9: an awaited session the
    linked queue does not have. L10: a linked project whose queue cannot be read."""
    projects = links(spec)
    if not projects:
        return []
    planning = planning or own_planning()
    text = (planning / QUEUE.name).read_text(encoding="utf-8")
    own = marks(text)
    found: list[tuple[str, str]] = []
    theirs: dict[str, dict[str, str] | None] = {}
    for name, path in projects.items():
        q = read(path, fetch)
        theirs[name] = None if q is None else marks(q)
        if q is None:
            found.append(("L10", f"linked project {name}: no queue at {path / QUEUE} (clone it, or fix "
                                 f"LINKED_PROJECTS in kit.config): its waits are not checked"))
    for r in rows(text):
        if r.mark != WAITING:
            continue
        linked, local = waits(r.clause(), projects)
        if not linked:
            continue
        met = True
        for name, s in linked:
            q = theirs.get(name)
            if q is None:
                met = False
            elif s not in q:
                met = False
                found.append(("L9", f"`{r.session}` waits on {name}:{s}, which {name}'s queue does not have"))
            elif q[s] not in DONE:
                met = False
        for s in local:
            if own.get(s) not in DONE:
                met = False
        if met:
            said = ", ".join(f"{n}:{s} {theirs[n][s]}" for n, s in linked)
            found.append(("L8", f"`{r.session}` is ⏸ but what it waits on is done ({said}): turn it ⬜ "
                                f"(the awaited session's close should have: scripts/linked.py handover)"))
    return found


# ---------------------------------------------------------------------------- handover

def flips(their_text: str, me: str, session: str, my_marks: dict[str, str]) -> tuple[list[Row], list[str]]:
    """The rows of a linked queue to turn ⬜ now that `session` of project `me` is done, and why any
    other row that waits on it stays ⏸."""
    theirs = marks(their_text)
    go, notes = [], []
    for r in rows(their_text):
        if r.mark != WAITING:
            continue
        on_me, other = waits(r.clause(), [me])
        if (me, session) not in on_me:
            continue
        open_ = [f"{me}:{s} ({my_marks.get(s, 'not in the queue')})" for _, s in on_me
                 if s != session and my_marks.get(s) not in DONE]
        open_ += [f"`{s}` ({theirs.get(s, 'unknown here')})" for s in other if theirs.get(s) not in DONE]
        if open_:
            notes.append(f"`{r.session}` stays ⏸: it also waits on {', '.join(open_)}")
        else:
            go.append(r)
    return go, notes


def apply(their_text: str, go: list[Row], me: str, session: str, commit: str, today: str) -> str:
    lines = their_text.splitlines(keepends=True)
    by = f"{me}:{session}" + (f" merged as `{commit}`" if commit else " closed")
    for r in go:
        line = lines[r.index]
        end = "\n" if line.endswith("\n") else ""
        body = line.rstrip("\n").rstrip()
        body = re.sub(r"^(\s*\|\s*)" + WAITING, r"\g<1>" + LATER, body, count=1)
        body = body[:-1].rstrip() + f" · wait met {today}: {by} |" if body.endswith("|") else body
        lines[r.index] = body + end
    return "".join(lines)


def handover(session: str, commit: str = "", dry: bool = False, pull: bool = True,
             planning: Path | None = None, spec: str = LINKED_PROJECTS, me: str = LINK_NAME,
             today: str | None = None) -> int:
    projects = links(spec)
    if not projects:
        print("linked.py: no linked projects (LINKED_PROJECTS is empty): nothing to hand over")
        return 0
    today = today or dt.date.today().isoformat()
    planning = planning or own_planning()
    my_marks = marks((planning / QUEUE.name).read_text(encoding="utf-8"))
    my_marks[session] = "✅"          # the close that calls this may not have landed its own row yet
    rc = 0
    for name, path in projects.items():
        qf = path / QUEUE
        if not qf.is_file():
            print(f"!! {name}: no queue at {qf}: hand over by hand (the docstring above says how)", file=sys.stderr)
            rc = 1
            continue
        if pull and not dry:
            if _git(path, "status", "--porcelain", "--", QUEUE.as_posix()).stdout.strip():
                print(f"!! {name}: {qf} has uncommitted edits: commit or drop them, then run this again", file=sys.stderr)
                rc = 1
                continue
            p = _git(path, "pull", "-q", "--rebase", "--autostash")
            if p.returncode:
                print(f"!! {name}: git pull --rebase failed in {path}: {p.stderr.strip()}", file=sys.stderr)
                rc = 1
                continue
        text = qf.read_text(encoding="utf-8")
        go, notes = flips(text, me, session, my_marks)
        for n in notes:
            print(f"   {name}: {n}")
        if not go:
            print(f">> {name}: no ⏸ row waits on {me}:{session} alone")
            continue
        new = apply(text, go, me, session, commit, today)
        names = ", ".join(f"`{r.session}`" for r in go)
        if dry:
            print(f">> {name}: would turn {names} ⏸ → ⬜ (dry run, nothing written):")
            for r in go:
                print("   " + new.splitlines()[r.index])
            continue
        qf.write_text(new, encoding="utf-8")
        chk = subprocess.run([sys.executable, str(path / "PLANNING" / "check_planning.py")], cwd=path,
                             capture_output=True, text=True, timeout=120)
        if chk.returncode:
            qf.write_text(text, encoding="utf-8")
            print(f"!! {name}: its checker refuses the flip; left as it was:\n{chk.stdout}{chk.stderr}", file=sys.stderr)
            rc = 1
            continue
        msg = f"[{session}] hand-over from {me}: {', '.join(r.session for r in go)} ⏸ → ⬜"
        _git(path, "add", QUEUE.as_posix(), check=True)
        c = _git(path, "commit", "-q", "-m", msg)
        if c.returncode:
            print(f"!! {name}: commit failed: {c.stderr.strip()}", file=sys.stderr)
            rc = 1
            continue
        push = _git(path, "push", "-q")
        if push.returncode:
            if _git(path, "pull", "-q", "--rebase").returncode or _git(path, "push", "-q").returncode:
                print(f"!! {name}: committed but not pushed ({path}): pull --rebase, take main's side of the "
                      f"queue, redo the flip, push", file=sys.stderr)
                rc = 1
                continue
        sha = _git(path, "rev-parse", "--short", "HEAD").stdout.strip()
        print(f">> {name}: {names} ⏸ → ⬜, pushed ({sha})")
        print(f">> a session of {name} running on this machine (ListAgents)? SendMessage it: "
              f"\"{', '.join(r.session for r in go)} can run: {me}:{session} "
              f"{'merged as ' + commit if commit else 'closed'} ({name} {sha})\"")
    return rc


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("list")
    c = sub.add_parser("check")
    c.add_argument("--no-fetch", action="store_true", help="read the linked clones as they are")
    h = sub.add_parser("handover")
    h.add_argument("session")
    h.add_argument("--commit", default="", help="the merged commit the waiting rows should name")
    h.add_argument("--dry-run", action="store_true")
    h.add_argument("--no-pull", action="store_true")
    for p in (c, h):
        p.add_argument("--planning", type=Path, default=None, help=argparse.SUPPRESS)
    a = ap.parse_args(argv)
    if a.cmd == "list":
        for name, path in links().items():
            print(f"{name}\t{path}\t{'ok' if (path / QUEUE).is_file() else 'no queue there'}")
        print(f"(this project, as their queues name it: {LINK_NAME})")
        return 0
    if a.cmd == "check":
        found = check(a.planning, fetch=not a.no_fetch)
        for rule, msg in found:
            print(f"WARN {rule}: {msg}")
        print(f"linked: {len(found)} warning(s)")
        return 0
    return handover(a.session, a.commit, a.dry_run, not a.no_pull, a.planning)


if __name__ == "__main__":
    sys.exit(main())
