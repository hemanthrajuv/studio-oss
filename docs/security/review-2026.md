<!-- SPDX-License-Identifier: AGPL-3.0-or-later -->
# Security review, December 2026

The checklist for the open-source release (open-source-release 4.3). Each line says what the rule is, where it
is enforced, and the test that fails if it breaks. Tests live in `apps/api/tests/`; run one with
`uv run pytest tests/<file>::<test>` from `apps/api`. The agent-specific threats (prompt injection, tool
abuse, exfiltration) have their own model in [agent-threat-model.md](agent-threat-model.md).

How to report a vulnerability: see [SECURITY.md](../../SECURITY.md).

## Authorisation

| Rule | Enforced in | Test |
| --- | --- | --- |
| Every API route has an entry in `PERMISSION_MAP`; a new route without one fails CI and the failure names it | `studio/security/permission_map.py` | `test_permission_matrix.py::test_every_route_is_in_the_permission_map_and_agrees_with_its_require`, `::test_an_unmapped_route_fails_naming_it` |
| A map entry agrees with the route's `require()` dependency | `studio/deps.py` `require()` | same test |
| Each of the seven roles, and the owner of another workspace, gets 401/403/404 where its entry denies it and not 403 where it allows it, on every route ; giving every role one extra permission (`content.edit`) makes it fail on 71 calls | `require()`, `load_project()` | `test_permission_matrix.py::test_every_route_as_every_role_and_an_outsider` |
| API tokens reach only their scopes and their project | `studio/tokens/bearer.py` | `test_token_scope_gaps.py`, `test_tokens.py` |

## Secrets at rest and in logs

| Rule | Enforced in | Test |
| --- | --- | --- |
| Passwords are stored as argon2id hashes | `studio/auth/passwords.py` | `test_auth.py::test_password_is_hashed_with_argon2id` |
| Provider keys are encrypted at rest, masked in answers and never logged; rotating the encryption key keeps them readable | `studio/generation/providers/credentials.py` | `test_gen_credentials.py::test_key_is_masked_encrypted_and_never_logged`, `::test_rotate_key_keeps_secrets_decryptable` |
| A copied credential row cannot be opened by another workspace | row-level security | `test_gen_credentials.py::test_other_company_cannot_open_a_copied_row` |
| Session, review-link and API tokens are stored only as hashes | `studio/auth/sessions.py`, `studio/review/clients.py` | `test_review_clients.py::test_link_token_is_hashed_and_expires_in_14_days` |
| No stored record or log line holds a secret-shaped value | `studio/secrets/registry.py`, `studio/telemetry/scrub.py` | `test_secret_scan.py::test_no_record_or_log_line_holds_a_secret`, `test_learning_tracer.py::test_secret_like_keys_and_values_are_redacted` |
| No secret is committed | gitleaks in CI (`repo-hygiene.yml`, `.gitleaks.toml`) | the `secrets` job |

## Rate limits

| Limit | Enforced in | Test |
| --- | --- | --- |
| Sign-in: 10 failures per email in 15 minutes | `studio/auth/routes.py` | `test_auth.py::test_rate_limit_after_ten_failures` |
| API and MCP tokens: per token per minute (agent guard), 429 with `Retry-After` | `studio/agent/guard.py` | `test_agent_guard.py::test_61st_token_call_in_a_minute_is_rate_limited` |
| Uploads: 200 files and 20 GB per person per hour | `studio/security/ratelimit.py`, `studio/media/routes.py` | `test_security_limits.py::test_uploads_per_person_are_limited_by_count_and_bytes` |
| Review links: 30 guest sessions per link per 10 minutes; 30 comments per guest per minute | `studio/security/ratelimit.py`, `studio/review/clients.py` | `test_security_limits.py::test_guest_sessions_per_link_and_comments_per_guest_are_limited` |
| Unknown review-link tokens: 20 misses per client (an exact IPv4 address, an IPv6 /64) per 10 minutes, checked before the lookup, after which even a good token from that client waits; a neighbour behind the same IPv4 NAT is not refused, and an IPv4-mapped IPv6 address counts as its IPv4 address | same | `test_security_limits.py::test_unknown_link_tokens_are_limited_per_address_then_even_a_good_one_waits`, `::test_an_ipv6_client_cannot_rotate_within_its_64` |
| After a miss: past 100 misses from its network (IPv4 /24, IPv6 /48) or 1,000 from all networks per 10 minutes, the miss is 429. These ceilings never refuse a valid token, so neither a guessing neighbour nor a rotated spoofed address locks out a real link; the tables are bounded | same | `test_security_limits.py::test_unknown_tokens_past_the_overall_ceiling_get_429_but_a_valid_token_still_opens`, `::test_misses_are_counted_per_address_and_network_and_a_neighbour_is_not_locked_out`, `::test_the_miss_table_stays_bounded` |

The unknown-token limits are counted in each API process's memory (a miss leaves no row to count), so with N
API processes a client gets up to N × 20 guesses per window. Tokens are 256-bit random values, so this limits
noise, not guessing odds. The other limits count database rows and hold across processes. They are checked
before the row is written, so a person's concurrent requests can each pass the same count: the overshoot is at
most the number running at once. These are abuse ceilings, not billing quotas, and a per-person lock would
serialise every multi-file upload.

## Uploads

| Rule | Enforced in | Test |
| --- | --- | --- |
| The type is decided from the bytes, and the name must agree; anything else is refused and not stored | `studio/media/sniff.py` | `test_media.py::test_disallowed_files_are_refused_and_not_stored`, `::test_sniff` |
| Size limit, including a declared oversize body refused before reading | `studio/media/routes.py` | `test_media.py::test_oversize_is_refused`, `::test_declared_oversize_body_is_refused_before_reading` |
| Video probed by ffmpeg uses a forced demuxer and file-only protocols | `studio/arena/blind.py` | `test_arena.py::test_a_playlist_posing_as_an_mp4_is_not_followed` |

## CSRF and Origin

| Rule | Enforced in | Test |
| --- | --- | --- |
| Unsafe methods need the session's CSRF token; a missing or wrong one is 403 and changes nothing | `studio/auth/csrf.py`, `studio/deps.py` | `test_csrf.py::test_missing_token_is_403_and_changes_nothing`, `::test_wrong_token_is_403` |
| A foreign `Origin` is 403, sign-in included | `studio/auth/csrf.py` | `test_csrf.py::test_foreign_origin_is_403`, `::test_foreign_origin_signin_is_403` |
| Guest review sessions need their own CSRF token | `studio/review/clients.py` | `test_review_clients.py::test_unsafe_link_requests_need_the_csrf_token` |

## Signed URLs

| Rule | Enforced in | Test |
| --- | --- | --- |
| Media URLs are signed, live at most an hour, and an expired or altered one is 403 | `studio/media/signing.py` | `test_media.py::test_expired_link_is_403`, `::test_altered_link_is_403`, `::test_link_lifetime_is_at_most_an_hour` |
| A person outside the project gets 404 for its assets | `studio/media/routes.py` | `test_media.py::test_non_member_gets_404` |

## SSRF

| Rule | Enforced in | Test |
| --- | --- | --- |
| URL fetches refuse loopback, private, link-local (cloud metadata), shared and reserved addresses, on every redirect, connecting to the checked address | `studio/net/safe_fetch.py` | `test_safe_fetch.py::test_private_and_local_addresses_are_refused`, `::test_redirect_to_private_is_refused`, `::test_host_resolving_to_private_address_is_refused` |
| "Add reference by link" to 10.0.0.1 or 169.254.169.254 is refused, names no address and stores nothing | `studio/references/service.py` `fetch_link` | `test_security_limits.py::test_reference_links_to_private_and_metadata_addresses_are_refused` |
| Generation workers reach only their providers | `studio/generation/providers/netguard.py` | `test_gen_netguard.py::test_refusals`, `::test_host_resolving_to_any_private_address_is_refused` |

## Dependencies and images

| Check | Where | Fails on |
| --- | --- | --- |
| pip-audit on the API's locked packages | `scripts/audit_deps.sh`, `security.yml` | any known vulnerability |
| pnpm audit on the web app | same | high or critical |
| Trivy on the api and web images | `security.yml` | a fixable high or critical vulnerability |
| The audit itself fails on a vulnerable pin (`jinja2==2.10`) | `security.yml` self-test step | the audit passing it |

`security.yml` also runs weekly, so a newly published advisory turns it red without a commit.

## Known gaps

- The permission matrix calls each route with minimal input: path ids from the seeded workspace (a random id
  where nothing was seeded) and the smallest body its schema accepts. A route whose check runs only after its body validates is
  covered by `require()` agreement, not by the role calls. Event streams are opened and closed after
  the status, so every role is checked on them too.
- The unknown-token limit is per process (above). Behind a proxy, set uvicorn's `FORWARDED_ALLOW_IPS` to the
  proxy's address only, or every client shares the proxy's address.
- Trivy (2026-12-11, dev box): the first scan found fixable HIGH vulnerabilities in both images' Debian
  packages and in npm's bundled node-tar. Since 74dc926 (apt-get upgrade in both runtime stages, no npm,
  corepack or yarn in the web runtime, no uv cache in the API image) both images built from the tree scan
  clean. `security.yml` is green on GitHub (Actions run 48791934331 on the private repository, commit a206736), with
  every action pinned by commit and Trivy v0.70.0.
