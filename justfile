# oh-my-clanker v2's own recipes; omc/ is what projects receive.
# v2 runs its own pipeline too (`just design`, `just omc`, …): installed into itself by `just install . --no-launch`;
# the omc2 plugin that install registers serves the working tree's omc/ skills.
import 'omc/omc.just'

py := "UV_PROJECT_ENVIRONMENT=" + quote(justfile_directory() / ".cache/venv") + " uv run --project omc --frozen python -I -X pycache_prefix=.cache/pycache"

# Every Python test script of omc/ and install/, and the e2e harness's host-side units (no docker), one after the other; all run, and it fails when any is red.
test:
    #!/usr/bin/env bash
    set -uo pipefail
    shopt -s nullglob
    for f in omc/tools/test_omc_*.py omc/tools/decisions/test_*.py install/test_*.py tests/e2e/test_auth.py tests/e2e/test_harness.py tests/e2e/test_transcript.py tests/e2e/test_asserts.py tests/e2e/test_owner.py tests/e2e/test_ship.py; do
        echo "== $f"
        {{py}} "$f" || rc=1
    done
    exit ${rc:-0}

# Install omc/ into a project (the top of a clean git work tree), or update it there by a three-way merge from the commit in its omc/VERSION; refresh the omc2 plugin and global section on this machine; then start `claude /omc2:oh-my-clanker` in it; [--no-launch]
[positional-arguments]
install PROJECT *ARGS:
    @shift; {{py}} install/install.py {{quote(join(invocation_directory(), PROJECT))}} "$@"

# Build the e2e image omc2-e2e:<hash> when missing (tests/e2e/harness/image.py); [--refresh-testbed] re-clones the mirrors; TESTBED_SRC=<path> bakes a local testbed checkout
[positional-arguments]
e2e-image *ARGS:
    python3 -I tests/e2e/harness/image.py build "$@"

# Every t0 e2e scenario (no model calls), each in its own container (tests/e2e/run.py)
e2e-fast:
    python3 -I tests/e2e/run.py --tag t0

# The e2e scenarios named by id (A1 B4 …, any case); run.py's options pass through (--list, -n N, --tag, --prune, --check-testbed)
[positional-arguments]
e2e *IDS:
    python3 -I tests/e2e/run.py "$@"

# Every e2e scenario, t0 and live
e2e-all:
    python3 -I tests/e2e/run.py

# The host's node, claude, uv, just and wt next to the versions the e2e image pins (tests/e2e/versions.env)
e2e-versions:
    python3 -I tests/e2e/harness/image.py versions

# Regenerate skills/, the omc2 plugin's proxies, from omc/ (then raise the plugin version in the three manifests)
plugin-skills:
    python3 -I install/machinery.py proxies
