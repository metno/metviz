---
name: queue-status
description: Say in a few lines what waits on whom right now - the next prompt of each slot, what is running, the pull requests waiting for a merge word, the checks only the owner can make and how old each is. Reads only, in the checkout it is run in. Use when the owner asks what is next, what is owed or what they should do now; not after a gap of days (that is /catch-up).
---
# Queue status (`PLANNING/WORKFLOW.md` §1, §3)

Read only: no worktree, no commit, no memory note. If `git log -1` here is days old, or the session
start said this checkout is behind, say so first and offer `/catch-up`: an old checkout answers with
an old queue.

1. `git fetch origin`, then `scripts/session.sh next`: each slot's next prompt, or that it is empty
   and the next session is a planning session.
2. `python3 PLANNING/check_planning.py --live`: keep every warning; each one is something for the
   list below.
3. From `PLANNING/TODO_session_sequence.md`: the ▶ rows (who, since when); the ⏸ rows and what each
   waits on; *The owner's list* and §3, each item with **its age in days** from the date it carries;
   *Open ends* with a date that has come.
4. `gh pr list --state open`: for each, whose session it is and whether it waits for the owner's word
   to merge.
5. Check two of those answers against the thing itself before saying them (a ▶ row whose worktree is
   gone; a PR the queue calls open that has merged).

Report, in this order and nothing else:
- **Yours to do**: the merge words owed, the checks of §3 (oldest first, each with its one command),
  the questions a session is waiting on.
- **To paste**: the next prompt of each free slot, by session name (`scripts/session.sh next` prints
  the text).
- **Running**: each ▶ row in a line.
- **Stale**: anything the files say that the check of step 5 contradicted, with the fix a planning
  session would make. Change nothing yourself.
