// Run from omc/skills/reconcile-links/tool: `dart run bin/links_check.dart` (`just links-check`).
// Prints every link problem of the files it checks in the vault (the top folder of omc/config.yaml's
// paths.decision_log): design/, stories/, reviews/ and the log, and every problem of the stories' Rules references, as
// PROBLEM: lines, then OK, or exits 1; a repository without the vault's folder is OK.
import 'dart:io';

import 'package:docs_links/docs_links.dart';

void main() {
  exitCode = linksCheck(repoRoot(), stdout);
}
