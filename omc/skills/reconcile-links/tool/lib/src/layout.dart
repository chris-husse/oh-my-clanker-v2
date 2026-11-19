import 'dart:io';

import 'package:path/path.dart' as p;
import 'package:yaml/yaml.dart';

/// Where the vault and its decision log are, from `paths.decision_log` of the repository's `omc/config.yaml`
/// (`docs/decision-log.md` when the file or the key is missing): the vault is the log path's top folder (the
/// repository itself for a log at its root), the log a path relative to it.
class Layout {
  Layout(this.vault, this.label, this.log);

  /// The vault's absolute path.
  final String vault;

  /// The vault as the problems name it, relative to the repository (`docs`, or `.` for the repository itself).
  final String label;

  /// The decision log, a posix path relative to the vault.
  final String log;
}

const defaultLog = 'docs/decision-log.md';

/// The [Layout] of the repository at [repo]; StateError on a config that is no YAML mapping, a `paths` or
/// `decision_log` of the wrong type, or a log path that leaves the repository.
Layout layoutOf(String repo) {
  final config = File(p.join(repo, 'omc', 'config.yaml'));
  var logPath = defaultLog;
  if (config.existsSync()) {
    final Object? doc;
    try {
      doc = loadYaml(config.readAsStringSync());
    } on YamlException catch (e) {
      throw StateError('${config.path}: ${e.message}');
    }
    if (doc != null && doc is! Map) throw StateError('${config.path}: not a mapping');
    final paths = doc is Map ? doc['paths'] : null;
    if (paths != null && paths is! Map) throw StateError('${config.path}: paths is not a mapping');
    final log = paths is Map ? paths['decision_log'] : null;
    if (log != null && (log is! String || log.isEmpty)) {
      throw StateError('${config.path}: paths.decision_log is not a path');
    }
    if (log is String) logPath = log;
  }
  final norm = p.posix.normalize(logPath);
  if (p.posix.isAbsolute(norm) || norm == '..' || norm.startsWith('../')) {
    throw StateError('paths.decision_log $logPath leaves the repository');
  }
  final slash = norm.indexOf('/');
  final label = slash < 0 ? '.' : norm.substring(0, slash);
  return Layout(slash < 0 ? p.normalize(repo) : p.join(p.normalize(repo), label), label,
      slash < 0 ? norm : norm.substring(slash + 1));
}
