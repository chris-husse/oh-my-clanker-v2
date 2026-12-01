# Spike: Claude runs in the e2e container without the refresh token

Date: 2026-11-25. Host Claude Code 2.1.325; image `omc2-e2e:0912439fdec0`.

## What was run

1. `auth.prepare()` against the real host login. The host access token had 294 minutes left, so no refresh run was
   needed. The folder held `claude.credentials.json` (only `claudeAiOauth`, with the keys `accessToken`, `expiresAt`,
   `refreshTokenExpiresAt`, `scopes`, `subscriptionType`, `subscriptionTypeSource`, `rateLimitTier`; no
   `refreshToken`) and `claude.json`.
2. `docker run --rm -v <creds>:/creds:ro <tag> python3 …`: inside the container, `~/.claude/.credentials.json` holds
   only `claudeAiOauth` with the same keys (no `refreshToken`) and `~/.claude.json` holds only
   `hasCompletedOnboarding` and `oauthAccount`.
3. `docker run --rm -v <creds>:/creds:ro <tag> claude -p "reply with exactly: pong" --model sonnet` (the image's
   ENTRYPOINT `entrypoint.sh` installs the login, then execs the command).

## Result

- Exit code 0 after 4 s; stdout `pong`; stderr empty.
- Afterwards the host's access and refresh tokens were unchanged.

## Decision

Claude runs on the access token alone. `prepare()` and `entrypoint.sh` both drop `refreshToken`, so no container can
rotate the host's refresh token, and containers run in parallel with no host lock. The `flock` fallback is not
built. A container needs the access token to outlive its scenario's wall-clock limit: `prepare()` requires that limit plus
10 minutes (25 for a scenario, 50 for a slow one), checked when each container starts, and refreshes the host session
once (`claude -p ok --model sonnet`) when it has less; the CLI renews a token only near expiry, so a token that is
still too short is refused with the minutes until the CLI renews it.
