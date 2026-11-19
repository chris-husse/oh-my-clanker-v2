# omc's recipes, imported by the project's justfile (`import 'omc/omc.just'`); the project's own recipes stay there.
# Every Python tool runs in the uv project omc/ (omc/pyproject.toml and omc/uv.lock), its environment in the project's
# .cache/venv; `--frozen` installs exactly the lock and never resolves
omc_py := "UV_PROJECT_ENVIRONMENT=" + quote(justfile_directory() / ".cache/venv") + " uv run --project omc --frozen python -I -X pycache_prefix=.cache/pycache"

# The omc/ pipeline's tool, its config omc/config.yaml: enter, record, plan, git, rebase, impact, gate, reviewed, settled, models, handoff, lint, gitnexus, title, shell-integration (--help)
[no-exit-message]
[positional-arguments]
@omc *ARGS:
    {{omc_py}} omc/tools/omc.py "$@"

# Start a piece of work: a brief (under paths.briefs) or a sentence, from any checkout; refused unless the primary checkout is on the base branch, clean and not diverged from its origin; the slug, then in line behind another start: the primary pulled, GitNexus installed and its index refreshed (neither stops the start), the worktree <branch prefix><slug> from the origin's base (entered again when the branch exists); then the interactive shell in it, which runs `claude … /brainstorm`; base and branch prefix from omc/config.yaml; one line per step on stderr
[no-exit-message]
[positional-arguments]
@design *ARGS:
    {{omc_py}} omc/tools/design.py {{quote("--origin=" + invocation_directory())}} "$@"

# The decision log's tool (omc/tools/decisions/FORMAT.md), the log at paths.decision_log: add-decision, apply-decision, update, remove, show, list, pending, guard, trim, renumber, check (--help)
[positional-arguments]
decisions *ARGS:
    {{omc_py}} omc/tools/decisions/decisions.py "$@"

# The mechanical checks of the decisions in one command (omc/tools/decisions/FORMAT.md › The integrity check): the log, every entry of the branch with its row in the branch's record, the vault's links, the guard, and (implementation, the default) nothing recorded unapplied and, without --defer-questions, no open question (the questions wait for the push gate); no build, no test; [--phase design|implementation] [--defer-questions]
[positional-arguments]
design-integrity-check *ARGS:
    {{omc_py}} omc/tools/decisions/integrity.py "$@"

# Check the links of the docs vault, the top folder of paths.decision_log (no LLM), in the paths.protected and paths.themes files, the question files and the log: escapes, dead files and headings, link form, unlinked references, wrong targets, the pins of the log and the question files, the stories' rule references
links-check:
    cd omc/skills/reconcile-links/tool && dart run bin/links_check.dart

# Pin every link of the log and the question files whose target is gone to a commit on the base branch (`base` of omc/config.yaml) where its target existed; prints how many, and what it could not pin
pin-links:
    cd omc/skills/reconcile-links/tool && dart run bin/pin_links.dart
