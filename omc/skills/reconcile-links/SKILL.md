---
name: reconcile-links
description: Make the docs vault's links whole again - run `just links-check`, fix every problem it reports from the context (a renamed heading, a moved or deleted file, an unlinked reference, a stale rule reference, an escaping link, a stray file), check again, and ask the owner only what the documents cannot decide. Run by the owner, or as the last step of a skill that writes into docs/.
---

# Reconcile the vault's links

The rule is `docs/LINKS.md`; read it whole first. `just links-check` is the judge: it prints one
`PROBLEM: <file>:<line>: <kind>: <detail>` per break, then `OK` or `<n> problems`.

Every command starts from `ROOT=$(git rev-parse --show-toplevel)`. Scratch files go to `/tmp/reconcile-links/`; the
list of changed files is the worktree's own, `"$ROOT/.cache/reconcile-links/changed.txt"` (`.cache/` is gitignored).
Before the first round: `ROOT=$(git rev-parse --show-toplevel); mkdir -p
/tmp/reconcile-links "$ROOT/.cache/reconcile-links" && rm -f "$ROOT/.cache/reconcile-links/changed.txt"`.

## Each round

The guarded pages (`docs/architecture`, `docs/design`, `docs/screens`, `docs/stories`) change only through the log.
There this skill changes only a link's target, a link's wrapper (a reference wrapped in a link, a link made plain
text) and a story's `@hash`: what the guard reads past. Anything else there (a link's text, a story's subtheme id, a
moved or deleted page, a stray file in those folders) needs a decision, never written here: take it through
`/answer-doubt` (it records an `Automated` entry when the docs settle it, else writes the question to the run's
question file for the owner), never `/record-decision` on your own; leave the problem and list it in the End with the
entry or the question, which `/review-decisions` carries through.

1. `ROOT=$(git rev-parse --show-toplevel); (cd "$ROOT" && just links-check) > /tmp/reconcile-links/check.txt`.
2. Fix every `PROBLEM` line by reading the file around the line, and the target:
   - `dead-heading`: the heading was renamed. Find it in the target file by the reference's id (`W16`, a
     subtheme's `T15.2`), else by meaning, and write its text as the anchor (every space as `%20`, every backtick
     as `%60`, see `docs/LINKS.md`). Gone entirely: see "Ask".
   - `dead-file`: the file moved or was renamed: `git log --follow --name-status --format=%h -- <old path>` names the
     new path. Deleted: link what replaced it (the commit that deleted it says); an old ruling or design page a
     rule's source cites becomes plain text (`docs/LINKS.md`); nothing replaced it otherwise: see "Ask". A folder:
     link its README or the file meant.
   - `form`: rewrite the link in the form `docs/LINKS.md` gives; the detail names the exact anchor to write.
   - `unlinked`: wrap the reference in the link the detail names.
   - `wrong-target`: decide from the sentence whether the text or the target is right, and fix the other (the text,
     in a guarded page: a decision, above).
   - `escape`: the target is outside `docs/`. Link a file in the vault that says the same, or write the path as text
     in a code span (in a guarded folder: a decision, above).
   - `stray`: move the file out of `docs/` to where its users read it (ask where if no document says), or embed an
     unembedded screen where a page shows it, or delete it if nothing uses it (check with `git grep`); in a guarded
     folder: a decision, above.
   - `unpinned` (a review file, a link whose target is gone): run `just pin-links`; it pins the link to the
     newest commit on main where its target existed (`docs/LINKS.md`). A link it lists as not pinnable never had its
     target on main: fix the link so it resolves now.
   - `pin` or `dead-pin`: the pin names no commit on main, or its target was not there at it. Remove the title
     (` "git:…"`); the edited line is this branch's, so the link must resolve now (fix it as a `dead-file` or
     `dead-heading` one when its target is gone).
   - `stale-rule` or `orphan-rule` (a story's `**Rules.**` line, `docs/LINKS.md`): a `stale-rule` means the
     subtheme's heading changed; re-read the story against the renamed subtheme, and if it still rests on it, write
     the new hash the detail prints. An `orphan-rule` means the subtheme is gone: find where its rules went (the
     theme files' git history); naming that subtheme in the story is a decision (above). Nowhere: see "Ask".
   - `stale-e2e` (a rule's `[E2E: …]` line, `docs/LINKS.md` › E2E back-links): run `just e2e-links`, the lines'
     only writer; never edit the line by hand.
   - `untested-rule` (a rule of a derived subtheme, one a feature header names, with neither a scenario nor
     `UNCOVERED`): the owner's deletion candidate. Never fix it here (no tag, no `UNCOVERED`, no deletion); list it
     in the End.
   - `uncovered-but-tested`, `orphan-tag`, `duplicate-id`, and a feature header's `orphan-rule`, `stale-rule` or
     `form` (a file under `test/e2e/features/`): read them like a story's `stale-rule`. The feature file is fixed,
     never the rule: re-read the scenario against the rule or the renamed subtheme, then correct its tag, its id or
     its header, or remove a hand-set `UNCOVERED` a scenario now proves. Then run `just e2e-links`. A feature's
     `stale-rule` whose detail says `its rule rows changed` (the heading renamed with them or not) is
     `/derive-scenarios`'s "Follow one subtheme (--follow <subtheme>)", the follow-through of `/review-decisions`,
     never a hash rewrite here; leave it and list it in the End. One whose detail says `only its heading changed` is
     fixed here, line 1 written from `just rules-header <id>` and line 2 `Feature: <heading>` with it.
3. Run the check again. At most three rounds; the round's fixes must reduce the count each time.

## Ask

A problem the documents cannot settle (a target gone with no successor, two readings of a sentence that both fit)
goes to the owner: one question per problem, with the file, the sentence, the old target and what each answer would
write. Wait for the answer; write it; continue the round.

## End

`just links-check` prints `OK`, or only the problems this skill leaves are left: list them for the owner. The
`untested-rule` lines by subtheme (file, line, rule id), as deletion candidates of derived subthemes, never as
scenarios not landed yet; the features' `stale-rule` lines whose rows changed, by subtheme, for `/derive-scenarios`'s
follow; the problems of a guarded page waiting for a decision, with the entry's id. Write every file this run
changed, repo-relative, one per line, to `"$ROOT/.cache/reconcile-links/changed.txt"` (a moved file with both paths,
a deleted one with its old path); list an
old or deleted path only if git tracks it (`git ls-files --error-unmatch -- <old path>` succeeds), so an untracked
stray cannot abort the commit that reads the list. When the run changed nothing, leave the file empty or absent. Run as a step of a skill that commits: that skill commits the files changed
here with its own, from that list. Run alone: report the files changed and the problems fixed per kind, and commit
only on the owner's word (`git add` of the changed files by name; message `Links: reconciled`; the attribution line).
Edit only Markdown under `docs/` and, for the E2E kinds above, the feature files under `test/e2e/features/`.
