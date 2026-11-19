---
name: architecture
description: "Read the branch's code against docs/architecture and against the code main brought."
---

# architecture

A terminal of the `omc/` pipeline. It runs in a fresh subagent and never speaks to the owner: it reads the branch's
code against the technical design, `docs/architecture/`, and against the code `main` holds around what the branch
touches, and ends with one `OUTCOME` line. It reads what no other terminal reads: `conformance` holds the code to the
record and the decisions, `scenarios-review` the scenarios to their guide, while this one holds the code to the pages
it must follow whether or not the branch has a decision, and to the code it now sits beside. It fixes nothing: a
finding in code is the task terminal's, run by the orchestrator with it; a finding that needs a ruling goes back in
the outcome, never settled here.

**Inputs** (in the prompt, one per line). `Root:` the worktree. `record:` the record's path,
`docs/superpowers/specs/<date>-<slug>-design.md` (read for why the code is as it is; where the record chose against a
page, that choice is the finding's subject).

**It reads and changes nothing.** It edits no file, changes no guarded page (a `.md` under `docs/architecture`,
`docs/design`, `docs/screens` or `docs/stories`, or `port.yaml`), writes no entry and no question file, commits
nothing, and runs no build, no test and no gate. It reads with `git`, `grep` and the files themselves.

**Shell.** Variables do not survive between commands: run each in the root given, `(cd <root> && …)`; a value a
command printed (the merge-base) is written out in the next one.

## 1. The branch's code

```bash
(cd <root> && git merge-base HEAD origin/main && git diff --stat $(git merge-base HEAD origin/main) -- src/)
```

The first line is the merge-base. No path under `src/`: say "no code change; nothing to review" in the report, and
the outcome is `clean`. Otherwise read `git diff <merge-base> -- src/`, and each changed file whole where the diff
alone does not show what a function reads, writes or calls.

## 2. Against `docs/architecture/`

- **`docs/architecture/README.md` first**: its table "The pages" says which page holds what. From it, the pages of
  the modules, tables, operations and components the diff touches (the domain core, the app, the server, the schema,
  the API, the protocol, the replica, the books, the shifts, the tasks, a component, an object's page, testing),
  each read at the headings the diff reaches.
- **`docs/architecture/implementation-guide.md`**, whole: the rules code follows. Never a whole-table read: rows by id
  or through a search over indexed columns, never a table filtered in code and never a table sent to the client; every
  table keyed by its documented primary key; a body reads and writes through its operation's transaction, and nothing
  nests. Every query the diff adds or changes is read against it, with the indexes of `data-model.md`.

For each change ask: does it do what the page says this part does, in the place the page puts it (the layer, the
package, the seam), through the doors the page names, with the names, errors and contracts the page fixes? Code that
is right where the page lags (a page that does not yet say what the code rightly does) is a guarded-page finding:
reported as such; never fixed here.

## 3. Against the code `main` brought

The branch was squashed and rebased onto `origin/main` before this review, so `git log --stat <merge-base>..origin/main`
is empty: what `main` brought is in the code at the merge-base. Read it around each symbol the branch touches:

```bash
(cd <root> && git grep -n '<symbol>' <merge-base> -- src/ && git show <merge-base>:<path>)
```

- its callers and its callees as `main` has them, and the helpers beside it: a helper, a type or a pattern `main`
  holds that the branch duplicates, bypasses or reimplements is a finding;
- a function, a table or an operation the branch relies on whose meaning `main` changed (it builds and its tests
  pass, but it no longer does what the branch's code assumes);
- the conventions of the module as `main` writes them now (errors, names, the order of a body's steps), where the
  branch's code follows an older form.

## 4. Findings

One block per finding, numbered, in the report:

```text
FINDING 1
severity: Critical | Important | Minor
where: <file>:<line>
checked against: <the page and its heading, or <path> at the merge-base and its symbol>
what: <what differs, in one or two sentences, and the fix>
fix: code | guarded page | ruling
```

`fix` says whose the fix is: `code` (the task terminal's); `guarded page` (the page must change: never fixed by
editing the page, it needs a ruling); `ruling` (the code and the page disagree and neither is plainly right).
**Critical**: a rule of the implementation guide broken (a whole-table read, a read without its key, a nested
transaction), a layer or a seam crossed that a page forbids, code that breaks what `main`'s code relies on.
**Important**: code that contradicts a page's structure or contract, a helper of `main` duplicated or bypassed, a
meaning `main` changed that the branch's code still assumes, a page that lags behind code that is right. **Minor**:
naming, placement, an older form of a convention.

## The outcome

The report above the line is prose for the orchestrator: the code read, the pages read and the symbols looked up at
the merge-base, then every `FINDING` block, Minor ones included. No Critical or Important finding is `clean` (Minor
alone is clean, and listed). The last line is one of:

```text
OUTCOME {"outcome": "clean"}
OUTCOME {"outcome": "findings", "critical": 1, "important": 0, "minor": 2}
OUTCOME {"outcome": "failed", "reason": "git merge-base HEAD origin/main: no merge-base"}
```

`critical`, `important` and `minor` count the `FINDING` blocks of each severity. A finding that needs a ruling is not
a `needs_user` of this terminal: it is a `FINDING` block, and `findings` carries it to the orchestrator.

## Never

- Never edit a file: no guarded page, no code, no scenario, no record.
- Never write the log or an entry, never record a decision, never write a question file, never commit.
- Never build or test: no `just check`, `just verify`, `just build`, `just wiring-tests`, no gate.
- Never start an agent or a skill that starts one or that talks to the owner: the report and the `OUTCOME` line are
  the whole answer.
