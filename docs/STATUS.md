# Status, traceability and open inputs

Written 10 November 2026 against handoff report revision 2.0.

**Starting point.** No repository existed for this project (the workspace was empty), so
everything here is new. Nothing from an earlier implementation was discarded or assumed.

**What "tested" means below.** 148 automated tests pass (`pytest`). They run both
backends in-process, joined by the real HTTP contract, with a fake clock and the mock
SMS gateway. In addition the two backends were started once as separate HTTPS processes
on one machine and driven through the dashboard and the TV client in a headless browser.
The system has **not** been run on two physical computers, with a real phone, with a
billboard, or with a real SMS provider. No performance experiment has been run.

## Requirement traceability

| ID | Requirement | State | Evidence |
|----|-------------|-------|----------|
| FR-01 | Login with mandatory second factor | Done | `tests/test_auth.py` (23). Password-only sessions are refused on every protected endpoint, called directly. |
| FR-02 | Server-side operator / administrator permissions | Done | `tests/test_auth.py` authorization cases |
| FR-03 | Manual warning entry and history | Done | `tests/test_workflow.py`; rejected attempts stay in history |
| FR-04 | Generate and validate CAP-inspired XML | Done | `tests/test_xml.py`: 20 valid + 20 invalid cases, all decisions match |
| FR-05 | Geographic target and synthetic cells | Done | `scenarios/campus-grid.json`, `tests/test_geo.py` |
| FR-06 | Intersecting cells and cell outages | Done | Six fixtures GEO-01..06, boundary-touch convention tested |
| FR-07 | Secure Computer 1 -> 2 transfer, AES-256-GCM | Done | `tests/test_crypto.py` (21); live run over TLS on localhost |
| FR-08 | Virtual receivers and phone app over Wi-Fi | Partly | Virtual receivers done. Android app not started; browser page stands in, unchecked on a phone |
| FR-09 | Physical billboard with USB controller | Partly | Adapter + frame protocol tested on a mock transport. No firmware, no hardware |
| FR-10 | TV overlay and radio interruption | Partly | Browser client done; TV overlay and restore checked in a browser. Radio audio not listened to. No packaged media |
| FR-11 | SMS to an eligible test phone during a run | Partly | Durable outbox, mock gateway, limits, allowlist, confirmation: done (`tests/test_sms.py`, 25). **Real provider adapter not written; no real SMS sent** |
| FR-12 | Expiry, delivery logs, metrics, repeatable tests | Partly | Expiry, per-channel logs, geographic metrics, snapshots per run: done. Timing experiments and export: not done |
| FR-13 | Reject tampered messages, avoid duplicate effects | Done | Tamper, replay, stale, conflicting digest, duplicate command, duplicate receipt, unique SMS job |

## Gates

| Gate | State |
|------|-------|
| G0 Inventory and decisions | Inventory done (nothing existed). SMS provider spike and Android connectivity spike **not done**: they need your inputs |
| G1 Operator shell with mandatory MFA and roles | Done |
| G2 Alert form, XML, topology fixtures, selection | Done. Expected values in `scenarios/fixtures/geo-fixtures.json` were worked out by hand from the grid; **please review and sign them off** |
| G3 Two-computer encrypted slice with virtual receiver | Done in tests and on one machine. Two physical computers: not yet |
| G4 Phone app, TV/radio, billboard firmware, expiry | TV/radio client and expiry done; app and firmware not started |
| G5 Durable SMS adapter, mock suite, one real receipt | Mock half done. Real receipt blocked on provider |
| G6 Experiments, report, packaging, rehearsal | Not started |

## Planned acceptance targets (section 16) - none are measured results

| Evaluation | State |
|------------|-------|
| Alert validation 20 + 20 | Passing as automated tests |
| Geographic logic, six scenarios | Passing as automated tests |
| Mandatory MFA negative suite | Passing as automated tests |
| SMS correctness (mock) | Passing as automated tests |
| Output correctness, 20 trials | Not run |
| Local response p95 <= 2 s over 100 alerts | Not run. No harness yet. No latency figure is claimed |
| Expiry restoration within 2 s, 10 trials | Not run |
| Real SMS demonstration | Not possible yet |

## Decisions taken as recommended defaults (not professor-approved)

* Second factor: password + TOTP authenticator app, six digits, 30-second step, one step
  of tolerance, each accepted step usable once. Recovery codes: eight, single use.
* Sessions: 5-minute restricted challenge, at most 5 wrong codes; 30-minute idle and
  8-hour absolute limit; HttpOnly, Secure, SameSite=Strict cookies; CSRF token on mutations.
* MFA reset needs another administrator's own current code and a written reason, revokes
  the user's sessions and forces a new enrollment. There is no bypass.
* Every receiver (including billboard, TV, radio, phone) has one serving cell; a channel
  fires only if that cell is selected and operational.
* Simulated outages are chosen per run by the operator and stored in the run snapshot.
* SMS: one recipient per run, at most five real sends per run, `TEST ONLY` prefix,
  320-character limit, mock unless real mode is enabled, configured, allowlisted and
  confirmed for that run.
* Rejected alert input is stored with status `rejected` so history shows it.

## Deviations from the proposed stack

* Map: schematic SVG in local metres instead of Leaflet + GeoJSON, and no pyproj. The
  scenario has no geographic coordinates yet, and the schematic works offline.
* Receiver events reach clients by a 0.2 s database poll inside the WebSocket handler
  rather than a push. Simple and restart-safe; revisit if timing targets need it.
* Migrations are plain numbered SQL files with a small runner, not Alembic.

## Inputs only you can provide

1. **Second factor:** does the teacher expect TOTP, or specifically SMS one-time codes?
2. **SMS provider:** which service, with a confirmed account that can reach the test
   phone's number (trial restrictions, sender rules, cost). Needed before a
   `RealSmsGateway` can be written. Purchases and account verification are yours to do.
3. **Test recipient:** a consenting phone number, entered by an administrator in the
   dashboard (never in the repository or chat).
4. **Billboard hardware:** exact display module, controller board, serial speed.
5. **Phone:** model and Android version; whether a Kotlin app is required or the browser
   view is acceptable for the first demonstration.
6. **Two machines:** their addresses, to generate certificates and confirm firewalls.
7. **Deadline and semester length**, to date the remaining gates.
8. **Official title:** the university's official project title was kept as given.

## Suggested next steps

1. Review the six GEO fixtures and the security defaults above.
2. Run the setup on your two real computers and report what fails.
3. Open the receiver page on the real phone, TV and radio machines; add local media.
4. Choose the SMS provider, then add the provider adapter and one supervised real send.
5. Choose the billboard hardware, then write and test the firmware.
6. Build the experiment harness (20 / 100 / 10 trials) and record real measurements.
