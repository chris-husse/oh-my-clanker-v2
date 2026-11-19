import 'dart:io';

import 'package:docs_links/docs_links.dart';
import 'package:test/test.dart';

late Directory _tmp;

String get _docs => '${_tmp.path}/docs';
String get _features => '${_tmp.path}/features';

void _write(String root, Map<String, String> files) {
  for (final e in files.entries) {
    File('$root/${e.key}')
      ..parent.createSync(recursive: true)
      ..writeAsStringSync(e.value);
  }
}

/// A vault under a fresh temporary directory: the two theme files (T05 replaced by [t05] when given) plus [extra].
Vault _vault({String? t05, Map<String, String> extra = const {}}) {
  _write(_docs, {'design/T05-x.md': t05 ?? _t05, 'design/T08-y.md': _t08, ...extra});
  return Vault.dir(_docs);
}

/// A features root holding [files] (path under the root -> content).
void _feats(Map<String, String> files) {
  Directory(_features).createSync(recursive: true);
  _write(_features, files);
}

const _t05 = '## T5 X\n'
    '\n'
    '### T5.1 Alpha\n'
    '\n'
    '- [R5.1-1] A rule that wraps\n' // 5
    '  across a line.\n'
    '  (12.1; 12.2)\n' // 7
    '- [R5.1-2] See R5.1-1: a pointer.\n' // 8
    '- [R5.1-3] A rule no scenario tags.\n' // 9
    '  (12.3)\n'
    '- [R5.1-4] A rule no view can show.\n' // 11
    '  (12.4)\n'
    '  [E2E: UNCOVERED]\n' // 13
    '\n'
    '### T5.x (no subtheme fits)\n'
    '\n'
    '- [R5.x-1] A loose rule.\n' // 17
    '  (12.5)\n';

const _t08 = '## T8 Y\n'
    '\n'
    '### T8.1 Beta\n'
    '\n'
    '- [R8.1-1] Another theme\'s rule.\n' // 5
    '  (13.1)\n'
    '- [R8.1-2] A rule of a theme not derived yet.\n' // 7
    '  (13.2)\n';

/// A feature file's two header lines for subtheme [id] of [v]: the line `just rules-header` prints and `Feature: <heading>`.
String _header(Vault v, String id) {
  final h = featureHeader(v, id)!;
  return '$h\nFeature: ${_ref(v, id).split('@').first}\n';
}

/// Line 1 of [id]'s feature file without its `# Rules: ` prefix: `<heading>@<hash>`.
String _ref(Vault v, String id) => featureHeader(v, id)!.substring('# Rules: '.length);

/// The first feature file: scenario order E5.1-3 then E5.1-2, an outline with its own Examples tags.
String _alpha(Vault v) => '${_header(v, 'T5.1')}'
    '\n'
    '  @E5.1-1 @R5.1-1\n'
    '  Scenario: first\n' // 5
    '    Given something\n'
    '\n'
    '  @E5.1-3 @R5.1-1 @R5.1-2\n'
    '  Scenario: third, written second\n' // 9
    '    Given something\n'
    '\n'
    '  @E5.1-2 @R5.1-1 @R8.1-1 @open\n'
    '  Scenario Outline: second\n' // 13
    '    Given <x>\n'
    '\n'
    '    @E5.1-9 @R5.1-3\n'
    '    Examples:\n'
    '      | x |\n'
    '      | 1 |\n';

String _loose(Vault v) => '${_header(v, 'T5.x')}'
    '\n'
    '  @E5.x-1 @R5.x-1 @R5.1-1 @R5.1-1\n'
    '  Scenario: loose\n'
    '    Given something\n';

/// The default vault and the two feature files over it; the vault.
Vault _base() {
  final v = _vault();
  _feats({'T05-x/T5.1-alpha.feature': _alpha(v), 'T05-x/T5.x-loose.feature': _loose(v)});
  return v;
}

List<String> _kinds(List<Problem> ps) => [for (final p in ps) '${p.kind} ${p.file}:${p.line}'];

List<Problem> _check(Vault v) => checkE2e(v, _features);

List<Problem> _stale(Vault v) => _check(v).where((p) => p.kind == 'stale-rule').toList();

/// Runs the writer once over a fresh read of the vault; the files it changed.
int _writeOnce() {
  final v = Vault.dir(_docs);
  final rules = ruleEntries(v);
  return writeE2eLines(v, rules, wantedE2e(rules, readFeatures(_features).scenarios));
}

String _read(String rel) => File('$_docs/$rel').readAsStringSync();

void main() {
  setUp(() => _tmp = Directory.systemTemp.createTempSync('e2e-'));
  tearDown(() => _tmp.deleteSync(recursive: true));

  group('ruleEntries', () {
    test('a wrapped rule ends on its sources line; a See rule is a pointer; .x subthemes', () {
      final rules = {for (final r in ruleEntries(_vault())) r.id: r};
      expect(rules.keys, ['R5.1-1', 'R5.1-2', 'R5.1-3', 'R5.1-4', 'R5.x-1', 'R8.1-1', 'R8.1-2']);
      final r1 = rules['R5.1-1']!;
      expect([r1.file, r1.subtheme, r1.line, r1.lastLine, r1.pointer, r1.e2e], ['design/T05-x.md', 'T5.1', 5, 7, false, null]);
      final r2 = rules['R5.1-2']!;
      expect([r2.line, r2.lastLine, r2.pointer], [8, 8, true]);
      final r4 = rules['R5.1-4']!;
      expect([r4.lastLine, r4.e2e], [12, 'UNCOVERED']);
      expect(rules['R5.x-1']!.subtheme, 'T5.x');
      expect(rules['R8.1-1']!.file, 'design/T08-y.md');
    });

    test('a rule with nested items keeps them; a written line is read', () {
      const t = '### T5.1 Alpha\n\n- [R5.1-1] Rows:\n  - one;\n  - two.\n  More. (12.1)\n  [E2E: E5.1-1, E5.1-2]\n- [R5.1-2] Next.\n';
      final r = ruleEntries(_vault(t05: t)).first;
      expect([r.line, r.lastLine, r.e2e], [3, 6, 'E5.1-1, E5.1-2']);
    });
  });

  group('readFeatures', () {
    test('scenarios by file and line; the Examples tags ignored; headers; the derived subthemes', () {
      final v = _base();
      _feats({'.gitkeep': '', 'T07-z/.gitkeep': ''});
      final f = readFeatures(_features);
      expect([for (final s in f.scenarios) '${s.file}:${s.line} ${s.id} ${s.rules.join(' ')}${s.open ? ' open' : ''}'], [
        'T05-x/T5.1-alpha.feature:5 E5.1-1 R5.1-1',
        'T05-x/T5.1-alpha.feature:9 E5.1-3 R5.1-1 R5.1-2',
        'T05-x/T5.1-alpha.feature:13 E5.1-2 R5.1-1 R8.1-1 open',
        'T05-x/T5.x-loose.feature:5 E5.x-1 R5.x-1 R5.1-1 R5.1-1',
      ]);
      expect([for (final h in f.headers) '${h.file}:${h.line} ${h.ref} | ${h.feature}'], [
        'T05-x/T5.1-alpha.feature:1 ${_ref(v, 'T5.1')} | T5.1 Alpha',
        'T05-x/T5.x-loose.feature:1 ${_ref(v, 'T5.x')} | T5.x (no subtheme fits)',
      ]);
      expect(f.derivedSubthemes, {'T5.1', 'T5.x'});
    });

    test('no features root: nothing', () {
      final f = readFeatures(_features);
      expect([f.scenarios, f.headers, f.derivedSubthemes], [isEmpty, isEmpty, isEmpty]);
    });
  });

  test('wantedE2e: feature-path order then scenario order, each once; other themes; @open counts; no pointer', () {
    _base();
    final w = wantedE2e(ruleEntries(_vault()), readFeatures(_features).scenarios);
    expect(w, {
      'R5.1-1': 'E5.1-1, E5.1-3, E5.1-2, E5.x-1',
      'R5.x-1': 'E5.x-1',
      'R8.1-1': 'E5.1-2',
    });
  });

  group('writeE2eLines', () {
    test('inserts after the sources, keeps UNCOVERED, skips pointers; a second run changes nothing', () {
      _base();
      _vault();
      expect(_writeOnce(), 2);
      expect(
          _read('design/T05-x.md'),
          _t05
              .replaceFirst('  (12.1; 12.2)\n', '  (12.1; 12.2)\n  [E2E: E5.1-1, E5.1-3, E5.1-2, E5.x-1]\n')
              .replaceFirst('  (12.5)\n', '  (12.5)\n  [E2E: E5.x-1]\n'));
      expect(_read('design/T08-y.md'), _t08.replaceFirst('  (13.1)\n', '  (13.1)\n  [E2E: E5.1-2]\n'));
      expect(_writeOnce(), 0);
    });

    test('replaces a stale line and removes the line of a rule no tag names any more', () {
      final t = _t05
          .replaceFirst('  (12.1; 12.2)\n', '  (12.1; 12.2)\n  [E2E: E5.1-7]\n')
          .replaceFirst('  (12.3)\n', '  (12.3)\n  [E2E: E5.1-8]\n');
      final v = _vault(t05: t);
      _feats({'T05-x/T5.1-alpha.feature': '${_header(v, 'T5.1')}\n  @E5.1-1 @R5.1-1\n  Scenario: first\n    Given x\n'});
      expect(_writeOnce(), 1);
      expect(_read('design/T05-x.md'), _t05.replaceFirst('  (12.1; 12.2)\n', '  (12.1; 12.2)\n  [E2E: E5.1-1]\n'));
    });

    test('never writes on a pointer rule, even one a tag names', () {
      final v = _vault();
      _feats({'T05-x/T5.1-alpha.feature': '${_header(v, 'T5.1')}\n  @E5.1-1 @R5.1-2\n  Scenario: first\n    Given x\n'});
      expect(_writeOnce(), 0);
      expect(_read('design/T05-x.md'), _t05);
    });

    test('a written line trips no check of the vault', () {
      _base();
      _vault(extra: {'stories/worker.md': '# Stories\n\n### W2 — Begin the shift\n\nCount.\n'});
      _writeOnce();
      final v = Vault.dir(_docs);
      expect(_read('design/T05-x.md'), contains('[E2E: E5.1-1'));
      expect(_kinds(checkVault(v)), isEmpty);
      expect(_kinds(checkRuleRefs(v)), isEmpty);
    });
  });

  group('checkE2e', () {
    test('before the writer: stale-e2e on every rule a tag names; untested-rule only in a derived subtheme', () {
      _base();
      expect(_kinds(_check(_vault())), [
        'stale-e2e docs/design/T05-x.md:5',
        'untested-rule docs/design/T05-x.md:9',
        'stale-e2e docs/design/T05-x.md:17',
        'stale-e2e docs/design/T08-y.md:5',
        'orphan-tag test/e2e/features/T05-x/T5.1-alpha.feature:9', // @R5.1-2 names a pointer rule
      ]);
    });

    test('after the writer: only the untested rule of a derived subtheme and the tag of a pointer', () {
      _base();
      _vault();
      _writeOnce();
      final ps = _check(Vault.dir(_docs));
      expect(_kinds(ps), [
        'untested-rule docs/design/T05-x.md:10', // R5.1-1's line is above it now
        'orphan-tag test/e2e/features/T05-x/T5.1-alpha.feature:9',
      ]);
      expect(ps.first.detail, contains('R5.1-3'));
    });

    test('a tag naming a pointer rule is orphan-tag, naming the rule it points to', () {
      final t = _t05.replaceFirst('- [R5.1-2] See R5.1-1: a pointer.\n',
          '- [R5.1-2] See R5.1-1: a pointer.\n- [R5.1-5] See T10.4: a pointer to a subtheme.\n');
      final v = _vault(t05: t);
      _feats({
        'T08-y/T8.1-beta.feature': '${_header(v, 'T8.1')}\n  @E8.1-1 @R8.1-1 @R8.1-2 @R5.1-2 @R5.1-5\n  Scenario: a\n    Given x\n',
      });
      _writeOnce();
      final ps = _check(Vault.dir(_docs));
      expect(_kinds(ps), [
        'orphan-tag test/e2e/features/T08-y/T8.1-beta.feature:5',
        'orphan-tag test/e2e/features/T08-y/T8.1-beta.feature:5',
      ]);
      expect([for (final p in ps) p.detail], unorderedEquals([ // same file, line and kind: the sort leaves their order
        '@R5.1-2 names a pointer rule; tag R5.1-1 it points to',
        '@R5.1-5 names a pointer rule; tag the rule it points to',
      ]));
    });

    test('an [E2E: …] line on a pointer rule is stale-e2e, and the writer removes it', () {
      final t = _t05.replaceFirst('- [R5.1-2] See R5.1-1: a pointer.\n', '- [R5.1-2] See R5.1-1: a pointer.\n  [E2E: E5.1-1]\n');
      final ps = _check(_vault(t05: t));
      expect(_kinds(ps), ['stale-e2e docs/design/T05-x.md:9']);
      expect(ps.single.detail, contains('pointer'));
      expect(ps.single.detail, contains('just e2e-links'));
      expect(_writeOnce(), 1);
      expect(_read('design/T05-x.md'), _t05);
      expect(_kinds(_check(Vault.dir(_docs))), isEmpty);
    });

    test('a subtheme without a feature file adds no problem', () {
      _feats({'T05-x/.gitkeep': ''});
      expect(_kinds(_check(_vault())), isEmpty);
    });

    test('a theme with a derived and an underived subtheme: only the derived one\'s rules are checked', () {
      _feats({'T05-x/T5.1-alpha.feature': _alpha(_vault())}); // T5.1 derived, T5.x not
      _writeOnce();
      expect(_kinds(_check(Vault.dir(_docs))), [
        'untested-rule docs/design/T05-x.md:10', // R5.1-3 (the Examples tag does not count); R5.x-1 is not checked
        'orphan-tag test/e2e/features/T05-x/T5.1-alpha.feature:9',
      ]);
    });

    test('a stale line and a line no tag names are stale-e2e on the line', () {
      final t = _t05
          .replaceFirst('  (12.1; 12.2)\n', '  (12.1; 12.2)\n  [E2E: E5.1-7]\n')
          .replaceFirst('  (12.3)\n', '  (12.3)\n  [E2E: E5.1-8]\n');
      final v = _vault(t05: t);
      _feats({'T05-x/T5.1-alpha.feature': '${_header(v, 'T5.1')}\n  @E5.1-1 @R5.1-1\n  Scenario: first\n    Given x\n'});
      final ps = _check(v);
      expect(_kinds(ps), [
        'stale-e2e docs/design/T05-x.md:8',
        'stale-e2e docs/design/T05-x.md:12',
      ]);
      expect(ps.first.detail, contains('[E2E: E5.1-1]'));
      expect(ps.first.detail, contains('just e2e-links'));
    });

    test('uncovered-but-tested', () {
      final v = _vault();
      _feats({'T05-x/T5.1-alpha.feature': '${_header(v, 'T5.1')}\n  @E5.1-1 @R5.1-4\n  Scenario: first\n    Given x\n'});
      expect(_kinds(_check(v)), [
        'untested-rule docs/design/T05-x.md:5',
        'untested-rule docs/design/T05-x.md:9',
        'uncovered-but-tested docs/design/T05-x.md:13',
      ]);
    });

    test('orphan-tag: an @R naming no rule', () {
      final v = _vault();
      _feats({
        'T08-y/T8.1-beta.feature': '${_header(v, 'T8.1')}\n  @E8.1-1 @R8.1-1 @R8.1-2 @R8.9-1\n  Scenario: first\n    Given x\n',
      });
      _writeOnce();
      final ps = _check(Vault.dir(_docs));
      expect(_kinds(ps), ['orphan-tag test/e2e/features/T08-y/T8.1-beta.feature:5']);
      expect(ps.single.detail, contains('R8.9-1'));
    });

    test('duplicate-id: the same @E twice anywhere', () {
      final v = _vault();
      _feats({
        'T08-y/T8.1-beta.feature': '${_header(v, 'T8.1')}\n  @E8.1-1 @R8.1-1\n  Scenario: a\n    Given x\n\n'
            '  @E8.1-2 @R8.1-2\n  Scenario: b\n    Given x\n',
        'T08-y/T8.1-other.feature': '${_header(v, 'T8.1')}\n  @E8.1-1 @R8.1-1\n  Scenario: c\n    Given x\n',
      });
      _writeOnce();
      final ps = _check(Vault.dir(_docs));
      expect(_kinds(ps), ['duplicate-id test/e2e/features/T08-y/T8.1-other.feature:5']);
      expect(ps.single.detail, '@E8.1-1 (also test/e2e/features/T08-y/T8.1-beta.feature:5)');
    });

    test('the header: orphan-rule, stale-rule, form, as the stories\' references', () {
      _write(_docs, {'design/T05-x.md': '## T5 X\n', 'design/T08-y.md': '### T8.1 Beta\n'});
      final v = Vault.dir(_docs);
      _feats({
        'T08-y/a.feature': '# Rules: T8.9 Gone@abcd\nFeature: T8.9 Gone\n',
        'T08-y/b.feature': '# Rules: T8.1 Old name@${ruleHash('T8.1 Old name')}\nFeature: T8.1 Old name\n',
        'T08-y/c.feature': '# Rules: T8.1 Beta\nFeature: T8.1 Beta\n',
        'T08-y/d.feature': '${featureHeader(v, 'T8.1')}\nFeature: T8.1 Something else\n',
        'T08-y/e.feature': _header(v, 'T8.1'),
        'T08-y/f.feature': '# Rules: Beta@${ruleHash('Beta')}\nFeature: Beta\n',
      });
      final ps = _check(v);
      expect(_kinds(ps), [
        'orphan-rule test/e2e/features/T08-y/a.feature:1',
        'stale-rule test/e2e/features/T08-y/b.feature:1',
        'form test/e2e/features/T08-y/c.feature:1',
        'form test/e2e/features/T08-y/d.feature:2',
        'form test/e2e/features/T08-y/f.feature:1',
      ]);
      expect(ps[1].detail, contains('T8.1 Beta@${ruleHash('T8.1 Beta')}'));
      expect(ps.last.detail, '"Beta" names no subtheme; write "# Rules: T<n>.<m> <title>@<4 hex>"');
    });
  });

  group('the feature hash covers the rows', () {
    /// One feature file of T5.1 written over the default vault, then the vault with T05 replaced by [t05]: the
    /// header's stale-rule problems.
    List<Problem> staleAfter(String t05) {
      _feats({'T05-x/T5.1-alpha.feature': _header(_vault(), 'T5.1')});
      return _stale(_vault(t05: t05));
    }

    test('a row edit makes the header stale-rule; the detail names the new hash', () {
      final ps = staleAfter(_t05.replaceFirst('A rule that wraps', 'A rule that now wraps'));
      expect([for (final p in ps) p.file], ['test/e2e/features/T05-x/T5.1-alpha.feature']);
      expect(ps.single.detail, contains(_ref(Vault.dir(_docs), 'T5.1')));
      expect(_ref(Vault.dir(_docs), 'T5.1'), isNot(_ref(_vault(), 'T5.1')));
      expect(ps.single.detail, contains('its rule rows changed'));
      expect(ps.single.detail, contains('follow with /derive-scenarios --follow T5.1'));
      expect(ps.single.detail, isNot(contains('write # Rules')));
    });

    test('a heading edit is stale-rule too; the detail says the heading alone changed', () {
      final ps = staleAfter(_t05.replaceFirst('### T5.1 Alpha\n', '### T5.1 Alpha one\n'));
      expect([for (final p in ps) p.file], ['test/e2e/features/T05-x/T5.1-alpha.feature']);
      expect(ps.single.detail, contains('T5.1 Alpha one@'));
      expect(ps.single.detail, contains('only its heading changed: write # Rules: ${_ref(Vault.dir(_docs), 'T5.1')}'));
      expect(ps.single.detail, isNot(contains('derive-scenarios')));
    });

    test('a heading edit with a row edit is the rows\' detail', () {
      final ps = staleAfter(_t05
          .replaceFirst('### T5.1 Alpha\n', '### T5.1 Alpha one\n')
          .replaceFirst('A rule that wraps', 'A rule that now wraps'));
      expect(ps.single.detail, contains('follow with /derive-scenarios --follow T5.1'));
    });

    test('an added and a removed row are stale-rule', () {
      final added = _t05.replaceFirst('- [R5.1-4]', '- [R5.1-5] A new rule.\n  (12.6)\n- [R5.1-4]');
      final removed = _t05.replaceFirst('- [R5.1-3] A rule no scenario tags.\n  (12.3)\n', '');
      for (final t in [added, removed]) {
        expect([for (final p in staleAfter(t)) p.file], ['test/e2e/features/T05-x/T5.1-alpha.feature']);
      }
    });

    test('an [E2E: …] line written or rewritten is not stale-rule', () {
      final v = _base();
      expect(_writeOnce(), 2);
      expect(_stale(Vault.dir(_docs)), isEmpty);
      _feats({'T05-x/T5.x-loose.feature': '${_header(v, 'T5.x')}\n  @E5.x-1 @R5.x-1\n  Scenario: loose\n    Given x\n'});
      expect(_writeOnce(), 1);
      expect(_read('design/T05-x.md'), contains('  [E2E: E5.1-1, E5.1-3, E5.1-2]\n'));
      expect(_stale(Vault.dir(_docs)), isEmpty);
    });

    test('a link-only change in a row is not stale-rule', () {
      expect(staleAfter(_t05.replaceFirst('(12.1; 12.2)', '([12.1](../reviews/old.md#12.1%20A); 12.2)')), isEmpty);
    });

    test('a subtheme without rows hashes as its heading alone', () {
      final v = _vault(extra: {'design/T09-z.md': '## T9 Z\n\n### T9.1 Empty\n\nText.\n'});
      expect(featureHeader(v, 'T9.1'), '# Rules: T9.1 Empty@${ruleHash('T9.1 Empty')}');
      expect(featureHeader(v, 'T9.9'), isNull);
      expect(featureHeaders(v)['T9.1'], featureHeader(v, 'T9.1'));
      expect(featureHeaders(v).containsKey('T9.9'), isFalse);
    });

    test('the rows: each rule up to its [E2E: …] line, links read as their text, in file order', () {
      final v = _vault(t05: _t05.replaceFirst('(12.1; 12.2)', '([12.1](../reviews/old.md); 12.2)'));
      expect(subthemeRows(v)['T5.1'], [
        '- [R5.1-1] A rule that wraps',
        '  across a line.',
        '  (12.1; 12.2)',
        '- [R5.1-2] See R5.1-1: a pointer.',
        '- [R5.1-3] A rule no scenario tags.',
        '  (12.3)',
        '- [R5.1-4] A rule no view can show.',
        '  (12.4)',
      ]);
      expect(featureHeader(v, 'T5.1'), '# Rules: T5.1 Alpha@${featureHash('T5.1 Alpha', subthemeRows(v)['T5.1']!)}');
    });
  });

  test('subthemesNotDerived: the subtheme headings no feature header names', () {
    _feats({'T05-x/T5.1-alpha.feature': _alpha(_vault())});
    expect(subthemesNotDerived(_vault(), readFeatures(_features).derivedSubthemes), ['T5.x', 'T8.1']);
  });
}
