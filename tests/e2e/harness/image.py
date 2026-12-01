"""The e2e image `omc2-e2e:<sha12>`: built from tests/e2e/Dockerfile, reused while its inputs are unchanged.

The tag hashes versions.env, the Dockerfile, entrypoint.sh, omc/pyproject.toml, omc/uv.lock, the links tool's pubspec files
and the testbed's `main`
sha (from `git ls-remote`, or from a local checkout given as `testbed_src` or `TESTBED_SRC`). The image carries that
sha as the label `omc2e.testbed-sha`.

    python3 -I tests/e2e/harness/image.py build [--refresh-testbed]   build when missing (or re-clone the mirrors)
    python3 -I tests/e2e/harness/image.py tag                         print the tag the current inputs give
    python3 -I tests/e2e/harness/image.py versions                    host versions next to the pinned ones
"""
import hashlib
import os
import shutil
import subprocess
import sys
import tempfile
import time

EH = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
REPO = os.path.dirname(os.path.dirname(EH))
TESTBED_URL = 'https://github.com/chris-husse/oh-my-clanker-v2-testbed.git'
LABEL = 'omc2e.testbed-sha'
OMC_PY = ('pyproject.toml', 'uv.lock')
LINKS_TOOL = os.path.join('skills', 'reconcile-links', 'tool')  # its pubspec.yaml and pubspec.lock, whose packages are pre-fetched
LINKS_FILES = ('pubspec.yaml', 'pubspec.lock')


def hashed_files():
    return [os.path.join(EH, n) for n in ('versions.env', 'Dockerfile', 'entrypoint.sh')] + \
        [os.path.join(REPO, 'omc', n) for n in OMC_PY] + \
        [os.path.join(REPO, 'omc', LINKS_TOOL, n) for n in LINKS_FILES]


def versions():
    with open(os.path.join(EH, 'versions.env'), encoding='utf-8') as f:
        return dict(line.strip().split('=', 1) for line in f if line.strip() and not line.startswith('#'))


def main_sha(testbed_src=None):
    """The testbed's `main` sha: of the local checkout `testbed_src`, else of the remote."""
    if testbed_src:
        cmd = ['git', '-C', testbed_src, 'rev-parse', '--verify', 'refs/heads/main^{commit}']
    else:
        cmd = ['git', 'ls-remote', TESTBED_URL, 'refs/heads/main']
    out = subprocess.run(cmd, capture_output=True, text=True, check=True, timeout=60).stdout.split()
    if not out:
        raise RuntimeError(f'no main branch in {testbed_src or TESTBED_URL}')
    return out[0]


def compute_tag(testbed_sha):
    h = hashlib.sha256()
    for path in hashed_files():
        with open(path, 'rb') as f:
            data = f.read()
        h.update(f'{os.path.relpath(path, REPO)}\0{len(data)}\0'.encode())
        h.update(data)
    h.update(f'testbed\0{testbed_sha}'.encode())
    return f'omc2-e2e:{h.hexdigest()[:12]}'


def exists(tag):
    return subprocess.run(['docker', 'image', 'inspect', tag], capture_output=True).returncode == 0


def testbed_sha(tag):
    """The testbed `main` sha baked into the image `tag`."""
    return subprocess.run(['docker', 'image', 'inspect', '--format', f'{{{{ index .Config.Labels "{LABEL}" }}}}',
                           tag], capture_output=True, text=True, check=True).stdout.strip()


def ensure(refresh_testbed=False, testbed_src=None, stream=False):
    """Return the tag of the image for the current inputs, building it when missing or when `refresh_testbed`."""
    testbed_src = testbed_src or os.environ.get('TESTBED_SRC') or None
    sha = main_sha(testbed_src)
    tag = compute_tag(sha)
    if refresh_testbed or not exists(tag):
        build(tag, sha, testbed_src, refresh=time.time_ns() if refresh_testbed else 0, stream=stream)
    return tag


def build(tag, sha, testbed_src, *, refresh, stream):
    with tempfile.TemporaryDirectory(prefix='omc2e-image-') as ctx:
        for name in ('Dockerfile', 'entrypoint.sh'):
            shutil.copy(os.path.join(EH, name), ctx)
        os.mkdir(os.path.join(ctx, 'omc-py'))
        for name in OMC_PY:
            shutil.copy(os.path.join(REPO, 'omc', name), os.path.join(ctx, 'omc-py'))
        os.mkdir(os.path.join(ctx, 'omc-links'))
        for name in LINKS_FILES:
            shutil.copy(os.path.join(REPO, 'omc', LINKS_TOOL, name), os.path.join(ctx, 'omc-links'))
        tb = os.path.join(ctx, 'testbed')
        os.mkdir(tb)
        if testbed_src:
            mirror = os.path.join(tb, 'testbed.git')
            subprocess.run(['git', 'clone', '-q', '--mirror', testbed_src, mirror], check=True)
            # The context's layer keeps this config: it must not name the host path
            subprocess.run(['git', '-C', mirror, 'remote', 'set-url', 'origin', TESTBED_URL], check=True)
        else:
            open(os.path.join(tb, '.remote'), 'w').close()
        args = {**versions(), 'TESTBED_SHA': sha, 'REFRESH': str(refresh)}
        cmd = ['docker', 'build', '--progress', 'plain', '-t', tag, '--label', f'{LABEL}={sha}']
        for k, v in args.items():
            cmd += ['--build-arg', f'{k}={v}']
        cmd.append(ctx)
        if stream:
            subprocess.run(cmd, check=True)
            return
        r = subprocess.run(cmd, capture_output=True, text=True)
        if r.returncode:
            raise RuntimeError(f'docker build of {tag} failed ({r.returncode}):\n{(r.stdout + r.stderr)[-6000:]}')


def host_version(cmd):
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=30)
    except (OSError, subprocess.TimeoutExpired):
        return '-'
    return (r.stdout.strip() or r.stderr.strip() or '-').splitlines()[0]


def print_versions():
    pinned = versions()
    rows = [('node', 'NODE_VERSION', ['node', '--version']),
            ('claude', 'CLAUDE_VERSION', ['claude', '--version']),
            ('uv', 'UV_VERSION', ['uv', '--version']),
            ('just', 'JUST_VERSION', ['just', '--version']),
            ('wt', 'WT_VERSION', ['wt', '--version']),
            ('dart', 'DART_VERSION', ['dart', '--version'])]
    print(f'{"tool":8} {"pinned":12} host')
    for name, key, cmd in rows:
        print(f'{name:8} {pinned[key]:12} {host_version(cmd)}')


def main(argv):
    if argv[:1] == ['build'] and set(argv[1:]) <= {'--refresh-testbed'}:
        print(ensure(refresh_testbed='--refresh-testbed' in argv, stream=True))
    elif argv == ['tag']:
        print(compute_tag(main_sha(os.environ.get('TESTBED_SRC') or None)))
    elif argv == ['versions']:
        print_versions()
    else:
        print(__doc__, file=sys.stderr)
        return 2
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
