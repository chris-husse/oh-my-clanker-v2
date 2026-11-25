# oh-my-clanker v2

- v2 is the source of `omc/`. `just install <project>` copies v2's committed `omc/` into a project (or updates it
  there by a three-way merge from the commit in its `omc/VERSION`), seeds the project's `omc/AGENTS.md`, then starts
  `claude /omc2:oh-my-clanker` in it.
- Every `just install` also keeps omc2's machinery on this machine current, whatever the project (`install/machinery.py`,
  `docs/superpowers/specs/2026-11-25-omc2-global-install-design.md`): the `omc2` plugin registered from this checkout
  (`.claude-plugin/`, `.codex-plugin/`, `hooks/`, `skills/`) and the omc2 section (`agents/global.md`) of the global
  instructions of Claude and Codex. Nothing of it is written into a project's `.claude/`, `AGENTS.md` or `CLAUDE.md`.
- `skills/` holds one proxy per skill of `omc/`, generated: after a skill's name or description changes, a skill is
  added or removed, run `just plugin-skills` and raise the version in `.claude-plugin/marketplace.json`,
  `.claude-plugin/plugin.json` and `.codex-plugin/plugin.json` (a test holds them equal).
- Anything under `omc/` is what projects receive on update.
- Everything else in v2 (`install/`, `agents/`, the plugin folders, the root `justfile`, `docs/`, this file) is never
  copied into a project.
- v2 runs its own pipeline (`just design`, `just omc`): it is installed into itself (`just install . --no-launch`;
  `omc/VERSION` is git-ignored), so the plugin's proxies serve v2's own `omc/` too. Its gate commands live in
  `omc/bin/`, which install never ships.
