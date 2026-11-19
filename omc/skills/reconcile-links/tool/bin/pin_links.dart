// Run from .claude/skills/reconcile-links/tool: `dart run bin/pin_links.dart [docs root]` (`just pin-links`).
// Pins every link of the reviews whose target is gone to the newest commit on main where it existed (docs/LINKS.md), prints how many it pinned and every link it could not pin; exits 1 when one is left.
import 'dart:io';

import 'package:docs_links/docs_links.dart';

void main(List<String> args) {
  final root = args.isNotEmpty ? args.first : '${repoRoot()}/docs';
  final git = GitHistory.of(root);
  if (git == null || git.main == null) {
    stderr.writeln('pin-links: $root is not in a git repository with a main branch');
    exitCode = 2;
    return;
  }
  final r = pinLinks(Vault.git(root), git);
  stdout.writeln('pinned ${r.pinned} links');
  for (final u in r.unpinnable) {
    stdout.writeln('NOT PINNED: $u');
  }
  if (r.unpinnable.isNotEmpty) {
    stdout.writeln('${r.unpinnable.length} links not pinned: no commit on main has their target');
    exitCode = 1;
  }
}
