import 'dart:convert';

import 'package:crypto/crypto.dart';

import 'check.dart';
import 'vault.dart';

final _rulesLineRe = RegExp(r'^\*\*Rules\.\*\* (.*)$', multiLine: true);
final _refRe = RegExp(r'^(T\d+(?:\.\d+)*)@([0-9a-f]{4})$');
final _subthemeRe = RegExp(r'^(T\d+(?:\.\d+)*) ');
final _themeFileRe = RegExp(r'^design/T\d+-[^/]+\.md$');

/// The hash a story's rule reference carries: the first 4 hex characters of the SHA-256 of the subtheme heading's
/// text (UTF-8, the text after `### `).
String ruleHash(String headingText) => sha256.convert(utf8.encode(headingText)).toString().substring(0, 4);

/// The hash a feature header carries (docs/LINKS.md › E2E back-links): [ruleHash] of the subtheme heading's text and
/// its rule rows, one line each, joined by a newline; a subtheme without rows hashes as its heading alone, as a
/// story's reference does. A row edit makes the feature stale, never the story (the stories hash the heading alone).
String featureHash(String headingText, List<String> rows) => ruleHash([headingText, ...rows].join('\n'));

/// Every problem of the stories' `**Rules.**` lines (docs/LINKS.md): each reference names a subtheme heading of a
/// theme file (`design/T*.md`) and carries the hash of that heading's text.
List<Problem> checkRuleRefs(Vault v, {String label = 'docs'}) {
  final heads = <String, String>{
    for (final f in v.markdown.where(_themeFileRe.hasMatch))
      for (final h in v.headings(f))
        if (h.level >= 3 && _subthemeRe.hasMatch(h.text)) _subthemeRe.firstMatch(h.text)![1]!: h.text,
  };
  final out = <Problem>[];
  for (final f in v.markdown.where((f) => f.startsWith('stories/'))) {
    final raw = v.text(f);
    for (final m in _rulesLineRe.allMatches(raw)) {
      final line = lineOfIn(raw, m.start);
      for (final tok in m[1]!.split(',').map((t) => t.trim()).where((t) => t.isNotEmpty)) {
        final r = _refRe.firstMatch(tok);
        if (r == null) {
          out.add(Problem('$label/$f', line, 'form', 'rule reference "$tok"; write T<n>.<m>@<4 hex>'));
          continue;
        }
        final heading = heads[r[1]];
        if (heading == null) {
          out.add(Problem('$label/$f', line, 'orphan-rule', '${r[1]}: no such subtheme heading'));
          continue;
        }
        final hash = ruleHash(heading);
        if (hash != r[2]) {
          out.add(Problem('$label/$f', line, 'stale-rule',
              '${r[1]} is now "$heading" ($hash); re-read the story, then write ${r[1]}@$hash'));
        }
      }
    }
  }
  return out..sort();
}
