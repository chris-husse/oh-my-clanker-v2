// Run from .claude/skills/reconcile-links/tool: `dart run bin/links_check.dart [docs root] [features root]`.
// Prints every link problem of the files it checks, design/, stories/ and reviews/, every problem of the stories'
// Rules references and of the E2E back-links (docs/LINKS.md), as PROBLEM: lines, then how many subthemes no feature
// file names yet, then OK, or exits 1.
import 'dart:io';

import 'package:docs_links/docs_links.dart';

void main(List<String> args) {
  final root = args.isNotEmpty ? args[0] : '${repoRoot()}/docs';
  final features = args.length > 1 ? args[1] : '${repoRoot()}/test/e2e/features';
  final vault = Vault.git(root);
  final problems = [
    ...checkVault(vault, git: GitHistory.of(root)),
    ...checkRuleRefs(vault),
    ...checkE2e(vault, features),
  ]..sort();
  for (final p in problems) {
    stdout.writeln(p);
  }
  stdout.writeln('${subthemesNotDerived(vault, readFeatures(features).derivedSubthemes).length} subthemes not derived yet');
  if (problems.isNotEmpty) {
    stdout.writeln('${problems.length} problems');
    exitCode = 1;
  } else {
    stdout.writeln('OK');
  }
}
