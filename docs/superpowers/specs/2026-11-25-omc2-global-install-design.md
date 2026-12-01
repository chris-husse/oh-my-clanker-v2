# omc2: the global plugin and instruction section

## Intent

A project's repository holds only `omc/` (and the justfile import, the `.cache/` ignore). Everything that makes an
agent see omc lives in the owner's user configuration, installed once by `just install` and refreshed by every
`just install <project>`: a plugin that serves the skills, and a section of the global instructions. Both multiplex onto
the `omc/` folder of whatever repository the agent works in, the way omc v1 did. Nothing of it is committed to a shared
repository: no `.claude/skills` links, no `.claude/settings.json` hooks, no pipeline section in the project's
`AGENTS.md`.

## The plugin: `omc2@oh-my-clanker-v2`

- The marketplace is the v2 checkout itself, registered from its directory (`claude plugin marketplace add <v2>`,
  `codex plugin marketplace add <v2>`). `.claude-plugin/marketplace.json` names the marketplace `oh-my-clanker-v2`
  and offers the plugin `omc2` from `./`; `.claude-plugin/plugin.json` and `.codex-plugin/plugin.json` carry the same
  version. `omc` and `oh-my-clanker` stay v1's.
- `skills/<name>/SKILL.md` is a proxy per skill of `omc/pipeline`, `omc/terminals/{check,build,verify}` and
  `omc/skills`. It repeats the skill's `name`, `description` and `disable-model-invocation`, and says: read
  `omc/<kind>/<name>/SKILL.md` at the root of the repository you work in, follow it, its input is `$ARGUMENTS`. A
  repository without `omc/VERSION` is no omc project: the proxy says so and stops. The proxies are generated
  (`just plugin-skills`), committed, and tested against `omc/`.
- `hooks/hooks.json` holds the two SessionStart hooks the installer used to write into the project's
  `.claude/settings.json`; each runs only when `$CLAUDE_PROJECT_DIR/omc/VERSION` exists.
- The skills are Claude and Codex plugin skills; the hooks are Claude's.

## The global section

`instructions/global.md` is the section: omc2's behaviour layer (the folder is not `agents/`: Claude reads a plugin
root's `agents/` as agent definitions, and the section would become an agent named `global`). It applies only in a
repository that contains `omc/VERSION`. There, the project's own instructions are `omc/AGENTS.md`, read at the start of the session and
followed; the repository's root `AGENTS.md` and `CLAUDE.md` are disregarded wherever they overlap with or contradict
omc. The section is written between marked lines into `$CLAUDE_CONFIG_DIR/CLAUDE.md` (default `~/.claude/CLAUDE.md`)
and `$CODEX_HOME/AGENTS.md` (default `~/.codex/AGENTS.md`); the rest of the file is the owner's and stays byte-for-byte.
`omc/AGENTS.md` is seeded once with a starter text when missing and is the project's.

## The install

`just install <project>` copies or merges `omc/` as before, imports `omc/omc.just`, ignores `.cache/`, seeds
`omc/AGENTS.md`, and writes nothing under `.claude/`. Then, for the machine:

1. The section into both instruction files, for a harness whose CLI is on `PATH` or whose config folder exists.
2. The plugin for each harness whose CLI is on `PATH`: marketplace added from the v2 directory (replaced when
   registered from elsewhere), updated, plugin installed or updated, then verified: listed, enabled, no load errors, the
   version of the manifest. A failing CLI call ends the install with exit 2 and the exact command to run.
3. A harness whose CLI is absent is named in the output and the report and left alone.

## Not covered

Marketplace sources other than the local v2 directory; Codex hooks; removal (`uninstall`).
