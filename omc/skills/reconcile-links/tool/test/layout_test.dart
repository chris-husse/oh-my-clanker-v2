import 'dart:io';

import 'package:docs_links/docs_links.dart';
import 'package:path/path.dart' as p;
import 'package:test/test.dart';

void main() {
  late Directory tmp;
  String repo() => '${tmp.path}/repo';
  String git(List<String> a) {
    final r = Process.runSync('git', ['-C', repo(), '-c', 'user.email=t@t', '-c', 'user.name=t', ...a]);
    if (r.exitCode != 0) fail('git $a: ${r.stderr}');
    return (r.stdout as String).trim();
  }

  void put(String rel, String text) => File('${repo()}/$rel')
    ..parent.createSync(recursive: true)
    ..writeAsStringSync(text);

  setUp(() {
    tmp = Directory.systemTemp.createTempSync('layout-');
    Directory(repo()).createSync();
    git(['init', '-q', '-b', 'main']);
  });
  tearDown(() => tmp.deleteSync(recursive: true));

  group('layoutOf', () {
    test('without omc/config.yaml: the vault docs/, the log decision-log.md in it', () {
      final l = layoutOf(repo());
      expect(l.vault, p.join(repo(), 'docs'));
      expect(l.label, 'docs');
      expect(l.log, 'decision-log.md');
    });

    test('paths.decision_log of omc/config.yaml: the vault its top folder, the log relative to it', () {
      put('omc/config.yaml', 'base: main\npaths:\n  protected: []\n  decision_log: notes/log/decisions.md  # the log\n');
      final l = layoutOf(repo());
      expect(l.vault, p.join(repo(), 'notes'));
      expect(l.label, 'notes');
      expect(l.log, 'log/decisions.md');
    });

    test('a log at the root: the vault is the repository', () {
      put('omc/config.yaml', 'paths:\n  decision_log: decisions.md\n');
      final l = layoutOf(repo());
      expect(l.vault, repo());
      expect(l.label, '.');
      expect(l.log, 'decisions.md');
    });

    test('a config without paths, or without decision_log: the default', () {
      put('omc/config.yaml', 'base: main\n');
      expect(layoutOf(repo()).log, 'decision-log.md');
      put('omc/config.yaml', 'paths:\n  briefs: tasks/\n');
      expect(layoutOf(repo()).vault, p.join(repo(), 'docs'));
    });
  });

  test('links-check over a repository with no docs/ prints OK and exits 0', () {
    put('README.md', '# A project\n');
    git(['add', '-A']);
    git(['commit', '-q', '-m', 'one']);
    final out = StringBuffer();
    expect(linksCheck(repo(), out), 0);
    expect(out.toString(), 'OK\n');
  });

  test('pin-links over a repository with no docs/ pins nothing and exits 0', () {
    put('README.md', '# A project\n');
    git(['add', '-A']);
    git(['commit', '-q', '-m', 'one']);
    final out = StringBuffer(), err = StringBuffer();
    expect(pinLinksIn(repo(), out, err), 0);
    expect(out.toString(), 'pinned 0 links\n');
    expect(err.toString(), isEmpty);
  });

  test('the configured log is history: its link to a heading gone is unpinned, and pin-links pins it', () {
    put('omc/config.yaml', 'paths:\n  decision_log: notes/the-log.md\n');
    put('notes/stories/worker.md', '# Stories\n\n### W2 — Begin the shift\n\nText.\n\n### W3 — Gone soon\n\nText.\n');
    put('notes/the-log.md', '# Decision Log\n\n### 1 A ruling\n\nAbout [W3](stories/worker.md#W3%20—%20Gone%20soon).\n');
    git(['add', '-A']);
    git(['commit', '-q', '-m', 'one']);
    final one = git(['rev-parse', 'HEAD']).substring(0, 12);
    put('notes/stories/worker.md', '# Stories\n\n### W2 — Begin the shift\n\nText.\n');
    git(['commit', '-q', '-am', 'two']);
    final out = StringBuffer();
    expect(linksCheck(repo(), out), 1);
    expect(out.toString(), contains('PROBLEM: notes/the-log.md:5: unpinned: '));
    final pinned = StringBuffer();
    expect(pinLinksIn(repo(), pinned, StringBuffer()), 0);
    expect(pinned.toString(), 'pinned 1 links\n');
    expect(File('${repo()}/notes/the-log.md').readAsStringSync(), contains('Gone%20soon "git:$one")'));
    final again = StringBuffer();
    expect(linksCheck(repo(), again), 0);
    expect(again.toString(), 'OK\n');
  });
}
