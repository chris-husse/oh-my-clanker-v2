"""`just install <project-folder>`: puts v2's omc/ into a project, which then owns its copy (v2 is no runtime
dependency), and keeps omc2's machinery on this machine current (machinery.py). v2 is the repository holding this
script; what it ships is the committed omc/ at its HEAD (never the working tree, never omc/VERSION, omc/bin/ or
omc/hook/).

- Refused (exit 2, `error: <why>` on stderr, nothing written): the folder is not the top of a git work tree, its tree
  is dirty (untracked files count), v2's HEAD cannot be resolved, the project's justfile (or a file it imports)
  defines a recipe of omc/omc.just, (update) omc/VERSION names a commit v2 does not know, a path the install writes
  through is a symlink (omc/, a folder above one of its files, .gitignore, .cache, .cache/omc), or a path of v2's
  tree has an empty, `.`, `..` or `.git` component.
- Fresh (no omc/VERSION): every shipped file is copied, its executable bit kept; a file the project already had there
  with other contents is replaced and listed `REPLACED <path>`.
- Update (omc/VERSION present): per shipped path of the base (the commit in VERSION) or of v2's HEAD, a three-way
  merge of the project's file, the base's and HEAD's (`git merge-file`): a clean merge is written; a conflicted one is
  written with its markers and listed `CONFLICT <path>`; a file deleted on one side and changed on the other is left
  as the project has it and listed `KEPT <path> (<why>)`. omc/bin/ and omc/hook/ are never touched; a file only the
  project has stays.
- Then, either way: omc/VERSION is v2's HEAD; omc/AGENTS.md, the project's own agent instructions, is seeded when
  missing and never touched again; the justfile imports omc/omc.just (created when missing); the root .gitignore
  ignores .cache/ (appended unless git ignores it already). Each is left alone when already so, so a second run is a
  no-op. Nothing is written under .claude/ or into the project's AGENTS.md or CLAUDE.md: the skills are the omc2
  plugin's, the instructions the omc2 section of the global ones. What an earlier install wrote there is removed,
  each listed `REMOVED …`: a `.claude/skills/<name>` link still pointing at
  ../../omc/<pipeline|terminals|skills>/<name>, and a SessionStart hook of .claude/settings.json running one of its
  commands (`EARLIER_HOOKS`); anything else there stays.
- Then, for the machine (machinery.py), whatever the project: the omc2 section in the global instructions of each
  harness on the machine (Claude, Codex) and the omc2 plugin registered from this v2 directory in each harness CLI on
  PATH; one `SECTION`, `PLUGIN` or `SKIPPED` line each. A failing step ends the install with exit 2, the command to
  run by hand in its message (the project part is done and stays).
- Last, `.cache/omc/install-report` (overwritten each run) holds `mode: fresh|update`, `from: <base sha or ->`,
  `to: <v2 sha>`, `v2: <this v2's absolute path>`, one line each, then every `CONFLICT`, `KEPT`, `REPLACED`,
  `REMOVED`, `SECTION`, `PLUGIN` and `SKIPPED` line printed, as printed: what `/omc2:oh-my-clanker` reads, since it
  cannot see this output.
- Then `claude /omc2:oh-my-clanker` in the project (replacing this process), unless `--no-launch`.
Exit 0 when done, 1 when an update left conflicts (VERSION still moves; the skill resolves them), 2 when refused or
the machinery failed.
The standard library only."""
import argparse
import json
import os
import re
import subprocess
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import machinery  # noqa: E402

V2 = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
VERSION = 'omc/VERSION'
REPORT = os.path.join('.cache', 'omc', 'install-report')  # read by /oh-my-clanker, which cannot see stdout
IMPORT_LINE = "import 'omc/omc.just'"
JUSTFILES = ('justfile', 'Justfile', '.justfile')
AGENTS = os.path.join('omc', 'AGENTS.md')
# The project's paths the install writes through, besides omc/'s files: none may be a symlink
WRITE_PATHS = ('omc', '.gitignore', '.cache', os.path.join('.cache', 'omc'))
# A recipe's name and a justfile's `import`/`import?`, as omc/tools/lint.py reads them
RECIPE = re.compile(r'^@?([A-Za-z_][\w-]*)(?:[ \t][^:\n]*)?:(?!=)', re.M)
IMPORT = re.compile(r'''^import\??[ \t]+(['"])(.+?)\1[ \t]*(?:#.*)?$''', re.M)
SHA = re.compile(r'^[0-9a-f]{40}$')
# What an earlier install (before the omc2 plugin) wrote under the project's .claude/, removed by every install: the
# skill links `.claude/skills/<name>` -> ../../omc/<kind>/<name>, and these SessionStart hook commands in
# .claude/settings.json (its compaction and herdr hooks, and the herdr hook's older command)
EARLIER_LINK = re.compile(r'^\.\./\.\./omc/(pipeline|terminals|skills)/([^/]+)$')
SETTINGS = os.path.join('.claude', 'settings.json')
EARLIER_HOOKS = (
    'cd "$CLAUDE_PROJECT_DIR" && just omc enter --resume',
    '[ "${TERM_PROGRAM-}" = herdr ] && python3 -I -X pycache_prefix="$CLAUDE_PROJECT_DIR/.cache/pycache" '
    '"$CLAUDE_PROJECT_DIR/omc/tools/herdr.py" >/dev/null 2>&1 || true',
    '[ "${TERM_PROGRAM-}" = herdr ] && python3 -I "$CLAUDE_PROJECT_DIR/omc/tools/herdr.py" >/dev/null 2>&1 || true',
)


class Refused(Exception):
    pass


def git(cwd, *args, data=None):
    r = subprocess.run(('git', *args), cwd=cwd, input=data, capture_output=True)
    if r.returncode != 0:
        raise Refused(f'git {" ".join(args)} in {cwd}: {r.stderr.decode(errors="replace").strip()}')
    return r.stdout


def shipped(path):
    """What a project receives of omc/: not VERSION, bin/, hook/ or AGENTS.md (each project's own, seeded by install)."""
    return path not in (VERSION, AGENTS) and not path.startswith(('omc/bin/', 'omc/hook/'))


def tree(sha):
    """The shipped files of omc/ at v2's [sha]: path -> (mode, blob id)."""
    files = {}
    for entry in git(V2, 'ls-tree', '-r', '-z', '--full-tree', sha, '--', 'omc').split(b'\0'):
        if not entry:
            continue
        meta, path = entry.decode().split('\t', 1)
        mode, kind, oid = meta.split()
        if not shipped(path):
            continue
        if any(c in ('', '.', '..') or c.lower() == '.git' for c in path.split('/')):
            raise Refused(f'{path} at v2 {sha[:7]} has a component omc never writes (empty, ".", ".." or ".git")')
        if mode not in ('100644', '100755'):
            raise Refused(f'{path} at v2 {sha[:7]} is not a plain file (mode {mode})')
        files[path] = (mode, oid)
    return files


def blobs(oids):
    """The contents of v2's blobs [oids], read in one `git cat-file --batch`: oid -> bytes."""
    oids = sorted(set(oids))
    out = git(V2, 'cat-file', '--batch', data=''.join(o + '\n' for o in oids).encode())
    found, at = {}, 0
    for oid in oids:
        end = out.index(b'\n', at)
        size = int(out[at:end].split()[2])
        found[oid] = out[end + 1:end + 1 + size]
        at = end + 2 + size
    return found


def justfile_of(project):
    for name in JUSTFILES:
        if os.path.isfile(os.path.join(project, name)):
            return os.path.join(project, name)
    return None


def project_recipes(project):
    """The recipes of the project's justfile and of the files it imports, omc/omc.just left out: [name] -> file."""
    start = justfile_of(project)
    omc_just = os.path.realpath(os.path.join(project, 'omc', 'omc.just'))
    found, seen, todo = {}, set(), [start] if start else []
    while todo:
        path = todo.pop()
        real = os.path.realpath(path)
        if real in seen or real == omc_just:
            continue
        seen.add(real)
        try:
            with open(path, encoding='utf-8') as f:
                text = f.read()
        except OSError:
            continue
        for name in RECIPE.findall(text):
            found.setdefault(name, os.path.relpath(path, project))
        todo.extend(os.path.join(os.path.dirname(path), m.group(2)) for m in IMPORT.finditer(text))
    return found


def check_project(project):
    if not os.path.isdir(project):
        raise Refused(f'{project} is not a folder')
    r = subprocess.run(('git', '-C', project, 'rev-parse', '--show-toplevel'), capture_output=True, text=True)
    if r.returncode != 0:
        raise Refused(f'{project} is not a git work tree')
    if os.path.realpath(r.stdout.strip()) != os.path.realpath(project):
        raise Refused(f'{project} is not the top of its git work tree ({r.stdout.strip()})')
    if git(project, 'status', '--porcelain', '--untracked-files=all').strip():
        raise Refused(f'{project} is dirty; commit or stash first, so the install is one reviewable diff')


def check_write_paths(project, rels):
    """Refuses when a path the install writes through is a symlink (`WRITE_PATHS` and every existing folder above a
    file of [rels]): a write would land outside the project's tree."""
    folders = set(WRITE_PATHS)
    for rel in rels:
        parent = os.path.dirname(rel)
        while parent:
            folders.add(parent)
            parent = os.path.dirname(parent)
    for rel in sorted(folders):
        if os.path.islink(os.path.join(project, rel)):
            raise Refused(f'{rel} in the project is a symlink; the install writes there and never through a symlink')


def write_file(path, data, mode):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    if os.path.islink(path):
        os.remove(path)
    with open(path, 'wb') as f:
        f.write(data)
    set_mode(path, mode)


def set_mode(path, mode):
    os.chmod(path, 0o755 if mode == '100755' else 0o644)


def remove_file(project, rel):
    os.remove(os.path.join(project, rel))
    parent = os.path.dirname(rel)
    while parent not in ('omc', ''):
        try:
            os.rmdir(os.path.join(project, parent))
        except OSError:
            break
        parent = os.path.dirname(parent)


def merge_file(ours, base, theirs, labels):
    """`git merge-file -p --diff3` of the three contents: (result, conflicted); None when git cannot merge them (a
    binary file)."""
    with tempfile.TemporaryDirectory() as tmp:
        paths = []
        for name, data in (('ours', ours), ('base', base), ('theirs', theirs)):
            paths.append(os.path.join(tmp, name))
            with open(paths[-1], 'wb') as f:
                f.write(data)
        r = subprocess.run(('git', 'merge-file', '-p', '--diff3', '-L', labels[0], '-L', labels[1], '-L', labels[2],
                            *paths), capture_output=True)
    if r.returncode < 0 or r.returncode > 127:
        return None
    return r.stdout, r.returncode > 0


def update(project, base, head, B, T, content, say):
    """The three-way merge of omc/ into [project], each CONFLICT and KEPT line through [say]; the paths left in
    conflict."""
    labels = ('project', f'omc {base[:7]}', f'omc {head[:7]}')
    conflicts = []
    for rel in sorted(set(B) | set(T)):
        path = os.path.join(project, rel)
        have = os.path.isfile(path) and not os.path.islink(path)
        o = open(path, 'rb').read() if have else None
        b = content[B[rel][1]] if rel in B else None
        t = content[T[rel][1]] if rel in T else None
        if t is None:  # deleted in omc
            if o is None:
                continue
            if o == b:
                remove_file(project, rel)
            else:
                say(f'KEPT {rel} (changed here, deleted in omc)')
            continue
        mode = T[rel][0]
        if o is None:
            if b is None:
                write_file(path, t, mode)  # new in omc
            elif t != b:
                say(f'KEPT {rel} (deleted here, changed in omc)')
            continue
        if rel in B and B[rel][0] != mode:  # omc changed the executable bit: it moves; else the project's stays
            set_mode(path, mode)
        if o == t or b == t:
            continue
        if o == b:
            with open(path, 'wb') as f:
                f.write(t)
            continue
        merged = merge_file(o, b or b'', t, labels)
        if merged is None:
            say(f'CONFLICT {rel} (cannot be merged; the project\'s copy is left)')
            conflicts.append(rel)
            continue
        data, conflicted = merged
        with open(path, 'wb') as f:
            f.write(data)
        if conflicted:
            say(f'CONFLICT {rel}')
            conflicts.append(rel)
    return conflicts


def ignore_cache(project):
    """Appends `.cache/` to the project's root .gitignore (created when missing) unless git already ignores it: omc's
    gate logs, pass records and venv live there, and a tree they dirty holds no gate pass."""
    if subprocess.run(('git', 'check-ignore', '-q', '.cache/x'), cwd=project, capture_output=True).returncode == 0:
        return
    path = os.path.join(project, '.gitignore')
    text = ''
    if os.path.exists(path):
        with open(path, encoding='utf-8') as f:
            text = f.read()
    with open(path, 'w', encoding='utf-8') as f:
        f.write(text + ('\n' if text and not text.endswith('\n') else '') + '.cache/\n')


def seed_agents(project):
    """omc/AGENTS.md, the project's own agent instructions, written only when missing."""
    path = os.path.join(project, AGENTS)
    if not os.path.lexists(path):
        with open(path, 'w', encoding='utf-8') as f:
            f.write(machinery.STARTER)


def import_omc_just(project):
    """The project's justfile imports omc/omc.just (the justfile created when missing)."""
    justfile = justfile_of(project)
    if justfile is None:
        with open(os.path.join(project, 'justfile'), 'w', encoding='utf-8') as f:
            f.write(IMPORT_LINE + '\n')
    else:
        with open(justfile, encoding='utf-8') as f:
            text = f.read()
        if not any(m.group(2) == 'omc/omc.just' for m in IMPORT.finditer(text)):
            with open(justfile, 'w', encoding='utf-8') as f:
                f.write(text + ('' if text.endswith('\n') or not text else '\n') + IMPORT_LINE + '\n')


def remove_earlier_claude_files(project, say):
    """Removes what an earlier install wrote under the project's .claude/ (the omc2 plugin serves the skills and the
    hooks now), each listed REMOVED through [say]: a `.claude/skills/<name>` link whose target is still the
    ../../omc/<kind>/<name> that install wrote, and each SessionStart hook of .claude/settings.json whose command is one
    of `EARLIER_HOOKS` (its entry, SessionStart and hooks dropped when left empty, the file when left `{}`). Anything
    else stays as it is; nothing is read or written through a symlinked .claude, .claude/skills or settings file, and a
    settings file that is no JSON object is left. Folders it emptied (.claude/skills, .claude) are removed."""
    claude = os.path.join(project, '.claude')
    if os.path.islink(claude) or not os.path.isdir(claude):
        return
    skills = os.path.join(claude, 'skills')
    if os.path.isdir(skills) and not os.path.islink(skills):
        for name in sorted(os.listdir(skills)):
            link = os.path.join(skills, name)
            m = EARLIER_LINK.match(os.readlink(link)) if os.path.islink(link) else None
            if m and m.group(2) == name:
                os.remove(link)
                say(f'REMOVED .claude/skills/{name} (the omc2 plugin serves it)')
    path = os.path.join(project, SETTINGS)
    if os.path.isfile(path) and not os.path.islink(path):
        try:
            with open(path, encoding='utf-8') as f:
                settings = json.load(f)
        except (OSError, ValueError):
            settings = None
        hooks = settings.get('hooks') if isinstance(settings, dict) else None
        entries = hooks.get('SessionStart') if isinstance(hooks, dict) else None
        if isinstance(entries, list):
            removed, kept = [], []
            for entry in entries:
                inner = entry.get('hooks') if isinstance(entry, dict) else None
                if not isinstance(inner, list):
                    kept.append(entry)
                    continue
                left = [h for h in inner if not (isinstance(h, dict) and h.get('command') in EARLIER_HOOKS)]
                removed += [h['command'] for h in inner if h not in left]
                if left:
                    kept.append(entry if len(left) == len(inner) else {**entry, 'hooks': left})
            if removed:
                if kept:
                    hooks['SessionStart'] = kept
                else:
                    del hooks['SessionStart']
                    if not hooks:
                        del settings['hooks']
                if settings:
                    with open(path, 'w', encoding='utf-8') as f:
                        json.dump(settings, f, indent=2)
                        f.write('\n')
                else:
                    os.remove(path)
                for command in removed:
                    say(f'REMOVED .claude/settings.json SessionStart hook: {command}')
    for folder in (skills, claude):
        if os.path.isdir(folder) and not os.path.islink(folder) and not os.listdir(folder):
            os.rmdir(folder)


def install(project):
    """Installs or updates omc/ in [project] and omc2's machinery; the paths an update left in conflict. Raises Refused
    before writing for a refusal, and after the project part for a machinery step that failed."""
    project = os.path.abspath(project)
    check_project(project)
    try:
        head = git(V2, 'rev-parse', '--verify', 'HEAD^{commit}').decode().strip()
    except Refused:
        raise Refused(f'v2 at {V2} has no HEAD commit')
    version_path = os.path.join(project, VERSION)
    base = None
    if os.path.exists(version_path):
        with open(version_path, encoding='utf-8') as f:
            base = f.read().strip()
        if not SHA.match(base):
            raise Refused(f'{VERSION} does not hold a full commit sha: {base!r}')
        known = subprocess.run(('git', 'cat-file', '-e', base + '^{commit}'), cwd=V2, capture_output=True)
        if known.returncode != 0:
            raise Refused(f'{VERSION} names {base}, a commit v2 at {V2} does not know')
    T = tree(head)
    B = tree(base) if base else {}
    check_write_paths(project, set(T) | set(B))
    content = blobs([oid for _, oid in T.values()] + [oid for _, oid in B.values()])

    omc_just = content[T['omc/omc.just'][1]].decode() if 'omc/omc.just' in T else ''
    own = project_recipes(project)
    for name in RECIPE.findall(omc_just):
        if name in own:
            raise Refused(f"the project's {own[name]} defines the recipe '{name}', which omc/omc.just defines too")

    report = [f'mode: {"update" if base else "fresh"}', f'from: {base or "-"}', f'to: {head}', f'v2: {V2}']

    def say(line):
        print(line)
        report.append(line)

    conflicts = []
    if base is None:
        for rel, (mode, oid) in sorted(T.items()):
            path = os.path.join(project, rel)
            if os.path.lexists(path):  # an omc/ without VERSION: the project's file is replaced, and listed
                if os.path.islink(path) or not os.path.isfile(path):
                    say(f'REPLACED {rel}')
                else:
                    with open(path, 'rb') as f:
                        if f.read() != content[oid]:
                            say(f'REPLACED {rel}')
            write_file(path, content[oid], mode)
    elif base != head:
        conflicts = update(project, base, head, B, T, content, say)
    if base != head:
        with open(version_path, 'w', encoding='utf-8') as f:
            f.write(head + '\n')

    seed_agents(project)
    import_omc_just(project)
    remove_earlier_claude_files(project, say)

    ignore_cache(project)
    failure = None
    try:
        machinery.ensure_machinery(os.environ, say)
    except machinery.Failed as e:
        failure = str(e)
        report.append(f'FAILED {failure}')
    os.makedirs(os.path.join(project, os.path.dirname(REPORT)), exist_ok=True)
    with open(os.path.join(project, REPORT), 'w', encoding='utf-8') as f:
        f.write(''.join(line + '\n' for line in report))

    if base is None:
        print(f'installed omc {head[:7]} into {project}')
    elif base == head:
        print(f'omc {head[:7]} already installed in {project}')
    else:
        print(f'updated omc {base[:7]} -> {head[:7]} in {project}'
              + (f'; {len(conflicts)} file(s) in conflict' if conflicts else ''))
    if failure:
        raise Refused(f"omc2's machinery on this machine is not done: {failure}\n  the project's omc/ is installed"
                      + (f' ({len(conflicts)} file(s) in conflict: see the install report)' if conflicts else '')
                      + '; commit the install (or run `just install` from any clean project) once that is fixed, '
                      'then run `just install` again')
    return conflicts


def main(argv):
    parser = argparse.ArgumentParser(prog='just install', description='Install or update omc/ in a project.')
    parser.add_argument('project', help='the project folder, the top of its git work tree')
    parser.add_argument('--no-launch', action='store_true', help='do not start `claude /omc2:oh-my-clanker` there')
    args = parser.parse_args(argv)
    try:
        conflicts = install(args.project)
    except Refused as e:
        print(f'error: {e}', file=sys.stderr)
        return 2
    if not args.no_launch:
        sys.stdout.flush()
        os.chdir(args.project)
        try:
            os.execvp('claude', ['claude', '/omc2:oh-my-clanker'])
        except OSError as e:
            print(f'error: cannot start claude ({e}); run `claude /omc2:oh-my-clanker` in {args.project}', file=sys.stderr)
            return 2
    return 1 if conflicts else 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
