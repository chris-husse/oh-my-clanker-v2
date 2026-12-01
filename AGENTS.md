# oh-my-clanker v2

- v2 is the source of `omc/`. `just install <project>` copies v2's committed `omc/` into a project (or updates it
  there by a three-way merge from the commit in its `omc/VERSION`), seeds the project's `omc/AGENTS.md`, then starts
  `claude /omc2:oh-my-clanker` in it.
- Every `just install` also keeps omc2's machinery on this machine current, whatever the project (`install/machinery.py`,
  `docs/superpowers/specs/2026-11-25-omc2-global-install-design.md`): the `omc2` plugin registered from this checkout
  (`.claude-plugin/`, `.codex-plugin/`, `hooks/`, `skills/`) and the omc2 section (`instructions/global.md`) of the global
  instructions of Claude and Codex. Nothing of it is written into a project's `.claude/`, `AGENTS.md` or `CLAUDE.md`.
- `skills/` holds one proxy per skill of `omc/`, generated: after a skill's name or description changes, a skill is
  added or removed, run `just plugin-skills` and raise the version in `.claude-plugin/marketplace.json`,
  `.claude-plugin/plugin.json` and `.codex-plugin/plugin.json` (a test holds them equal) and set `PINNED_PLUGIN` in `install/test_machinery.py` to the new version and the content hash of `skills/` and `hooks/` the failing test prints.
- Anything under `omc/` is what projects receive on update.
- Everything else in v2 (`install/`, `instructions/`, the plugin folders, the root `justfile`, `docs/`, this file) is never
  copied into a project.
- v2 runs its own pipeline (`just design`, `just omc`): it is installed into itself (`just install . --no-launch`;
  `omc/VERSION` is git-ignored), so the plugin's proxies serve v2's own `omc/` too. Its gate commands live in
  `omc/bin/`, which install never ships.
- `tests/e2e/` is the omc2 end-to-end suite (a fresh Docker container per scenario installs the checkout under test, which
  is its committed `HEAD` for `omc/`; `install/`, `skills/`, `hooks/` and the manifests run from the working tree, so commit
  them first, into a branch of the tally testbed): `tests/e2e/README.md` says how to run it
  (`just e2e-image`, `just e2e-fast`, `just e2e <ids>`, `just e2e-all`), what it costs and how to read a run. Run it
  after a change to `omc/`, `install/`, `skills/` or the plugin; it is never copied into a project.
