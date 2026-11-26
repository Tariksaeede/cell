# Integrated Cell Broadcasting System for Emergency Communication

Laboratory prototype for the CSE 496 graduation project (Gebze Technical University).
An authorised operator signs in with two factors, enters a **test** warning and a target
area, and starts a simulation. Computer 1 validates the warning, builds project XML and
sends it encrypted to Computer 2, which selects simulated cells and drives the outputs.

> This is a classroom simulation. It is not connected to any operator Cell Broadcast
> network, it is not CAP-compliant (the XML is a CAP-inspired project profile), and it
> cannot make an ordinary phone receive a genuine Cell Broadcast warning.

## What exists today

| Area | State |
|------|-------|
| Password + TOTP login, roles, sessions, CSRF, audit (FR-01, FR-02) | Implemented and tested |
| Alert entry, project XML + XSD, validation, history (FR-03, FR-04) | Implemented and tested |
| Synthetic cells, geographic selection, outages, metrics (FR-05, FR-06) | Implemented and tested |
| AES-256-GCM transfer, replay and tamper rejection, idempotency (FR-07, FR-13) | Implemented and tested |
| Virtual receivers (FR-08) | Implemented and tested |
| TV / radio browser client, interim phone view (FR-08, FR-10) | Implemented; TV checked in a browser, radio audio and a real phone not yet checked |
| Billboard adapter and frame protocol (FR-09) | Implemented against a **mock transport only**; no firmware, no hardware |
| SMS outbox with mock gateway (FR-11) | Implemented and tested |
| **Real** SMS (FR-11) | **Not implemented**: no provider chosen, no real SMS has been sent |
| Android app (FR-08) | Not started |
| Experiments and measurements (FR-12) | Logs and metrics exist; the 100-alert / 20-trial / 10-trial experiments have **not** been run |

Details, test evidence and the list of things that need your input: [docs/STATUS.md](docs/STATUS.md).
Known limitations: [docs/LIMITATIONS.md](docs/LIMITATIONS.md). Setup: [docs/SETUP.md](docs/SETUP.md).

## Quick start on one machine

```bash
python3 -m venv .venv
```

```bash
.venv/bin/pip install -e ".[dev]"
```

```bash
.venv/bin/python -m pytest
```

To run the two backends and the dashboard, follow [docs/SETUP.md](docs/SETUP.md).

## Layout

```
apps/control_api/     Computer 1: auth, alerts, XML, dispatch, audit
apps/distribution/    Computer 2: intake, targeting, adapters, SMS outbox, receiver client page
apps/dashboard/       React + TypeScript operator interface (served by Computer 1)
apps/mobile_android/  Placeholder: Android app not started
firmware/billboard/   Placeholder: frame protocol documented, firmware not written
packages/contracts/   Alert model, XSD, envelope, commands, event vocabulary
scenarios/            Synthetic topology and the six GEO fixtures
scripts/              Secret generation, local CA, launcher
tests/                AUTH, AUTHZ, XML, GEO, CRYPTO, CLIENT, BILLBOARD, SMS, WORKFLOW
docs/                 Status, setup, architecture, limitations
```
