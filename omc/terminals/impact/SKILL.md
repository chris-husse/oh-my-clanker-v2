---
name: impact
description: "Read what main brought between two merge-bases against what the branch touches: each overlap a lag or a conflict; reads and changes nothing."
---

# impact

A terminal of the `omc/` pipeline. It runs in a fresh subagent and never speaks to the owner: after a rebase onto
`main` it reads what `main` brought between the old merge-base and the new one against what the branch touches,
sorts every overlap into a lag or a conflict, and ends with one `OUTCOME` line, which is its whole answer. It reads
and returns: the conflicts as questions, the lags as data. What becomes of them (a question asked and its ruling
recorded, a lag folded into the record or followed in the code) is the orchestrator's.

**Inputs** (in the prompt, one per line). `Root:` the worktree. `old_base`: the old merge-base. `new_base`: the new
merge-base. `phase: design` or `phase: audit`: the phase that rebased, which says where a lag has to follow (below).

`old_base` is taken as given (it is the mark `.cache/omc/impact`, the oldest merge-base whose impact is pending, as
the rebase reported it): `<old base>` below; `new_base` is `<new base>`. The mark is the orchestrator's to remove,
never this terminal's.

**It reads and changes nothing.** It edits no file, changes no guarded page, writes no entry and no question file,
commits nothing, and runs no build, no test and no gate. Its only `just` commands are `just decisions list` and
`just decisions show`.

**Shell.** Variables do not survive between commands: run each in the root given, `(cd <root> && …)`; a value a
command printed is written out in the next one.

## 1. Nothing came in

`<old base>` equal to `<new base>`: `main` brought nothing, the outcome `none` at once. Otherwise what `main`
brought, in short:

```bash
(cd <root> && git diff --stat <old base> <new base> -- docs/reviews/design-decision-log.md docs/architecture docs/design docs/screens docs/stories ':!docs/screens/shots')
```

It prints nothing: `main` changed no decision and no guarded page, the outcome `none` at once.

## 2. What main brought

```bash
(cd <root> && git diff <old base> <new base> -- docs/reviews/design-decision-log.md docs/architecture docs/design docs/screens docs/stories ':!docs/screens/shots')
```

The log's part is the entries `main` recorded, applied and trimmed between the two merge-bases; the rest is the
guarded pages it changed (the shots aside).

## 3. What the branch touches

- **Its entries**: `just decisions list`, and `just decisions show <n>` for each. After the rebase's trim the log
  holds the branch's entries and no other.
- **Its record and plan**: the `docs/superpowers/specs/*-design.md` and `docs/superpowers/plans/*-plan.md` the branch
  added since `<new base>`, and their rows in the section "Decisions and the pages they change":

  ```bash
  (cd <root> && git diff --name-only --diff-filter=A <new base> -- 'docs/superpowers/specs/*-design.md' 'docs/superpowers/plans/*-plan.md')
  ```

- **Its changed scenarios and code**:

  ```bash
  (cd <root> && git diff --name-only <new base> -- test/e2e src)
  ```

## 4. Lag or conflict

Every overlap is one of two:

- **LAG**: the branch only has to follow a rule or a page `main` changed. A file overlap alone misses one: a rule
  `main` changed that the branch's new code or scenarios depend on is a lag too, though no file of the branch
  changed with it.
- **CONFLICT**: `main`'s ruling and the branch's disagree (an entry of the branch, a section of the record, a
  scenario or code that holds the other rule).

Where a lag has to follow, by phase. With `phase: design` (before implementation) the record's section that has to
follow it, or, with no record yet, the entry of the branch it reaches: nothing else is changed there. With
`phase: audit` the scenario, the code or the entry, file and symbol.

One block per item, numbered by kind:

```text
LAG 1
main's side: <the entry, or the page and its heading>
the branch's side: <the entry, the record's section, the scenario or the code: file and symbol>
what has to follow: <what changes, and where>

CONFLICT 1
main's side: <the entry, or the page and its heading>
the branch's side: <the entry, the record's section, the scenario or the code: file and symbol>
question: <the question, in one sentence>
options:
- <option>: <what it produces>
- <option>: <what it produces>
pick: <the option it would pick, and why>
```

Nothing overlaps: the outcome `none`.

## The outcome

The report above the line is prose for the orchestrator: the two merge-bases, what `main` brought in a line or two, then every `LAG` and `CONFLICT` block, lags first. The last line
is one of:

```text
OUTCOME {"outcome": "none"}
OUTCOME {"outcome": "found", "lags": 2, "conflicts": 1}
OUTCOME {"outcome": "failed", "reason": "fatal: bad object <old base>"}
```

`lags` and `conflicts` count the blocks above it. A conflict is never settled here, and it is not a `needs_user` of
this terminal: it is a `CONFLICT` block, and `found` carries it to the orchestrator. `failed` is a merge-base git
cannot read.

## Never

- Never edit a file: no guarded page (a `.md` under `docs/architecture`, `docs/design`, `docs/screens` or
  `docs/stories`, or `port.yaml`), no record, no plan, no scenario, no code.
- Never write the log or an entry, never record a decision, never write a question file, never commit.
- Never settle a conflict or follow a lag: both are returned.
- Never build or test: no `just check`, `just verify`, `just build`, `just wiring-tests`, no gate.
- No `just` command but `just decisions list` and `just decisions show`.
- Never start an agent or a skill that starts one or that talks to the owner: the `OUTCOME` line is the whole answer.
