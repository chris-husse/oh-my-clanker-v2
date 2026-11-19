---
name: record-decision
description: "Record a ruling of the owner in the one log the moment it is made, in any flow (brainstorm, design, plan, implementation, audit, a review, a question file's answer), through `just decisions add-decision`. Edits no page; /apply-decision does that. Used by the AI whenever the owner has ruled, and for the agreement of /answer-doubt's two answers from /design on (Automated), never on the owner's word."
---

# Record a decision

The owner rules; the AI records. This skill is not run on the owner's word: the AI runs it itself, the moment the
owner has ruled, in whatever flow the ruling came up. A question answered during a brainstorm, `/design`, a plan,
an implementation task, an audit, a review, or an answer to a question file's question that affects a rule or the
design is a decision the moment it is answered (D5). Its callers: `/pose-questions` after each answer,
`/answer-doubt` for a page that lags a rule and, from `/design` on, for the agreement of its two answers (both
`Automated` entries), `/review-screens` for a ruling of a round, and any flow where the owner rules in passing, a
remark in a conversation included. Recording is not a step the owner
authorizes, so it needs no lifecycle word; inside `/design`, `/implement` or `/audit` it is part of that skill's work.

It writes one entry into the log, `docs/reviews/design-decision-log.md`, through the decision tool; the entry, the
names `Affected` takes and the question file are in `src/tools/decision-log/FORMAT.md`; read it first. The binding
description is `docs/superpowers/specs/2026-11-12-guard-docs-through-decision-log-design.md` (§4, §7). It edits no
guarded page (`docs/architecture`, `docs/design`, `docs/screens`, `docs/stories`): `/apply-decision` does that. Until
the entry is applied, the branch's `just verify` is red, on purpose (D6). It spawns no agent; inside `/design`,
`/implement` or `/audit`, any agent a flow runs takes the model and effort `just omc models <role>` prints.

**Shell.** Variables do not survive between commands: begin every command with
`ROOT=$(git rev-parse --show-toplevel)` and run it in a subshell, `(cd "$ROOT" && …)`. The texts of an entry go
into shell variables set with single quotes or a single-quoted heredoc (`<<'EOF'`), so that a backtick or a `$` in
the owner's words is not read by the shell, and are passed in double quotes.

**Talking to the owner.** This skill talks to him rarely: one question when a ruling can be read two ways, and the
report. When one reply rules several things, each is its own entry, and the report opens with progress, done of
total (`Recorded 2 of 3; ahead: the cash-count ruling`). Every question shows what each option concretely produces,
never a bare label. A long message that asks questions ends with every question repeated as a numbered list, same
numbers, one line each with the recommended default.

## 1. Input

- The ruling in the owner's words, as he gave it: his own sentence, or a picked option he confirmed (`ok` to a
  batch of `/pose-questions` confirms each picked answer in it). For an `Automated` entry, the docs' reading or the
  answer `/answer-doubt`'s two answers agreed on, as that skill words it.
- Its context: what was asked, what was wrong, the passages it was asked about.
- Where it came from: a question of a question file (`docs/reviews/<date>-<branch-slug>-<n>.md`, `### Q<k> …`), an
  item of a review file, a section of a record (`docs/superpowers/specs/…`), or a remark in a conversation.

Look first whether the log already holds it: `(cd "$ROOT" && just decisions list)`, and `just decisions show <n>`
for a candidate. A ruling already recorded is not recorded again. A ruling that changes an entry no commit ever held
(recorded in this worktree since its last commit) changes that entry: `just decisions update <n> --decision …` (and
any other field), or `just decisions remove <n>` when the owner withdraws it, once no file names it any more. A
ruling that changes a committed entry gets a new entry whose `Context` names the earlier one (`replaces decision
41`); the committed entry is never changed (the tool refuses it), and `/apply-decision` applies it with
`--affected ""` so that only the new one reaches the pages.

## 2. Context and Decision

Separate the two. `Context` is why: what was asked, what was wrong. `Decision` is what now holds, in one to three
sentences. Both are the owner's words, cleaned up, never added to: no reason, no scope and no case he did not give.

Write them in his vocabulary, the words of the theme files: read the vocabulary rules,
`(cd "$ROOT" && sed -n '/^### T20.12 /,/^### T20.13 /p' docs/design/T20-cross-cutting-principles.md)`, and the
rules the ruling touches (`grep -n '<word>' docs/design/T*.md`); the root `AGENTS.md` says the rule
wins where a page disagrees. Say what a thing is called in the pages, never a coined shorthand. A story id or scene id
written plainly is linked by the tool.

Missing context, or a ruling that can be read two ways, is one question to the owner at once, while he has the
context, with what each reading produces; never a guess. This question is not one for `/answer-doubt`: only he can
say what he meant.

## 3. Automated

- `false` (the default, no flag): the owner's ruling, in his own words or as a picked option he confirmed.
- `--automated`: only for a decision the owner did not rule, in two cases. Settled by the docs: a rule carried into
  a page that lagged it, a lag `/derive-scenarios` found; the docs ruled. Or, inside `/design`, `/implement` or
  `/audit` (the autonomous run, O3 of `docs/superpowers/specs/2026-11-18-omc-session-review-terminal-tab-names-design.md`),
  ruled by the agreement of `/answer-doubt`'s two answers (its step 6): its `Context` says so, in the words "ruled by
  the agreement of `/answer-doubt`'s two answers", its `Decision` is the agreed answer, its `Source` the question of
  the run's question file. `just decisions list` shows the owner every such entry at the audit.

An owner's ruling is never `--automated`, however small.

## 4. Title

One line, the gist of the decision, in the style of the log's headings (`Expenses need a photo`): what now holds,
not what was asked.

## 5. Affected

The best guess of what the decision reaches, in the names of FORMAT.md ("The names `Affected` takes"): a rule
`R9.3-2`, a subtheme or theme `T9.3`, a story `W9.2`, a scene `shift.expense`, a view `views/shift_expense`, a
component `expense_row`, a guarded file by its vault path `architecture/objects/port.yaml`, a heading of a guarded
page `architecture/operations.md#Expenses`. Find them with

```bash
ROOT=$(git rev-parse --show-toplevel); (cd "$ROOT" && grep -n '^#' docs/design/T*.md)
ROOT=$(git rev-parse --show-toplevel); (cd "$ROOT" && grep -rn '<word>' docs/stories docs/architecture docs/screens)
```

and read the candidates. The real set is `/apply-decision`'s, which replaces this one: a guess is fine, an empty set
is fine (no `--affected`), an invented name is not, and the tool refuses it. Names are comma-separated, so a heading
named here holds no comma.

## 6. Source

Where the decision came from, always a heading, as a vault path (relative to `docs/`) and the heading's text:

- a question of a question file: `reviews/<question file>.md#Q3 <title>`;
- an item of a review file: `reviews/<review file>.md#<item heading>`;
- a section of a record: `superpowers/specs/<record>.md#<section heading>`;
- a remark in a conversation: no `--source`.

The tool writes it as a link and refuses a file or a heading that does not exist.

## 7. Run it

```bash
ROOT=$(git rev-parse --show-toplevel)
TITLE='Expenses need a photo'
CONTEXT=$(cat <<'EOF'
Workers record expenses without proof and the owner cannot check them at close.
EOF
)
DECISION=$(cat <<'EOF'
Every expense carries a photo of the receipt; without one the row is a warning.
EOF
)
AFFECTED='R9.3-2, T9.3, W9.2, shift.expense, expense_row'
SOURCE="reviews/2026-11-12-guard-docs-through-decision-log-1.md#Q3 A worker's expense without a photo"
(cd "$ROOT" && just decisions add-decision --title "$TITLE" --context "$CONTEXT" --decision "$DECISION" \
  --affected "$AFFECTED" --source "$SOURCE")
```

Add `--automated` only as step 3 says; leave out `--affected` for an empty set and `--source` for a remark in a
conversation. The tool prints the id `<n>`, or refuses with `error: <why>` (an unknown name, a heading that does not
exist) and writes nothing: fix the name or the heading (or drop a name you cannot place) and run again. Read the
entry back:

```bash
ROOT=$(git rev-parse --show-toplevel); (cd "$ROOT" && just decisions show <n>)
```

and check that `Context` and `Decision` say what the owner said. A wrong entry no commit ever held is corrected with
`just decisions update <n>`; a committed one is not edited: record a new one that replaces it (step 1).

## 8. The question file

When the source is a question of a question file and its status line is still `open` or `answered`, it becomes the
entry's number:

```
**Status.** decision <n>
```

(`open` → `answered` → `decision <n>`, FORMAT.md). A status already `decision <n>` is left as it is: a follow-up
ruling recorded with the same `Source` keeps the first entry's number there. Change only that line of that block; the
question file is not a guarded page.

## 9. Report, commit nothing

Commit nothing (P15): the flow's next commit carries `docs/reviews/design-decision-log.md` (and the question file);
`/apply-decision` commits the log whole with its pages. Report

```
decision <n> recorded: <title>
```

and that `just verify` stays red until it is applied (D6): `just decisions pending` names it until it
is applied with `/apply-decision <n>`: by an apply task of the plan when it was recorded before implementation
(`/design`'s `harden` folds it into the record first), or by `/review-decisions` (when it runs: the root `AGENTS.md`).
Then go back to the flow that called this skill.

## Never

- Never edit a guarded page; `/apply-decision` does that.
- Never edit the log by hand; it is written only through `just decisions`.
- Never change a committed entry; a wrong one gets a new entry. An entry no commit ever held changes only through
  `just decisions update` or `remove`.
- Never record a ruling the owner did not give, or add to his words what he did not say; the one exception is an
  `Automated` entry of step 3 (the docs' reading, or the agreement of `/answer-doubt`'s two answers from `/design`
  on), which says so in its `Context`.
- Never pass `--automated` for an owner's ruling.
- Never wait for the owner's word to record a ruling he gave; never ask him whether to record it.
- Never commit; never start `/apply-decision` on your own.
