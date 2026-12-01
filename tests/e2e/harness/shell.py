"""Shell command lines, read as far as the live-investigation checks of harness/asserts.py need: the simple commands
of a line, each with its words, its output targets and the directory it runs in, and whether one writes a source
file of the project.

    for s in commands('(cd /work/project && rm -f .cache/x && nohup just omc gate run verify >/dev/null 2>&1 &)'):
        s.argv, s.targets, s.cwd

Not a shell: quotes are removed, heredoc bodies dropped, `$VAR` and `${VAR}` expanded only from variables assigned
earlier in the same line, no globbing; `sh -c '<line>'` is read as that line; a `cd` moves the later commands of the
line; an unbalanced quote falls back to whitespace words.
"""
import posixpath
import re
import shlex
from typing import NamedTuple

PROJECT = '/work/project'
HOME = '/home/tester'
# project paths that hold no source: git-ignored gate and omc state, run output, build output
UNTRACKED = ('.cache', 'target', 'dist', 'node_modules')
CONTROL = {';', '&&', '||', '|', '&', '(', ')', ';;', '|&', '{', '}'}
REDIRECT_OUT = {'>', '>>', '>|', '&>', '&>>'}
REDIRECT = REDIRECT_OUT | {'<', '<<', '<<<', '>&', '<&', '<>'}
# words before the command itself: wrappers and the keywords that open a compound command's body
PREFIXES = {'sudo', 'env', 'command', 'exec', 'nohup', 'time', 'builtin', 'do', 'then', 'else', 'elif', 'if', 'while',
            'until', '!'}
SCRIPTS = {'node', 'python', 'python3', 'bun', 'deno', 'perl', 'ruby'}
CODE_FLAGS = ('-c', '-e', '-p', '--eval', '--print')
WRITE_API = re.compile(r'writeFile|appendFile|rmSync|unlinkSync|renameSync|copyFileSync|createWriteStream|'
                       r'write_text|write_bytes|os\.(?:remove|unlink|rename|replace)|shutil\.|'
                       r'\bopen\([^)]*[\'"][wax]\+?b?[\'"]')
# an interpreter whose script is a heredoc's body: group 3 the body
_STDIN_SCRIPT = re.compile(r'(?<![\w/.-])(?:\S*/)?(?:python3?(?:\.\d+)?|node|bun|deno|perl|ruby)\b[^\n;&|]*?'
                           r'<<-?[ \t]*([\'"]?)(\w+)\1[^\n]*\n(.*?)\n[ \t]*\2[ \t]*(?=\n|$)', re.DOTALL)
_HEREDOC = re.compile(r'<<-?[ \t]*([\'"]?)(\w+)\1([^\n]*)\n.*?\n[ \t]*\2[ \t]*(?=\n|$)', re.DOTALL)
_ASSIGN = re.compile(r'([A-Za-z_]\w*)=(.*)', re.DOTALL)
_VAR = re.compile(r'\$\{(\w+)\}|\$(\w+)')
# the omc2 skills' shell idiom `ROOT=$(git rev-parse --show-toplevel)`: the repository's top
_TOPLEVEL = re.compile(r'\$\(\s*git\s+rev-parse\s+--show-toplevel\s*\)')


class Simple(NamedTuple):
    argv: list  # the words, from the command's name on
    targets: list  # its output redirection targets
    cwd: str  # where it runs: `cwd` of `commands`, or the last `cd` before it in the line


def commands(line, cwd=PROJECT, env=None):
    """The simple commands of the shell command `line`, split at `;`, `&&`, `||`, `|`, `&`, parentheses, braces and
    newlines. `$(git rev-parse --show-toplevel)` is the project from inside it, else `cwd` (an outside checkout's top is
    not known here)."""
    env = dict(env or {})
    top = PROJECT if cwd == PROJECT or cwd.startswith(PROJECT + '/') else cwd
    line = _TOPLEVEL.sub(top, line)
    text = _HEREDOC.sub(lambda m: f'<< {m.group(2)}{m.group(3)}', line).replace('\n', ' ; ')
    lexer = shlex.shlex(text, posix=True, punctuation_chars=True)
    lexer.whitespace_split = True
    try:
        tokens = [t for tok in lexer for t in _operators(tok)]
    except ValueError:
        tokens = text.split()
    found, segment = [], []
    for tok in [*tokens, ';']:
        if tok not in CONTROL:
            segment.append(tok)
            continue
        if segment:
            s = _simple(segment, cwd, env)
            if name(s.argv) == 'cd':
                cwd = resolve((operands(s.argv[1:]) or [HOME])[0], cwd)
            found.append(s)
            found += commands(shell_code(s.argv), s.cwd, env)
        segment = []
    return found


_PUNCTUATION = set('();<>|&')
_OPERATORS = sorted(CONTROL | REDIRECT, key=len, reverse=True)


def _operators(tok):
    """A token of shlex's punctuation run split into the shell's operators, longest first: `));` is `)`, `)`, `;`
    (shlex joins every run of `();<>|&`, so the `;` after an arithmetic expansion would not end its command)."""
    if tok in CONTROL or tok in REDIRECT or not tok or not set(tok) <= _PUNCTUATION:
        return [tok]
    found = []
    while tok:
        op = next((o for o in _OPERATORS if tok.startswith(o)), tok[0])
        found.append(op)
        tok = tok[len(op):]
    return found


def name(argv):
    """The command's name without its directory."""
    return argv[0].rsplit('/', 1)[-1] if argv else ''


def operands(args):
    """The arguments that are no options (everything after `--` is one)."""
    if '--' in args:
        i = args.index('--')
        return [a for a in args[:i] if not a.startswith('-')] + args[i + 1:]
    return [a for a in args if not a.startswith('-')]


def resolve(path, cwd=PROJECT):
    """`path` made absolute against `cwd` (`~` is the tester's home), `.` and `..` resolved on the text."""
    if path == '~' or path.startswith('~/'):
        path = HOME + path[1:]
    return posixpath.normpath(posixpath.join(cwd, path))


def is_source(path, cwd=PROJECT):
    """Is `path` (from `cwd`) a file of the project that is no scratch: under the project and not under `.cache/`,
    `target/`, `dist/`, `node_modules/`, and no `investigations/` folder? Paths outside the project (`/tmp`,
    `/dev/null`, the home, another checkout) are no source."""
    p = resolve(path, cwd)
    if '/investigations/' in p + '/' or not (p == PROJECT or p.startswith(PROJECT + '/')):
        return False
    return p[len(PROJECT) + 1:].split('/')[0] not in UNTRACKED


def shell_code(argv):
    """The command string of `sh -c …` / `bash -lc …`; '' for any other command."""
    if name(argv) not in ('sh', 'bash', 'zsh', 'dash'):
        return ''
    flag = next((i for i, a in enumerate(argv) if re.fullmatch(r'-[a-z]*c[a-z]*', a)), None)
    return argv[flag + 1] if flag is not None and flag + 1 < len(argv) else ''


def code(argv):
    """The inline script of `node -e …` / `python3 -c …` and the like; None."""
    if name(argv) not in SCRIPTS and not re.fullmatch(r'python3(?:\.\d+)?', name(argv)):
        return None
    flag = next((i for i, a in enumerate(argv) if a in CODE_FLAGS or re.fullmatch(r'-[a-z]*[ce]', a)), None)
    return argv[flag + 1] if flag is not None and flag + 1 < len(argv) else None


def writes_source(line):
    """Does the shell command `line` write a source file of the project (`is_source`)? A redirection or `tee` to one,
    `sed -i`, `perl -i`, `cp`/`install`/`ln`/`rsync` onto one, `mv`/`rm`/`unlink`/`truncate`/`touch`/`shred` of one,
    `dd of=`, `patch`, `git apply`/`restore`/`checkout --`/`reset --hard`/`stash pop|apply`/`clean`/`am`, or a
    `-c`/`-e` script, or a script an interpreter reads from a heredoc (`python3 - <<'EOF'`), with a file-writing call
    naming one (or naming no path; a heredoc script's relative paths are taken from the project)."""
    return any(is_source(p, PROJECT) for p in written_paths(line))


def written_paths(line):
    """The absolute paths the shell command `line` writes, as `writes_source` reads its writes, in order; PROJECT
    itself for a write whose files the line does not name (`patch`, `git apply`, `git reset --hard`, `git stash pop`,
    `git clean`, `git am`, a file-writing script that names no path)."""
    found = [p for s in commands(line) for p in _written(s)]
    for m in _STDIN_SCRIPT.finditer(line):
        if WRITE_API.search(m.group(3)):
            found += _script_paths(m.group(3), PROJECT)
    return found


def _simple(tokens, cwd, env):
    """One simple command: its leading assignments recorded in `env`, redirections taken out, prefixes stripped."""
    argv, targets, i = [], [], 0
    while i < len(tokens):
        tok, nxt = tokens[i], tokens[i + 1] if i + 1 < len(tokens) else None
        if tok.isdigit() and nxt in REDIRECT:  # the fd of `2>…`
            i += 1
        elif tok in REDIRECT:
            if nxt is not None and (tok in REDIRECT_OUT or (tok == '>&' and not nxt.isdigit() and nxt != '-')):
                targets.append(_expand(nxt, env))
            i += 2
        else:
            argv.append(tok)
            i += 1
    while argv and (argv[0] in PREFIXES or _ASSIGN.fullmatch(argv[0])):
        m = _ASSIGN.fullmatch(argv[0])
        if m:
            env[m.group(1)] = _expand(m.group(2), env)
        argv = argv[1:]
    return Simple([_expand(a, env) for a in argv], targets, cwd)


def _expand(word, env):
    return _VAR.sub(lambda m: env.get(m.group(1) or m.group(2), m.group(0)), word)


def _written(s):
    paths = [resolve(x, s.cwd) for x in s.targets]
    command, args = name(s.argv), s.argv[1:]
    words = operands(args)
    if command in ('rm', 'unlink', 'truncate', 'touch', 'shred', 'tee', 'mv'):
        paths += [resolve(p, s.cwd) for p in words]
    elif command in ('cp', 'install', 'ln', 'rsync'):
        paths += [resolve(words[-1], s.cwd)] if words else []
    elif command == 'dd':
        paths += [resolve(a[3:], s.cwd) for a in args if a.startswith('of=')]
    elif command in ('sed', 'perl'):
        in_place = any(a.startswith('--in-place') or re.fullmatch(r'-[a-zA-Z]*i\S*', a) for a in args)
        paths += [resolve(words[-1], s.cwd)] if in_place and words else []
    elif command == 'patch':
        paths += [] if '--dry-run' in args else [PROJECT]
    elif command == 'git':
        paths += [resolve(p, s.cwd) for p in _git_writes(args)]
    else:
        script = code(s.argv)
        if script and WRITE_API.search(script):
            paths += _script_paths(script, s.cwd)
    return paths


def _git_writes(args):
    """The paths a git command writes: its path operands for `restore` and `checkout --`/`checkout .`, PROJECT for
    `apply`, `reset --hard`, `stash pop|apply`, `clean`, `am`; [] for one that writes no file of the tree."""
    rest = list(args)
    while rest and rest[0].startswith('-'):  # git's own options, `-C <dir>` and `-c <k=v>` with their argument
        rest = rest[2:] if rest[0] in ('-C', '-c', '--git-dir', '--work-tree') else rest[1:]
    sub, rest = (rest[0], rest[1:]) if rest else ('', [])
    if sub == 'apply':
        return [] if any(a in ('--check', '--stat', '--numstat', '--summary') for a in rest) else [PROJECT]
    if sub == 'checkout':
        if '--' in rest:
            return rest[rest.index('--') + 1:] or [PROJECT]
        return [PROJECT] if '.' in rest else []
    if sub == 'restore':
        named = [a for a in (rest[rest.index('--') + 1:] if '--' in rest else operands(rest))]
        return named or [PROJECT]
    if sub == 'reset':
        return [PROJECT] if '--hard' in rest else []
    if sub == 'stash':
        return [PROJECT] if set(rest) & {'pop', 'apply'} else []
    return [PROJECT] if sub in ('clean', 'am') else []


def _script_paths(script, cwd):
    """The paths a file-writing script names (its quoted literals that look like paths: no whitespace, a `/` or an
    extension), resolved from `cwd`; PROJECT when it names none."""
    literals = [x for x in re.findall(r'[\'"]([^\'"]+)[\'"]', script)
                if '://' not in x and not re.search(r'\s', x) and ('/' in x or re.search(r'\.\w+$', x))]
    return [resolve(x, cwd) for x in literals] or [PROJECT]
