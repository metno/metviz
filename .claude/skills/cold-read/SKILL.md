---
name: cold-read
description: Dry-run the cold test before a plan is reported - a reader that holds only the files checks the queued prompts and their plans against the code, and reports what is wrong, missing, contradictory or dangling. Use at the end of a planning or adoption session before the report, and before a prompt is pasted for the first time.
argument-hint: [session …]
---
# Cold read (`PLANNING/WORKFLOW.md` §4, step 11)

Sessions: $ARGUMENTS (none named: the ⏭ row of each slot, then a lighter pass over the other open rows).
You wrote these plans, so you cannot test them: you read what you meant, not what the file says. A
reader that holds only the files finds in minutes what three sessions read past. This is the dry run
of the test; the test itself is still the first prompt a fresh session pastes.

1. **Commit first.** The reader reads the worktree as it is: push what you have, so a finding cites a
   line that exists.
2. **Start a reader that knows nothing of this session**: a subagent with a fresh context (a cheaper
   model is fine), or, where none can be started, a new session the owner opens with the brief below.
   Never yourself, and never a fork of this conversation.
3. **Its brief** (give the worktree's path and the sessions; nothing of what you decided or why):
   - It is **read-only**: it edits nothing, builds nothing and runs no suite. It may run
     `python3 PLANNING/check_planning.py`, `scripts/session.sh next`, `PLANNING/queue.py prompt
     <session>`, searches and file reads.
   - For each session it pretends to be the fresh session that pastes the prompt: it reads
     `CLAUDE.md`, the skill the prompt invokes, the prompt, the plan's sections and the records the
     prompt names, and nothing else first.
   - Then it **checks every claim against the thing itself**: paths, line numbers, names and counts
     in the code; whether each command would run as written (does the wrapper pass that variable?
     does that directory hold what the command expects?); numbers that disagree between two files,
     or are impossible as stated.
   - It reports four kinds of finding, most serious first, each with the document's line **and** the
     evidence: **wrong** (the code contradicts it); **missing** (what it would have to ask, and at
     which step); **contradiction** (two documents disagree; a "Touch only" list does not cover a file
     the scope needs; the scope breaks a lane; two prompts that are both next collide on a machine);
     **broken reference** (a section, file, record, session or memory note that is not there).
   - It ends with what it checked and found correct, a line each, and what it could not verify
     without building: its coverage is part of the answer.
4. **Check each finding yourself** before acting on it: the reader can be wrong too.
5. **Fix it in the files**: the plan, the prompt, the queue, a record that is still in the PR that
   proposes it. Never in a memory note, and never by telling the next session. What you decide not
   to fix, you list with the reason.
6. **Say what it found** in the PR and in your report: how many, of which kind, all fixed or not. A
   plan that was read cold and came back clean says so too.
