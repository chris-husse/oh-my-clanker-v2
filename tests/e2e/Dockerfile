# The omc2 e2e image: a vanilla system (git, python3, ps/pgrep, ss, uv, just, worktrunk's wt, Node, the claude CLI and
# its superpowers plugin)
# with the testbed and oh-my-clanker v1 baked in as bare mirrors, and omc's own Python pre-warmed so `just install`
# runs offline. procps and iproute2 give `pgrep`/`ps` and `ss`, which the gate terminals and the hold note run.
# Built by tests/e2e/harness/image.py, which passes versions.env as build args and fills the context.
# Dart (the SDK of `just links-check` and `just design-integrity-check`, which a project with a decision log runs) and the
# links tool's packages, pre-fetched into /opt/pub-cache, so that the tool runs offline.
ARG NODE_VERSION
FROM node:${NODE_VERSION}-trixie-slim

ARG CLAUDE_VERSION
ARG UV_VERSION
ARG JUST_VERSION
ARG WT_VERSION
ARG DART_VERSION

RUN apt-get update \
 && apt-get install -y --no-install-recommends git python3 curl ca-certificates xz-utils procps iproute2 unzip \
 && rm -rf /var/lib/apt/lists/*

# uv, just and worktrunk (`wt`, which `just design` cuts its worktrees with): pinned release binaries for this
# architecture, checked against the release's published sha256
RUN set -eu; \
    case "$(dpkg --print-architecture)" in \
      amd64) triple=x86_64-unknown-linux-musl ;; \
      arm64) triple=aarch64-unknown-linux-musl ;; \
      *) echo "unsupported architecture: $(dpkg --print-architecture)" >&2; exit 1 ;; \
    esac; \
    tmp=$(mktemp -d); cd "$tmp"; \
    uv=uv-$triple.tar.gz; \
    curl -fsSLO "https://github.com/astral-sh/uv/releases/download/${UV_VERSION}/$uv"; \
    curl -fsSLO "https://github.com/astral-sh/uv/releases/download/${UV_VERSION}/$uv.sha256"; \
    sha256sum -c "$uv.sha256"; \
    tar xzf "$uv"; install -m 0755 "uv-$triple/uv" "uv-$triple/uvx" /usr/local/bin/; \
    just=just-${JUST_VERSION}-$triple.tar.gz; \
    curl -fsSLO "https://github.com/casey/just/releases/download/${JUST_VERSION}/$just"; \
    curl -fsSL "https://github.com/casey/just/releases/download/${JUST_VERSION}/SHA256SUMS" | grep "  $just\$" > just.sha256; \
    test -s just.sha256; sha256sum -c just.sha256; \
    tar xzf "$just" just; install -m 0755 just /usr/local/bin/; \
    wt=worktrunk-$triple.tar.xz; \
    curl -fsSLO "https://github.com/max-sixty/worktrunk/releases/download/${WT_VERSION}/$wt"; \
    curl -fsSLO "https://github.com/max-sixty/worktrunk/releases/download/${WT_VERSION}/$wt.sha256"; \
    sha256sum -c "$wt.sha256"; \
    tar xJf "$wt"; install -m 0755 "worktrunk-$triple/wt" /usr/local/bin/; \
    cd /; rm -rf "$tmp"

# Dart: the pinned SDK for this architecture, checked against the release's published sha256
RUN set -eu; \
    case "$(dpkg --print-architecture)" in amd64) arch=x64 ;; arm64) arch=arm64 ;; \
      *) echo "unsupported architecture: $(dpkg --print-architecture)" >&2; exit 1 ;; esac; \
    tmp=$(mktemp -d); cd "$tmp"; \
    zip=dartsdk-linux-$arch-release.zip; \
    base=https://storage.googleapis.com/dart-archive/channels/stable/release/${DART_VERSION}/sdk; \
    curl -fsSLO "$base/$zip"; curl -fsSLO "$base/$zip.sha256sum"; \
    sha256sum -c "$zip.sha256sum"; \
    unzip -q "$zip"; mv dart-sdk /opt/dart-sdk; ln -s /opt/dart-sdk/bin/dart /usr/local/bin/dart; \
    cd /; rm -rf "$tmp"
ENV DART_SUPPRESS_ANALYTICS=true PUB_CACHE=/opt/pub-cache

ENV DISABLE_AUTOUPDATER=1
RUN npm install -g "@anthropic-ai/claude-code@${CLAUDE_VERSION}" && npm cache clean --force

# The base image's user `node` holds uid 1000; tester takes it
RUN userdel -r node \
 && useradd -m -u 1000 -U -d /home/tester -s /bin/bash tester \
 && git config --system safe.directory '*' \
 && install -d -o tester -g tester /work /v2 /srv /opt/shims /opt/uv-python /opt/uv-cache /opt/omc-py /opt/omc-links /opt/pub-cache

# omc's own Python (requires-python, pillow, pyyaml), resolved once so later installs run offline from the cache
ENV UV_PYTHON_INSTALL_DIR=/opt/uv-python UV_CACHE_DIR=/opt/uv-cache
COPY --chown=tester:tester omc-py/pyproject.toml omc-py/uv.lock /opt/omc-py/
COPY --chown=tester:tester omc-links/pubspec.yaml omc-links/pubspec.lock /opt/omc-links/
USER tester
RUN dart --disable-analytics >/dev/null && cd /opt/omc-links && dart pub get --enforce-lockfile && rm -rf .dart_tool
RUN uv python install 3.14 && uv sync --frozen --project /opt/omc-py && rm -rf /opt/omc-py/.venv

# The superpowers plugin, which omc2's /brainstorm and /design hand off to (superpowers:brainstorming,
# superpowers:writing-plans), installed for tester from the official marketplace as the omc installer's guidance says.
# The official marketplace follows its branch and refuses a pinned ref, so the build checks what it got: the version and
# the plugin's commit of versions.env, else it fails. The CLI's first-run files (~/.claude.json, backups) go: the image
# holds no account state, which the entrypoint writes for a live container.
ARG SUPERPOWERS_VERSION
ARG SUPERPOWERS_SHA
RUN set -eu; \
    claude plugin marketplace add anthropics/claude-plugins-official; \
    claude plugin install superpowers@claude-plugins-official --scope user; \
    python3 -I -c 'import json, sys; \
e = json.load(open("/home/tester/.claude/plugins/installed_plugins.json"))["plugins"]["superpowers@claude-plugins-official"][0]; \
got = (e["version"], e["gitCommitSha"]); \
sys.exit(0 if got == tuple(sys.argv[1:]) else f"superpowers installed as {got}, expected {tuple(sys.argv[1:])}")' \
      "$SUPERPOWERS_VERSION" "$SUPERPOWERS_SHA"; \
    rm -rf /home/tester/.claude.json /home/tester/.claude/backups
USER root

# The mirrors. TESTBED_SHA (the testbed's main) and REFRESH (changed by --refresh-testbed) re-run these steps.
ARG TESTBED_URL=https://github.com/chris-husse/oh-my-clanker-v2-testbed.git
ARG OMC_V1_URL=https://github.com/chris-husse/oh-my-clanker.git
ARG TESTBED_SHA
ARG REFRESH=0
COPY testbed/ /tmp/testbed/
RUN set -eu; \
    if [ -d /tmp/testbed/testbed.git ]; then src=/tmp/testbed/testbed.git; else src="$TESTBED_URL"; fi; \
    git clone -q --mirror "$src" /opt/testbed.git; \
    git -C /opt/testbed.git remote set-url origin "$TESTBED_URL"; \
    got=$(git -C /opt/testbed.git rev-parse refs/heads/main); \
    if [ "$got" != "$TESTBED_SHA" ]; then echo "testbed main is $got, expected $TESTBED_SHA" >&2; exit 1; fi; \
    rm -rf /tmp/testbed; \
    git clone -q --mirror "$OMC_V1_URL" /opt/omc-v1.git

ENV UV_OFFLINE=1
COPY entrypoint.sh /usr/local/bin/entrypoint.sh
RUN chmod 0755 /usr/local/bin/entrypoint.sh
USER tester
WORKDIR /work
ENTRYPOINT ["/usr/local/bin/entrypoint.sh"]
CMD ["bash"]
