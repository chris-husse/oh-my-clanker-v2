---
name: brainstorm
description: "apuntalo's brainstorm, seeded by just design or typed: prime, seed, brainstorm with the owner to the committed design doc; it never starts /design, which the owner types when he calls the design done. /brainstorm <step-id> enters at that step."
disable-model-invocation: true
---

# brainstorm

The owner's conversation of the `omc/` pipeline, before `/design`: from the brief to a committed design doc
(`docs/superpowers/specs/<date>-<slug>-design.md`), and nothing else. It writes the doc and records the owner's
rulings in the log; it edits no guarded page, no scenario and no code, and nothing in it builds, tests or runs a gate
(B16 of `docs/superpowers/specs/2026-11-16-defer-decision-application-to-implementation-design.md`): no `just check`,
`just verify`, `just build`, `just wiring-tests`. The binding description is
`docs/superpowers/specs/2026-11-18-omc-session-review-terminal-tab-names-design.md` › "`/brainstorm`"; the log and
the entry are `src/tools/decision-log/FORMAT.md`.

**The brief** is the argument: a file (`.cache/omc/brief.md`, which `just design` writes, or a `tasks/<name>.md`) or
the text typed. With no argument, or a step id, it is `.cache/omc/brief.md` when that exists; with none at all,
`primer` asks the owner for it.

**Where you are.** There is no run file. A skill started again, after a compaction or in a fresh session, begins at its
first step, and every step that is done skips itself on its tool's answer; "done" is read from the repository or a
record a tool wrote, never from what the session remembers. Whatever the step entered, `just omc enter brainstorm`
runs first (it writes `.cache/omc/current`, which puts this skill back into a compacted session; `/design` writes its
own marker over it). `/brainstorm <step-id>` enters at that step; `/brainstorm` alone, or with anything that is not
one of its step ids (the brief's path, a sentence), begins at `primer`, and that argument is the brief.

**`/design` is the owner's to start, never the session's.**

- `/brainstorm` never starts `/design` or any of its steps (harden, consistency, integrity, plan), whatever it
  reads: a committed doc, an approved design, the owner's "fine" or "looks good". Committing the doc and showing it to
  the owner is where it stops; its last message tells him, literally, to type `/design` when he calls the design done.
- Only the owner typing `/design` as a command starts it: the harness's `<command-name>/design</command-name>` in
  his turn. `/design` (or "design", "the design step") named in his prose (a question about it, a description of
  the flow, "then /design should…") is talking about it, never a start. When the session cannot tell which, it asks
  him and starts nothing.
- `just design` seeds `/brainstorm`, never `/design`, so the launch can no longer be mistaken for his start.
- `/design`'s own description and its first step say the same: entered by the owner's typed command only; a session
  in `/brainstorm` that finds itself about to run it stops and tells him to type it.

**Terminals and tools.** ▣ (a terminal) and ✓ (a tool check). A terminal is run as: `just omc models <role>` (the role
is written at each call), then one fresh agent, `subagent_type: general-purpose`, with that model where the harness
takes it (an empty model: the session's own, said in one line), its prompt exactly
`Read <root>/omc/terminals/<name>/SKILL.md and follow it. Root: <root>.` and then the inputs its step names, one per
line; `<root>` is the absolute path `git rev-parse --show-toplevel` prints. Its last line is
`OUTCOME {"outcome": "<word>", …}`: the step reads the word and the fields it names; the report above the line is prose
for this session, never parsed. Every terminal may also return `failed` (`reason`: told to the owner, who says whether
it runs again); an agent that ends without an `OUTCOME` line has failed.

**Talking to the owner.** This is his conversation (AGENTS.md, before `/design`): every question is asked there, one
at a time; a design doubt goes through `/answer-doubt` first, and a ruling is recorded through `/record-decision` when
he gives it. Every message opens with the skill and step and its place, `/brainstorm › seed (step 2 of 3)`. Every
option shows what it concretely produces, never a bare label, with the recommended one named; a long message that asks
questions ends with every question repeated as a numbered list, one line each with the recommended default. His
vocabulary: "the log", "an entry", "recorded", "applied", "the guarded pages", "the merge-base", "a question file",
"the record", "before implementation"; no coined compressions.

**Shell.** Variables do not survive between commands: begin every command with
`ROOT=$(git rev-parse --show-toplevel)` and run it in a subshell, `(cd "$ROOT" && …)`; a value a command printed is
written out in the next one. The log is written only through `just decisions` and `/record-decision`. A commit stages
its paths by name, `git add -- <path>…`, never `git add -A` or `git add .`, and its message ends with
`Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`.

## `primer` — read the work context and show it to the owner.

```bash
ROOT=$(git rev-parse --show-toplevel); (cd "$ROOT" && just omc enter brainstorm && just omc record)
```

Skip when `just omc record` finds one (exit 0): on to `brainstorm`.

▣ primer, role `orchestrator`: `brief: <the brief>` (its path, or the text). No brief at all: ask the owner for it
first. `done`, taken as reported: its report is shown to the owner, whole (the subthemes and rules, the stories, the
pages, the code, the open questions, the scope questions); then on to `seed`. Its scope questions are `seed`'s to ask.

## `seed` — take the owner's seed and scope answers.

Skip when `just omc record` finds one.

First the owner's own first thinking: what he has in mind for this work, asked open, before any option is put to him.
Then the scope questions whose answer changes the direction of the design (what is in and what is out, which rule or
page it would change): the primer's, and those his first thinking raises; a question whose answer changes nothing of
the direction is not asked. One at a time, each option with what it produces and the recommended one named. A scope
answer that rules on a rule or a guarded page is a design doubt: `/answer-doubt`, and `/record-decision` when he rules.
Then on to `brainstorm`.

## `brainstorm` — discuss the design with the owner until it converges.

Skip when `just omc record` finds one and the owner did not reopen the design (entering at it, `/brainstorm brainstorm`,
is reopening it): the last message below, and nothing else.

`superpowers:brainstorming`, inline in this session through the Skill tool, unmodified but for one override: it stops
at the approved, committed design doc, `docs/superpowers/specs/<date>-<slug>-design.md` (the branch's slug, committed
by name), and it never invokes `superpowers:writing-plans`; this skill ends instead. Its primer and seed are the two
steps above. Doubts in it go through `/answer-doubt`, rulings through `/record-decision`, in the conversation; the
entries stay uncommitted in the log until `/design` commits them.

✓ `just omc record` finds the committed doc; it finds none: the brainstorm is not done, said to the owner, and it goes
on. Found: the doc is shown to him, and the last message tells him, literally: "The design doc is committed. Type
`/design` when you call the design done; until then we go on here." Nothing follows: not `/design`, not any of its
steps, whatever he answers short of typing it.

## Never

- Never start `/design` or any of its steps (harden, consistency, integrity, plan): only the owner's typed `/design`
  does.
- Never a build, a test or a gate: no `just check`, `just verify`, `just build`, `just wiring-tests` (B16).
- Never edit a guarded page (a `.md` under `docs/architecture`, `docs/design`, `docs/screens` or `docs/stories`, or
  `port.yaml`), a scenario or code.
- Never write the log but through `just decisions` and `/record-decision`; never invent a decision the owner did not
  rule.
- Never `superpowers:writing-plans`: the plan is `/design`'s.
- Never `git add -A` or `git add .`.
