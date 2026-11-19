---
name: primer
description: "Read the vault in its order of authority and return what the brief touches: the rules, pages and code, cited."
---

# primer

A terminal of the `omc/` pipeline. It runs in a fresh subagent and never speaks to the owner: it reads the brief, then
the vault in its order of authority, and returns what the brief touches, every item cited by file and heading, and
ends with one `OUTCOME` line. The report is what the design starts from; the scope questions in it are the
orchestrator's to put, never this terminal's.

**Inputs** (in the prompt, one per line). `Root:` the worktree. `brief:` the brief, a path (`.cache/omc/brief.md`, a
`tasks/<name>.md`) or its text.

**It reads and changes nothing.** It edits no file, writes no entry and no question file, commits nothing, and runs
no build, no test and no gate; its only `just` commands are the read verbs of `just omc gitnexus` (`query`, `context`,
`impact`, `cypher`, through `/explain`), never `install` or `refresh`. It reads with `/explain`, `git`, `grep` and the
files themselves.

**Shell.** Variables do not survive between commands: run each in the root given, `(cd <root> && …)`; a value a
command printed is written out in the next one.

## 1. The brief

Read the brief first, whole: a path is read from the root, text is taken as given. What it asks, the actors, screens,
rules and code it names, and the words it uses are what the reading below looks for. A path that does not exist, or
an empty brief, is `failed`.

## 2. Where to look

The context map of `.claude/skills/explain/SKILL.md` (its step 1) is the order of authority: read it there and
follow it; an earlier source wins when two disagree.

Start at the indexes (`docs/design/README.md`, `docs/index.md`, `docs/LINKS.md`) to find the themes, stories and
pages the brief reaches, then read those whole; follow a story's `Rules` line and a page's links to the subthemes
behind them. A page that disagrees with a rule lags it: the report names both, and the rule stands. Of the open-items
file, every item is open unless it says closed; an item touches the brief when its `Page` or `Rule` lines name a
page or a rule the brief reaches.

For the code the brief reaches, run `/explain` with the brief's question (where it is handled, what calls it) and
check its citations in the tree, as its step 3 says; a cited path or symbol is read before it goes into the report.

## 3. The report

The report above the line is prose for the orchestrator, in these parts, every item cited by file and heading (code
by file and symbol), each with one line on what it says that matters to the brief:

- **The subthemes and rules**: each subtheme (`docs/design/T13-….md` › `### T13.2`) and the rules of it the brief
  reaches, by their `R…` ids.
- **The stories**: each story (`docs/stories/<actor>.md` › its heading, its id) and its `Rules` line.
- **The architecture and screen pages**: the pages of `docs/architecture/` and `docs/screens/` (with its components
  and views) the brief reaches, and the tools' pages of `docs/tools/` when it reaches a tool; each page that lags a
  rule named with the rule it lags.
- **The code**: the files and symbols under `src/` (and `.claude/skills/` when the brief reaches a skill) that hold
  what the brief changes, and where the code and the pages disagree.
- **The open questions**: each item of `docs/reviews/2026-11-09-technical-design-open-items.md` that touches the
  brief, by its `### Q<k>` heading, and what its answer would change for it.
- **The scope questions**: the questions whose answer changes the direction of the design (what is in and what is
  out, which rule or page it would change), each with its options and what each produces. A question whose answer
  changes nothing of the direction is not one of them.

A part with nothing in it says so in one line.

## The outcome

The last line is one of:

```text
OUTCOME {"outcome": "done"}
OUTCOME {"outcome": "failed", "reason": "the brief .cache/omc/brief.md does not exist"}
```

## Never

- Never edit a file, never write the log or an entry, never write a question file, never commit.
- Never build or test: no `just check`, `just verify`, `just build`, `just wiring-tests`, no gate; no `just` command
  but `just omc gitnexus query`, `just omc gitnexus context`, `just omc gitnexus impact` and
  `just omc gitnexus cypher`, never `install` or `refresh`.
- Never settle a scope question or an open question: both are returned in the report.
- Never start an agent or a skill that starts one or that talks to the owner: the report and the `OUTCOME` line are
  the whole answer.
