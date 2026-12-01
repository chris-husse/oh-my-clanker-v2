"""A: `just install` into a project, and the machinery it keeps on the machine."""
import json
import os
import sys
import unittest

EH = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if EH not in sys.path:
    sys.path.insert(0, EH)
from harness.container import PROJECT, Scenario, install_omc  # noqa: E402
from scenarios.helpers import (  # noqa: E402
    STARTER, CLAUDE_MD, MARKET, REF, install_from, settle, NO_CLAUDE, clone_v2, commit_in, plugins, omc2_entries,
    marketplaces, manifest_version, bump_manifests, component_counts, section_parts)


class Install(Scenario):
    TIER = 't0'

    def test_A1_fresh_install(self):
        """Fresh install writes omc/, VERSION, the seeded omc/AGENTS.md, the justfile import and the .cache/ ignore."""
        with self.container('vanilla') as c:
            before = c.exec('ls -A').out.split()
            self.assertNotIn('omc', before)
            root_docs = {name: c.exists(name) for name in ('AGENTS.md', 'CLAUDE.md')}
            self.assertEqual(root_docs, {'AGENTS.md': False, 'CLAUDE.md': False})  # vanilla has none

            r = install_omc(c)
            self.assertIn('installed omc', r.out)

            self.assertEqual(c.get('omc/VERSION').strip(), c.exec('git -C /v2 rev-parse HEAD').out.strip())
            self.assertEqual(c.get('omc/AGENTS.md'), c.exec(['python3', '-I', '-c', STARTER]).out)
            self.assertEqual(c.get('justfile').rstrip('\n').splitlines()[-1], "import 'omc/omc.just'")
            self.assertIn('.cache/', c.get('.gitignore').splitlines())
            self.assertTrue(c.exec('test ! -e .claude', check=False).ok)
            self.assertEqual({name: c.exists(name) for name in root_docs}, root_docs)

            c.exec('git add -A && git commit -qm "omc: install"')
            self.assertEqual(c.exec('git status --porcelain --ignored=no').out, '')

            self.assertIn('omc2:begin', c.get('/home/tester/.claude/CLAUDE.md'))
            plugins = json.loads(c.exec('claude plugin list --json').out)
            mine = [p for p in plugins if p.get('id') == 'omc2@oh-my-clanker-v2']
            self.assertEqual(len(mine), 1, plugins)
            self.assertIs(mine[0].get('enabled'), True, mine[0])
            self.assertFalse(mine[0].get('errors'), mine[0])

    def assertHealthy(self, c, version=None):
        """Exactly one omc2 entry: enabled, loading, at `version` (the /v2 manifest's by default)."""
        mine = omc2_entries(c)
        self.assertEqual(len(mine), 1, mine)
        self.assertIs(mine[0].get('enabled'), True, mine[0])
        self.assertFalse(mine[0].get('errors'), mine[0])
        self.assertEqual(mine[0].get('version'), version or manifest_version(c))
        return mine[0]

    def assertSkillsOnly(self, c):
        """The plugin offers skills and its hook and nothing else: a root `agents/` folder would show up as agents."""
        counts = component_counts(c)
        self.assertGreater(counts.get('Skills', 0), 0, counts)
        self.assertEqual({k: n for k, n in counts.items() if n and k not in ('Skills', 'Hooks')}, {}, counts)
        self.assertEqual(counts.get('Agents', 0), 0, counts)

    def test_A2_global_section(self):
        """The omc2 section is added once, replaced in place, never touches the user's text and refuses a broken file."""
        with self.container('vanilla') as c:
            user = 'My own rules\n\n- be terse\n- no emojis\n'
            c.put(CLAUDE_MD, user)

            r = install_omc(c)
            self.assertEqual(r.code, 0, r)
            self.assertIn(f'SECTION claude created {CLAUDE_MD}', r.out)
            first = c.get_bytes(CLAUDE_MD)
            self.assertEqual(first.count(b'omc2:begin'), 1)
            self.assertEqual(first.count(b'omc2:end'), 1)
            self.assertTrue(first.startswith(user.encode()), 'the user text is a byte-identical prefix')
            after = b'\nA user line after the omc2 section\n'
            c.put_bytes('/tmp/after', after)
            c.exec(f'cat /tmp/after >> {CLAUDE_MD}')
            first = c.get_bytes(CLAUDE_MD)
            self.assertEqual(section_parts(first)[2], after)
            settle(c)

            r = install_omc(c)
            self.assertIn('SECTION claude current', r.out)
            self.assertEqual(c.get_bytes(CLAUDE_MD), first)
            settle(c)

            v2b = clone_v2(c, 'v2b')
            c.exec(f"echo 'A sentence only the clone has.' >> {v2b}/instructions/global.md")
            commit_in(c, v2b, 'test: change the global section')
            r = install_from(c, v2b)
            self.assertIn('SECTION claude updated', r.out)
            second = c.get_bytes(CLAUDE_MD)
            self.assertEqual(second.count(b'omc2:begin'), 1)
            self.assertIn(b'A sentence only the clone has.', second)
            self.assertNotIn(b'A sentence only the clone has.', first)
            self.assertTrue(second.startswith(user.encode()))
            self.assertEqual(second.count(b'omc2:end'), 1)
            (head1, section1, tail1), (head2, section2, tail2) = section_parts(first), section_parts(second)
            self.assertEqual(head2, head1, 'the text before the section')
            self.assertEqual(tail2, after, 'the user line after the section survives byte for byte')
            self.assertNotEqual(section2, section1, 'the section is replaced where it stood')
            settle(c)

            c.exec(f"sed -i '/omc2:end/d' {CLAUDE_MD}")
            broken = c.get_bytes(CLAUDE_MD)
            r = install_from(c, v2b, check=False)
            self.assertEqual(r.code, 2, r)
            self.assertIn('malformed omc2 section markers', r.err)
            self.assertEqual(c.get_bytes(CLAUDE_MD), broken, 'a broken file is left as it is')
            settle(c)

            c.exec('cd /home/tester/.claude && cp CLAUDE.md real.md && rm CLAUDE.md && ln -s real.md CLAUDE.md')
            kept = c.get_bytes('/home/tester/.claude/real.md')
            r = install_from(c, v2b, check=False)
            self.assertEqual(r.code, 2, r)
            self.assertIn('is a symlink', r.err)
            self.assertTrue(c.exec(f'test -L {CLAUDE_MD}', check=False).ok, 'still a symlink')
            self.assertEqual(c.get_bytes('/home/tester/.claude/real.md'), kept)

    def test_A3_plugin_registered_once(self):
        """After install the omc2 plugin is listed once, enabled, at the manifest's version; a second project keeps one."""
        with self.container('vanilla') as c:
            install_omc(c)
            self.assertHealthy(c)
            self.assertSkillsOnly(c)
            ours = [m for m in marketplaces(c) if m['name'] == MARKET]
            self.assertEqual([(m['source'], m['path']) for m in ours], [('directory', '/v2')])

            c.exec('mkdir /work/second && cd /work/second && git init -q && git commit -q --allow-empty -m init',
                   cwd='/work')
            r = install_from(c, project='/work/second')
            self.assertEqual(r.code, 0, r)
            self.assertIn('PLUGIN claude current', r.out)
            self.assertHealthy(c)
            self.assertSkillsOnly(c)
            self.assertEqual(len([p for p in plugins(c) if p.get('id') == REF]), 1)

    def test_A4_marketplace_and_updates(self):
        """A marketplace registered from elsewhere is replaced, a dangling one repaired, a version bump updates."""
        with self.container('vanilla') as c:
            c.exec('cp -a /v2 /tmp/other-v2')  # the same manifests, another directory
            c.exec('claude plugin marketplace add /tmp/other-v2')
            self.assertEqual([m['path'] for m in marketplaces(c) if m['name'] == MARKET], ['/tmp/other-v2'])
            r = install_from(c)
            self.assertIn(f'replacing the {MARKET} marketplace', r.out)
            self.assertHealthy(c)
            self.assertEqual([m['path'] for m in marketplaces(c) if m['name'] == MARKET], ['/v2'])
            settle(c)

            gone = clone_v2(c, 'v2gone')
            c.exec(f'claude plugin marketplace remove {MARKET} --scope user && claude plugin marketplace add {gone}')
            c.exec(f'rm -rf {gone}')
            self.assertEqual([m['path'] for m in marketplaces(c) if m['name'] == MARKET], [gone], 'dangling')
            r = install_from(c)
            self.assertIn(f'replacing the {MARKET} marketplace', r.out)
            self.assertHealthy(c)
            self.assertEqual([m['path'] for m in marketplaces(c) if m['name'] == MARKET], ['/v2'])
            settle(c)

            old = manifest_version(c)
            v2b = clone_v2(c, 'v2b')
            r = install_from(c, v2b)  # the clone replaces /v2 as the marketplace (removing a marketplace drops its plugin)
            self.assertIn('PLUGIN claude installed', r.out)
            settle(c)
            self.assertIn('PLUGIN claude current', install_from(c, v2b).out)  # the same marketplace, the same version
            settle(c)
            new = '2.0.99'
            bump_manifests(c, v2b, old, new)
            commit_in(c, v2b, 'test: bump the plugin version')
            self.assertEqual(manifest_version(c, v2b), new)
            r = install_from(c, v2b)
            self.assertIn('PLUGIN claude updated', r.out)
            self.assertHealthy(c, new)
            self.assertSkillsOnly(c)

    def test_A5_missing_and_failing_claude(self):
        """A dirty project stops the install before the machinery; no claude means SKIPPED; a failing claude exits 2."""
        with self.container('vanilla') as c:
            c.exec('touch stray')
            r = install_from(c, check=False)
            self.assertEqual(r.code, 2, r)
            self.assertIn('is dirty', r.err)
            self.assertFalse(c.exists(CLAUDE_MD))
            c.exec('rm stray')

            dirs = c.exec('mkdir -p /tmp/nobin && for t in git just uv python3 node sh bash; do '
                          'ln -s "$(command -v $t)" /tmp/nobin/$t; done; ls /tmp/nobin').out.split()
            self.assertEqual(sorted(dirs), ['bash', 'git', 'just', 'node', 'python3', 'sh', 'uv'])
            self.assertTrue(c.exec('export PATH=/tmp/nobin; ! command -v claude', check=False).ok)
            before = c.exec('find /home/tester/.claude -print 2>/dev/null | sort', check=False).out
            # no claude at all: not on PATH and no config dir (the image's ~/.claude holds its baked superpowers
            # plugin, so this call names a config dir that does not exist)
            r = c.exec(f'export PATH=/tmp/nobin CLAUDE_CONFIG_DIR={NO_CLAUDE}; cd /v2 && just install {PROJECT} '
                       '--no-launch', timeout=300)
            self.assertEqual(r.code, 0, r)
            self.assertIn(f'SKIPPED claude (not on PATH, no {NO_CLAUDE})', r.out)
            self.assertFalse(c.exists(NO_CLAUDE))
            self.assertIn('SKIPPED codex (not on PATH', r.out)
            self.assertNotIn('SECTION', r.out)
            self.assertEqual(c.exec('find /home/tester/.claude -print 2>/dev/null | sort', check=False).out, before)
            self.assertFalse(c.exists(CLAUDE_MD))
            settle(c)

            real = c.exec('command -v claude').out.strip()
            c.put('/tmp/shim/claude', '#!/bin/bash\nif [ "$1 $2 $3" = "plugin marketplace add" ]; then\n'
                                      '    echo "boom: refused" >&2\n    exit 1\nfi\n'
                                      f'exec {real} "$@"\n')
            c.exec('chmod +x /tmp/shim/claude')
            r = c.exec(f'export PATH=/tmp/shim:$PATH; cd /v2 && just install {PROJECT} --no-launch', check=False,
                       timeout=300)
            self.assertEqual(r.code, 2, r)
            self.assertIn('`claude plugin marketplace add', r.err)
            self.assertIn('run `just install` again', r.err)
            self.assertIn('failed (exit 1)', r.err)
            self.assertEqual(omc2_entries(c), [], 'the plugin was not installed')

    def test_A6_update_merge(self):
        """Updating merges three ways: a clean change and a new file land, a conflict gets labelled markers and a deleted-
        but-edited file is kept; omc/bin and omc/hook are never touched; exit 1, VERSION moves, the report lists it."""
        conflicted = 'omc/skills/explain/SKILL.md'
        kept = 'omc/skills/summarize-todos/SKILL.md'
        clean = 'omc/skills/pose-questions/SKILL.md'
        added = 'omc/skills/e2e-new/SKILL.md'
        mine = {'omc/bin/mine': 'echo mine\n', 'omc/bin/check': 'echo the project check\n',
                'omc/hook/investigation/investigation-context.prod.md': 'the project knows prod\n'}
        with self.container('vanilla') as c:
            install_omc(c)
            base = c.get('omc/VERSION').strip()
            for rel, text in mine.items():
                c.put(rel, text)
            c.exec(f"echo 'the project line' >> {conflicted} && echo 'the project line' >> {kept} "
                   "&& sed -i 's/^base: main/base: develop/' omc/config.yaml")
            self.assertIn('base: develop', c.get('omc/config.yaml'))
            settle(c)
            guarded = 'find omc/bin omc/hook -type f | sort | xargs sha256sum'
            before = c.exec(guarded).out
            self.assertEqual(len(before.splitlines()), len(mine), before)
            kept_before, clean_before = c.get_bytes(f'{PROJECT}/{kept}'), c.get_bytes(f'{PROJECT}/{clean}')

            v2n = clone_v2(c, 'v2n')
            c.exec(f"echo 'omc line' >> {v2n}/{conflicted} && echo 'omc line' >> {v2n}/{clean} "
                   f"&& git -C {v2n} rm -q {kept} && mkdir -p {v2n}/omc/skills/e2e-new "
                   f"&& echo '# e2e-new' > {v2n}/{added} "
                   f"&& echo 'omc check' >> {v2n}/omc/bin/check && echo 'omc extra' > {v2n}/omc/bin/extra "
                   f"&& mkdir -p {v2n}/omc/hook/investigation "
                   f"&& echo 'omc prod' > {v2n}/omc/hook/investigation/investigation-context.prod.md "
                   f"&& echo 'omc hook' > {v2n}/omc/hook/new")
            commit_in(c, v2n, 'test: update omc')
            new = c.exec(f'git -C {v2n} rev-parse HEAD').out.strip()
            self.assertNotEqual(new, base)
            self.assertEqual(c.exec(f'git -C {v2n} ls-files omc/bin omc/hook').out.split(),
                             ['omc/bin/build', 'omc/bin/check', 'omc/bin/extra', 'omc/bin/verify', 'omc/hook/investigation/'
                              'investigation-context.prod.md', 'omc/hook/new'], 'v2 commits them')

            r = install_from(c, v2n, check=False)
            self.assertEqual(r.code, 1, r)
            lines = [l for l in r.out.splitlines() if l.startswith(('CONFLICT', 'KEPT'))]
            self.assertEqual(lines, [f'CONFLICT {conflicted}', f'KEPT {kept} (changed here, deleted in omc)'], r.out)
            self.assertEqual(c.get('omc/VERSION').strip(), new)

            text = c.get(conflicted)
            for marker in (f'<<<<<<< project\n', f'||||||| omc {base[:7]}\n', f'>>>>>>> omc {new[:7]}\n'):
                self.assertEqual(text.count(marker), 1, (marker, text))
            self.assertRegex(text, r'<<<<<<< project\nthe project line\n\|\|\|\|\|\|\| omc [0-9a-f]{7}\n=======\nomc line\n')
            self.assertEqual(c.get_bytes(f'{PROJECT}/{kept}'), kept_before, 'the project\'s copy is kept')
            self.assertTrue(c.get(clean).endswith('omc line\n'), 'the clean change landed')
            self.assertNotEqual(c.get_bytes(f'{PROJECT}/{clean}'), clean_before)
            self.assertNotIn('<<<<<<<', c.get(clean))
            self.assertEqual(c.get(added), '# e2e-new\n', 'the new file landed')
            self.assertIn('base: develop', c.get('omc/config.yaml'), 'an edit omc did not change stays')

            self.assertEqual(c.exec(guarded).out, before, 'omc/bin and omc/hook are byte-identical')
            for rel in ('omc/bin/extra', 'omc/hook/new'):
                self.assertFalse(c.exists(rel), f'{rel} is not shipped')
            self.assertEqual({rel: c.get(rel) for rel in mine}, mine)

            report = c.get('.cache/omc/install-report').splitlines()
            self.assertEqual([l for l in report if l.startswith(('CONFLICT', 'KEPT'))], lines)
            self.assertEqual(report[:3], ['mode: update', f'from: {base}', f'to: {new}'])

    def test_A7_beside_the_v1_plugin(self):
        """omc2 installed next to the v1 omc plugin: both listed enabled and loading, their skill names namespaced."""
        with self.container('vanilla') as c:
            c.exec('git clone -q /opt/omc-v1.git /tmp/omc-v1')
            c.exec('claude plugin marketplace add /tmp/omc-v1')
            c.exec('claude plugin install omc@oh-my-clanker --scope user')
            install_omc(c)

            listed = plugins(c)
            for ref in (REF, 'omc@oh-my-clanker'):
                mine = [p for p in listed if p.get('id') == ref]
                self.assertEqual(len(mine), 1, listed)
                self.assertIs(mine[0].get('enabled'), True, mine[0])
                self.assertFalse(mine[0].get('errors'), mine[0])
            # the image's own: claude-plugins-official, whose superpowers plugin the pipeline hands off to
            self.assertEqual(sorted(m['name'] for m in marketplaces(c)),
                             ['claude-plugins-official', 'oh-my-clanker', MARKET])

            v2 = c.exec(f'claude plugin details {REF}').out
            v1 = c.exec('claude plugin details omc@oh-my-clanker').out
            self.assertIn('(omc2)', v2.splitlines()[0])
            self.assertIn('(omc)', v1.splitlines()[0])
            self.assertNotIn('(omc2)', v1.splitlines()[0])
            for details in (v2, v1):  # both ship a `verify`: each is served as <plugin>:verify, so they cannot collide
                skills = next(l for l in details.splitlines() if l.strip().startswith('Skills ('))
                self.assertIn('verify', skills.split(')', 1)[1].replace(',', ' ').split())


if __name__ == '__main__':
    unittest.main()
