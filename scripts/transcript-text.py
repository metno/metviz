#!/usr/bin/env python3
"""transcript-text.py — distil Claude Code transcripts into text a harvest session can read.

A transcript (~/.claude/projects/<folder>/<id>.jsonl) is mostly tool output: build logs, file dumps,
search results. What a harvest needs from it is small: what the owner typed, what the agent told
them, the questions that were asked and how they were answered, and what the sessions said to each
other. This prints exactly that and leaves the rest out; at one adoption 70 MB of transcripts became
450 KB of text, a few minutes' reading.

  scripts/transcript-text.py <file.jsonl | folder>… [--out <dir>] [--owner] [--max <chars>]

  --out <dir>   where the .txt files go (default: a new temporary directory, printed at the end).
                Refused inside a git checkout unless git ignores it: a transcript is read once and
                never committed (the kit's docs/adopting.md), and neither is its distillate.
  --owner       only what a person typed, the questions put to them and their answers: the first
                thing to read, and usually a page or two.
  --max <n>     cut any one message at n characters (default 20000; 0 = no cut).

Each message is one block: `### [<UTC time>] <WHO>` and its text. WHO is OWNER (typed by a person),
AGENT (the agent's prose), ASK and ANSWER (a question form and what was ticked), PEER (a message
from another session or a subagent's report), SUMMARY (the text a compaction left behind), SENT
(what this session told another one, or the brief it started one with). Standard library only;
reads only; prints paths, counts and sizes, never contents.
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
import tempfile
from pathlib import Path

# tool calls whose input is itself something said: a message, a brief, a plan, a recap
SAID_BY_TOOL = ("SendMessage", "send_message", "start_session", "ExitPlanMode", "wrap_up")
ANSWERED = ("Your questions have been answered", "User has answered", "answered your questions")
NOISE_PREFIXES = ("<system-reminder>", "<task-notification>", "<local-command", "<command-name>",
                  "<command-message>", "Caveat:", "[Request interrupted")


def blocks(content) -> list[tuple[str, str]]:
    """(kind, text) for each part of a message that somebody said."""
    if isinstance(content, str):
        return [("text", content)]
    out: list[tuple[str, str]] = []
    for b in content or []:
        if not isinstance(b, dict):
            continue
        kind = b.get("type")
        if kind == "text":
            out.append(("text", b.get("text", "")))
        elif kind == "tool_use":
            name, given = b.get("name", ""), b.get("input", {})
            if name == "AskUserQuestion":
                out.append(("ask", json.dumps(given, ensure_ascii=False)))
            elif any(name.endswith(t) for t in SAID_BY_TOOL):
                out.append(("sent", f"({name}) " + json.dumps(given, ensure_ascii=False)))
        elif kind == "tool_result":
            c = b.get("content")
            text = c if isinstance(c, str) else " ".join(
                x.get("text", "") for x in (c or []) if isinstance(x, dict) and x.get("type") == "text")
            if any(a in text for a in ANSWERED):
                out.append(("answer", text))
    return out


def who(role: str, kind: str, text: str) -> str | None:
    """The label of one block, or None for what nobody said (reminders, notifications, wrappers)."""
    if kind == "ask":
        return "ASK"
    if kind == "answer":
        return "ANSWER"
    if kind == "sent":
        return "SENT"
    if role == "assistant":
        return "AGENT"
    if text.startswith("This session is being continued from a previous conversation"):
        return "SUMMARY"
    if "sent a message:" in text[:120] or text.startswith("Background (from the session that started"):
        return "PEER"
    if text.startswith(NOISE_PREFIXES):
        return None
    return "OWNER"


def distil(path: Path, owner_only: bool, cut: int) -> tuple[str, dict[str, int]]:
    out: list[str] = []
    counts: dict[str, int] = {}
    with path.open(encoding="utf-8", errors="replace") as f:
        for line in f:
            try:
                rec = json.loads(line)
            except ValueError:
                continue
            role = rec.get("type")
            if role not in ("user", "assistant") or rec.get("isSidechain"):
                continue                      # a subagent's own turns: its report comes back as PEER
            when = str(rec.get("timestamp", ""))[:16]
            for kind, text in blocks((rec.get("message") or {}).get("content")):
                text = text.strip()
                label = who(role, kind, text) if text else None
                if label is None or (owner_only and label not in ("OWNER", "ASK", "ANSWER")):
                    continue
                if cut and len(text) > cut:
                    text = text[:cut] + f"\n[… cut at {cut} of {len(text)} characters]"
                out.append(f"\n### [{when}] {label}\n{text}\n")
                counts[label] = counts.get(label, 0) + 1
    return "".join(out), counts


def refused_out(out: Path) -> str | None:
    """Why this output directory is not acceptable, or None. Inside a checkout it must be ignored."""
    probe = out
    while not probe.exists() and probe != probe.parent:
        probe = probe.parent               # the nearest folder that exists: --out may be several levels new
    top = subprocess.run(["git", "-C", str(probe), "rev-parse", "--show-toplevel"], capture_output=True, text=True)
    if top.returncode != 0:
        return None                           # not in a repository at all
    ignored = subprocess.run(["git", "-C", top.stdout.strip(), "check-ignore", "-q", str(out.resolve())])
    if ignored.returncode == 0:
        return None
    return (f"{out} is inside the checkout {top.stdout.strip()} and git does not ignore it: a transcript's text "
            "is never committed. Pick a directory outside the repository (or an ignored one).")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("sources", nargs="+", help="transcript .jsonl files, or folders holding them")
    ap.add_argument("--out", help="directory for the .txt files (default: a new temporary one)")
    ap.add_argument("--owner", action="store_true", help="only what a person typed, the questions and the answers")
    ap.add_argument("--max", type=int, default=20000, dest="cut", help="cut one message at this many characters (0 = no cut)")
    a = ap.parse_args()
    files: list[Path] = []
    for s in a.sources:
        p = Path(s).expanduser()
        if p.is_dir():
            files += sorted(p.glob("*.jsonl"))
        elif p.is_file():
            files.append(p)
        else:
            print(f"!! no such file or folder: {s}", file=sys.stderr)
            return 2
    if not files:
        print("!! no .jsonl transcript in what was named", file=sys.stderr)
        return 2
    out = Path(a.out).expanduser() if a.out else Path(tempfile.mkdtemp(prefix="transcript-text-"))
    why = refused_out(out)
    if why:
        print(f"!! {why}", file=sys.stderr)
        return 2
    out.mkdir(parents=True, exist_ok=True)
    for f in files:
        text, counts = distil(f, a.owner, a.cut)
        name = f"{f.parent.name.strip('-')[-48:]}__{f.stem[:8]}{'.owner' if a.owner else ''}.txt"
        (out / name).write_text(text, encoding="utf-8")
        said = ", ".join(f"{k} {v}" for k, v in sorted(counts.items())) or "nothing said"
        print(f"{name}: {f.stat().st_size:,} bytes -> {len(text.encode('utf-8')):,} ({said})")
    print(f">> {len(files)} transcript(s) in {out}. Read them once, write what counts into its home, and delete this folder.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
