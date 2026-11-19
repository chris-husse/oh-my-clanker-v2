# oh-my-clanker v2's own recipes; omc/ is what projects receive.
py := "UV_PROJECT_ENVIRONMENT=" + justfile_directory() + "/.cache/venv uv run --project omc --frozen python -I -X pycache_prefix=.cache/pycache"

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
