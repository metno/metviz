---
name: adopt-project
description: Harvest the knowledge a project already carries from agentic coding into the kit's homes - decision records, memory notes, plans and queue rows, the State table - then test it with a fresh session. Use once, when the kit is installed into a project that an agent was already building (agent-session-kit's SETUP step 7c), or when a colleague brings their own agent history.
argument-hint: [project]
---
# Adopt a project's existing knowledge (`PLANNING/WORKFLOW.md` §4)

A planning session named `plan-adopt-<project>`. Read once, write into the homes, keep one home per
fact, and cite the source of everything you write. You build nothing.

1. **Inventory.** `scripts/adopt-inventory.sh` lists the sources: instruction files, each machine's
   auto memory and transcripts, branches and PRs, issues, roadmap and decision files. Memory and
   transcripts are filed under the folder a session *started* in: if the project was moved, renamed
   or put together from several clones, name each of those folders (`--also <folder or name>`), or
   the script finds only your own. Paste it into the plan's "What exists today". Ask the owner which
   sources still count and what is stale (§12 Q13), as numbered questions with a recommendation
   each; an answer already frozen in §12 is cited, not asked again.
2. **Decisions.** Every standing choice found in instruction files, old ADRs or transcripts (a store,
   a library ban, a public contract, a vocabulary, a deploy rule) becomes
   `PLANNING/decisions/D-<nnn>_<slug>.md` with its row in `DECISIONS.md`: `accepted` (merging this PR
   is the acceptance, §4 step 5), dated the day it was made when known, `decided-by` the owner, the
   source and the options not taken named in *Why*. A choice the owner no longer stands by is
   `rejected` with the reason, not silently dropped.
3. **Memory.** Lessons and corrections become `feedback_*` notes with *Why* and *How to apply*;
   where things live, `reference_*`; the owner's own habits, `user_<login>.md`. Each machine's auto
   memory comes in with `scripts/memory-repo.sh init <url> --import <dir>` (a clash is kept as a
   dated local copy: merge it by hand, delete the copy). Nothing the code shows; no secrets (the sync
   refuses them).
4. **Work in flight.** One plan per piece (§5), a row per session (§4 steps 7–8): an open PR's branch
   is a running session, ▶ with its author in *Who*; roadmap items are ⬜ rows or the owner's list;
   an issue enters by number (§4 step 2). An open PR the owner has parked goes on *The owner's list*
   with the date, which is also what stops the checker's L7 warning about it.
   **What an earlier session said is still to do is a claim.** The plan that indexes the harvest
   holds one table of them: the claim, how you checked it (the file and line on the default branch,
   or *reported* where it cannot be checked), and its home: a work package, the queue's §3, the
   owner's list, or "not a goal" with the record. Nothing becomes a row unchecked.
5. **The State table** says what runs where now, read from the running system by the command each
   row names in *Read with*: never from a note and never from the repo's version file. Add a row for
   each thing every session on the machine shares (an image, the host's packages, a link in the home
   directory). To read the working-state row, run the build and the suite in your own worktree: that
   is a measurement, not a build (§4 step 4), and it finds what the notes did not say.
6. **`CLAUDE.md`.** Keep the project's layout and build notes. Move the process rules the kit's
   section now covers out of it (two instructions that disagree are followed arbitrarily), and the
   standing choices into decisions, cited in a line each. The kit's section stays between its
   markers. Say *rewritten*, not *trimmed*, unless you measured it: citing the new records often
   makes the file longer, and the test in step 9 will catch the claim.
7. **Transcripts** are read, never committed. `scripts/transcript-text.py <folder> --out <a directory
   outside the repo>` keeps what was said and drops the tool output; read the `--owner` files first,
   their words are what a record cites. Distil a decision and its discarded options into the
   record's *Why* or the plan's "options not taken", and nothing else; then delete the text.
8. **Read it cold, then land it.** `/cold-read`: a reader that holds only the files checks the
   prompts you queued against the code, and you fix what it finds in the files. Then one docs-only
   PR `[plan-adopt-<project>] …`, the checker clean (from your branch `--live` does not report your
   own PR, so do not name it in the queue to quiet a warning), `scripts/ci-wait.sh`,
   left open for the owner to merge (§6.3; on their word, `/merge-pr <n>`); then the memory note and `scripts/memory-repo.sh sync`.
9. **Test, and it is worth more than the harvest.** A fresh session that holds **only** the
   installed files pastes the first ⏭ prompt, or runs `/catch-up` when nothing was queued: whatever
   it has to ask, or was told wrongly, is a gap in the files, fixed there and never remembered. Say
   in your report what that session will need that the files cannot give it (a merge, a look only
   the owner can take). Read its findings twice: once for this project, and once for the **kit**,
   because a gap in template text is every future install's gap too (agent-session-kit's SETUP
   step 9.3).
