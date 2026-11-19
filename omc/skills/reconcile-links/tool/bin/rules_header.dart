// Run from .claude/skills/reconcile-links/tool: `dart run bin/rules_header.dart <subtheme id>…` (`just rules-header`).
// Prints, per id, the line 1 its feature file carries (docs/LINKS.md › E2E back-links): `# Rules: <heading>@<hash>`,
// the hash covering the heading and its rule rows; exits 1 on an id no theme file has.
import 'dart:io';

import 'package:docs_links/docs_links.dart';

void main(List<String> args) {
  final headers = featureHeaders(Vault.git('${repoRoot()}/docs'));
  for (final id in args) {
    final h = headers[id];
    if (h == null) {
      stderr.writeln('rules-header: no subtheme $id');
      exitCode = 1;
    } else {
      stdout.writeln(h);
    }
  }
}
