# oh-my-clanker v2's own recipes; omc/ is what projects receive.
# v2 runs its own pipeline too (`just design`, `just omc`, …): installed into itself by `just install . --no-launch`;
# the omc2 plugin that install registers serves the working tree's omc/ skills.
import 'omc/omc.just'

py := "UV_PROJECT_ENVIRONMENT=" + quote(justfile_directory() / ".cache/venv") + " uv run --project omc --frozen python -I -X pycache_prefix=.cache/pycache"

# Every Python test script of omc/ and install/, one after the other; all run, and it fails when any is red.
test:
    #!/usr/bin/env bash
    set -uo pipefail
    shopt -s nullglob
    for f in omc/tools/test_omc_*.py omc/tools/decisions/test_*.py install/test_*.py; do
        echo "== $f"
        {{py}} "$f" || rc=1
    done
    exit ${rc:-0}

# Install omc/ into a project (the top of a clean git work tree), or update it there by a three-way merge from the commit in its omc/VERSION; refresh the omc2 plugin and global section on this machine; then start `claude /omc2:oh-my-clanker` in it; [--no-launch]
[positional-arguments]
install PROJECT *ARGS:
    @shift; {{py}} install/install.py {{quote(join(invocation_directory(), PROJECT))}} "$@"

# Regenerate skills/, the omc2 plugin's proxies, from omc/ (then raise the plugin version in the three manifests)
plugin-skills:
    python3 -I install/machinery.py proxies
