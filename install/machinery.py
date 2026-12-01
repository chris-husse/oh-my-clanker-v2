"""omc2's machinery on the owner's machine, written by `just install` (install.py) and never by a project's repository:
the `omc2` plugin that serves the skills, and the omc2 section of the global instructions of Claude and Codex. Both
multiplex onto the `omc/` folder of whatever repository the agent works in.

- The proxies: `skills/<name>/SKILL.md` for every skill of v2's `omc/` (pipeline, the gate terminals, skills), generated
  from the skill's own frontmatter (`python3 install/machinery.py proxies`, `just plugin-skills`) and committed.
- The section: `instructions/global.md` between marked lines in `$CLAUDE_CONFIG_DIR/CLAUDE.md` (default `~/.claude/CLAUDE.md`)
  and `$CODEX_HOME/AGENTS.md` (default `~/.codex/AGENTS.md`); everything else in the file stays as it is.
- The plugin: the marketplace `oh-my-clanker-v2` registered from v2's directory with each harness CLI on PATH, the plugin
  `omc2` installed or updated, then checked: listed once, enabled, no load error, the manifest's version.
The standard library only."""
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile

V2 = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
MARKETPLACE = 'oh-my-clanker-v2'
PLUGIN = 'omc2'
REF = f'{PLUGIN}@{MARKETPLACE}'
HARNESSES = ('claude', 'codex')
PIPELINE = ('brainstorm', 'design', 'implement', 'audit')
TERMINALS = ('check', 'build', 'verify')
KEPT_KEYS = ('name', 'description', 'disable-model-invocation')  # the frontmatter lines a proxy repeats
SECTION_UUID = 'b3f4a9de-6c1e-4e0a-9d52-2f7a1c8e5b40'
BEGIN = (f'<!-- omc2:begin {SECTION_UUID} — managed by oh-my-clanker v2; edits inside are overwritten by '
         '`just install` -->').encode()
END = f'<!-- omc2:end {SECTION_UUID} -->'.encode()
STARTER = '''# Project agent instructions

This file is the project's: `just install` seeds it once and never touches it again. In an omc2 project agents read it
after omc2's global section, and the repository's root `AGENTS.md` and `CLAUDE.md` are disregarded, so what the project
wants agents to know (build and test commands, architecture rules, review expectations) is written here.
'''


class Failed(Exception):
    """A step of the machinery that cannot be done; the message names the command to run by hand."""


def say_default(line):
    print(line)


def flat(*texts):
    return ' '.join(' '.join(t.split()) for t in texts if t)


# ---- the proxies -------------------------------------------------------------------------------------------------

def skill_kinds(root):
    """name -> kind ('pipeline', 'terminals', 'skills') of every skill of [root]'s omc/ that has a SKILL.md."""
    found = {}
    for kind, names in (('pipeline', PIPELINE), ('terminals', TERMINALS)):
        for name in names:
            if os.path.isfile(os.path.join(root, 'omc', kind, name, 'SKILL.md')):
                found[name] = kind
    skills = os.path.join(root, 'omc', 'skills')
    if os.path.isdir(skills):
        for name in sorted(os.listdir(skills)):
            if os.path.isfile(os.path.join(skills, name, 'SKILL.md')):
                found[name] = 'skills'
    return found


def front_lines(path):
    """The frontmatter lines of the SKILL.md at [path] that a proxy repeats (`KEPT_KEYS`), verbatim."""
    with open(path, encoding='utf-8') as f:
        lines = f.read().split('\n')
    if not lines or lines[0] != '---' or '---' not in lines[1:]:
        raise Failed(f'{path} has no frontmatter')
    block = lines[1:lines.index('---', 1)]
    kept = [l for l in block if l.split(':', 1)[0] in KEPT_KEYS and ':' in l and not l.startswith(' ')]
    if not any(l.startswith('name:') for l in kept) or not any(l.startswith('description:') for l in kept):
        raise Failed(f'{path} has no name or no description in its frontmatter')
    return kept


def proxy_text(name, kind, front):
    return '\n'.join(['---', *front, '---', '', f'# {name} (omc2 proxy)', '', f'''\
This skill is a proxy. The skill itself is the project's copy, `omc/{kind}/{name}/SKILL.md`, at the root of the
repository you are working in (`git rev-parse --show-toplevel`; in a linked worktree, that worktree's root).

1. Read that file now, in full, with the harness's file-reading tool (the Read tool in Claude Code), the whole file,
   in consecutive parts if your tool truncates, never a search of it, whatever the input asks; a shell command only
   where no such tool exists. A repository without `omc/VERSION` is no omc2 project: say so and stop. A project without
   that file does not have this skill: say so and stop; never improvise it.
2. Follow it exactly, as if its text stood here. Paths it names beside itself (`worker-mission.md`, `references/…`) are
   in its folder, `omc/{kind}/{name}/`.
3. Its input is this invocation's input:

```text
$ARGUMENTS
```
''']).replace('\n\n\n', '\n\n')


def proxies(root):
    """relative path -> text of every proxy for the skills of [root]'s omc/."""
    out = {}
    for name, kind in skill_kinds(root).items():
        front = front_lines(os.path.join(root, 'omc', kind, name, 'SKILL.md'))
        out[f'skills/{name}/SKILL.md'] = proxy_text(name, kind, front)
    return out


def write_proxies(root):
    """Makes [root]'s skills/ the proxies of its omc/; the paths written or removed."""
    want = proxies(root)
    changed = []
    have = set()
    base = os.path.join(root, 'skills')
    for dirpath, _, files in os.walk(base):
        have.update(os.path.relpath(os.path.join(dirpath, f), root) for f in files)
    for rel in sorted(have - set(want)):
        os.remove(os.path.join(root, rel))
        changed.append(rel)
        parent = os.path.dirname(os.path.join(root, rel))
        if parent != base and not os.listdir(parent):
            os.rmdir(parent)
    for rel, text in sorted(want.items()):
        path = os.path.join(root, rel)
        if os.path.exists(path):
            with open(path, encoding='utf-8') as f:
                if f.read() == text:
                    continue
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, 'w', encoding='utf-8') as f:
            f.write(text)
        changed.append(rel)
    return changed


def manifest_versions(root):
    """The versions the three manifests hold: (marketplace entry, Claude plugin.json, Codex plugin.json)."""
    def load(rel):
        with open(os.path.join(root, rel), encoding='utf-8') as f:
            return json.load(f)
    market = load('.claude-plugin/marketplace.json')
    offered = next((p for p in market.get('plugins', []) if p.get('name') == PLUGIN), {})
    return (offered.get('version'), load('.claude-plugin/plugin.json').get('version'),
            load('.codex-plugin/plugin.json').get('version'))


def plugin_version(root):
    versions = manifest_versions(root)
    if len(set(versions)) != 1 or not versions[0]:
        raise Failed(f'the plugin manifests of {root} disagree on the version: {versions}')
    return versions[0]


# ---- the global section ------------------------------------------------------------------------------------------

def config_dir(harness, env):
    var, default = ('CLAUDE_CONFIG_DIR', '.claude') if harness == 'claude' else ('CODEX_HOME', '.codex')
    return env.get(var) or os.path.join(os.path.expanduser('~'), default)


def instructions_file(harness, env):
    return os.path.join(config_dir(harness, env), 'CLAUDE.md' if harness == 'claude' else 'AGENTS.md')


def present(harness, env, path_dirs=None):
    """Whether [harness] is on this machine: its CLI on PATH or its config folder there."""
    return bool(shutil.which(harness, path=path_dirs)) or os.path.isdir(config_dir(harness, env))


def render_section(root=V2):
    with open(os.path.join(root, 'instructions', 'global.md'), 'rb') as f:
        body = f.read()
    return BEGIN + b'\n' + body + (b'' if body.endswith(b'\n') else b'\n') + END + b'\n'


def span(target, data):
    begins, ends = data.count(BEGIN), data.count(END)
    if begins == ends == 0:
        return None
    if begins != 1 or ends != 1 or data.index(BEGIN) > data.index(END):
        raise Failed(f'{target} holds malformed omc2 section markers (begin={begins}, end={ends}); fix or remove them')
    start = data.index(BEGIN)
    end = data.index(END) + len(END)
    if data[end:end + 1] == b'\n':
        end += 1
    return start, end


def atomic_write(target, data):
    os.makedirs(os.path.dirname(target), exist_ok=True)
    mode = stat.S_IMODE(os.stat(target).st_mode) if os.path.exists(target) else None
    fd, temp = tempfile.mkstemp(dir=os.path.dirname(target), prefix='.' + os.path.basename(target) + '.')
    try:
        with os.fdopen(fd, 'wb') as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        if mode is not None:
            os.chmod(temp, mode)
        os.replace(temp, target)
    except OSError as e:
        raise Failed(f'{target} cannot be written: {e}')
    finally:
        if os.path.exists(temp):
            os.remove(temp)


def ensure_section(target, root=V2):
    """The omc2 section is in [target] exactly as `instructions/global.md` has it: 'created', 'updated' or 'current'."""
    if os.path.islink(target):
        raise Failed(f'{target} is a symlink; omc2 writes its section into a regular file only')
    rendered = render_section(root)
    try:
        with open(target, 'rb') as f:
            previous = f.read()
    except FileNotFoundError:
        previous = None
    except OSError as e:
        raise Failed(f'{target} cannot be read: {e}')
    if previous is None:
        updated, result = rendered, 'created'
    else:
        found = span(target, previous)
        if found is None:
            sep = b'' if not previous or previous.endswith(b'\n\n') else (b'\n' if previous.endswith(b'\n') else b'\n\n')
            updated, result = previous + sep + rendered, 'created'
        else:
            updated, result = previous[:found[0]] + rendered + previous[found[1]:], 'updated'
        if updated == previous:
            return 'current'
    atomic_write(target, updated)
    return result


# ---- the plugin --------------------------------------------------------------------------------------------------

def run(argv, env):
    try:
        r = subprocess.run(argv, capture_output=True, text=True, env=env)
    except OSError as e:
        raise Failed(f'`{" ".join(argv)}` could not run: {e}')
    if r.returncode != 0:
        raise Failed(f'`{" ".join(argv)}` failed (exit {r.returncode}): {flat(r.stderr, r.stdout)}')
    return r.stdout


def run_json(argv, env):
    out = run(argv, env)
    try:
        return json.loads(out)
    except ValueError:
        raise Failed(f'`{" ".join(argv)}` printed no JSON: {flat(out)[:200]}')


def same_dir(a, b):
    return bool(a) and os.path.realpath(str(a)) == os.path.realpath(str(b))


def manual(harness, root):
    if harness == 'claude':
        return f'claude plugin marketplace add {root} && claude plugin install {REF} --scope user'
    return f'codex plugin marketplace add {root} && codex plugin add {REF}'


def claude_plugin(root, env, say=say_default):
    """The omc2 plugin is installed in Claude from [root], at the manifest's version, enabled and loading: the action
    taken ('installed', 'updated', 'current')."""
    version = plugin_version(root)
    cl = ['claude', 'plugin']
    markets = run_json([*cl, 'marketplace', 'list', '--json'], env)
    mine = next((m for m in markets if isinstance(m, dict) and m.get('name') == MARKETPLACE), None)
    if mine is not None and not same_dir(mine.get('path') or mine.get('installLocation'), root):
        say(f'claude: replacing the {MARKETPLACE} marketplace registered from elsewhere')
        run([*cl, 'marketplace', 'remove', MARKETPLACE, '--scope', 'user'], env)
        mine = None
    if mine is None:
        run([*cl, 'marketplace', 'add', root], env)
    else:
        run([*cl, 'marketplace', 'update', MARKETPLACE], env)

    def entry():
        listed = run_json([*cl, 'list', '--json'], env)
        return next((p for p in listed if isinstance(p, dict) and p.get('id') == REF), None)

    before = entry()
    if before is None:
        run([*cl, 'install', REF, '--scope', 'user'], env)
        action = 'installed'
    elif str(before.get('version')) != version or before.get('errors') or before.get('enabled') is False:
        run([*cl, 'update', REF], env)
        action = 'updated'
    else:
        action = 'current'
    now = entry()
    problems = [] if now is None else [str(e) for e in now.get('errors') or []]
    if now is None or problems or now.get('enabled') is False or str(now.get('version')) != version:
        what = 'is not installed' if now is None else (
            'does not load: ' + '; '.join(problems) if problems else
            'is disabled' if now.get('enabled') is False else f'is at {now.get("version")}, not {version}')
        raise Failed(f'the {REF} plugin {what}; run `claude plugin update {REF}` or by hand: {manual("claude", root)}')
    return action


def codex_plugin(root, env, say=say_default):
    """The omc2 plugin is installed in Codex from [root]: the action taken ('installed', 'current')."""
    version = plugin_version(root)
    cx = ['codex', 'plugin']
    data = run_json([*cx, 'marketplace', 'list', '--json'], env)
    markets = data.get('marketplaces') if isinstance(data, dict) else None
    if not isinstance(markets, list):
        raise Failed('`codex plugin marketplace list --json` has no marketplaces array')
    mine = next((m for m in markets if isinstance(m, dict) and m.get('name') == MARKETPLACE), None)
    if mine is not None and not same_dir((mine.get('marketplaceSource') or {}).get('source') or mine.get('root'), root):
        say(f'codex: replacing the {MARKETPLACE} marketplace registered from elsewhere')
        run_json([*cx, 'marketplace', 'remove', MARKETPLACE, '--json'], env)
        mine = None
    if mine is None:
        run_json([*cx, 'marketplace', 'add', root, '--json'], env)

    def entry():
        listed = run_json([*cx, 'list', '--json'], env)
        items = listed.get('installed') if isinstance(listed, dict) else None
        if not isinstance(items, list):
            raise Failed('`codex plugin list --json` has no installed array')
        return next((p for p in items if isinstance(p, dict) and p.get('pluginId') == REF), None)

    before = entry()
    # `plugin add` copies the skills again at the same version, so it is the update too
    run_json([*cx, 'add', REF, '--json'], env)
    now = entry()
    if now is None or now.get('installed') is not True or now.get('enabled') is not True \
            or str(now.get('version')) != version:
        raise Failed(f'the {REF} plugin is not installed, enabled and at {version} in Codex; by hand: '
                     f'{manual("codex", root)}')
    if before is None:
        return 'installed'
    return 'updated' if str(before.get('version')) != version else 'current'


def ensure_machinery(env, say=say_default, root=V2):
    """The section and the plugin for each harness on the machine, one line through [say] per harness and part, as each
    is done. A harness whose CLI is absent has no plugin step (named, left alone); a failing step raises Failed and
    nothing after it runs."""
    plugin_steps = {'claude': claude_plugin, 'codex': codex_plugin}
    for harness in HARNESSES:
        if not present(harness, env):
            say(f'SKIPPED {harness} (not on PATH, no {config_dir(harness, env)})')
            continue
        target = instructions_file(harness, env)
        say(f'SECTION {harness} {ensure_section(target, root)} {target}')
        if shutil.which(harness) is None:
            say(f'SKIPPED {harness} plugin (the {harness} CLI is not on PATH)')
            continue
        say(f'PLUGIN {harness} {plugin_steps[harness](root, env, say)} {REF}')


def main(argv):
    if argv == ['proxies']:
        changed = write_proxies(V2)
        for rel in changed:
            print(f'wrote {rel}')
        if changed:
            print('skills/ changed: raise the version in .claude-plugin/{marketplace,plugin}.json and '
                  '.codex-plugin/plugin.json so the installed plugin updates')
        return 0
    print('usage: machinery.py proxies', file=sys.stderr)
    return 2


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
