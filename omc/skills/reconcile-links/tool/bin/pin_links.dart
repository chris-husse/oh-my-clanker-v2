// Run from omc/skills/reconcile-links/tool: `dart run bin/pin_links.dart` (`just pin-links`).
// Pins every link of the log and the reviews whose target is gone to the newest commit on main where it existed,
// prints how many it pinned and every link it could not pin; exits 1 when one is left, 2 without a main branch.
import 'dart:io';

import 'package:docs_links/docs_links.dart';

void main() {
  exitCode = pinLinksIn(repoRoot(), stdout, stderr);
}
