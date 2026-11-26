# Setup runbook

Tested with Python 3.13 and Node 22 on Linux, both backends on one machine
(`localhost`). It has **not** yet been run on two separate computers; the steps
for that are written out below but are unverified.

## 1. Install

```bash
python3 -m venv .venv
```

```bash
.venv/bin/pip install -e ".[dev]"
```

```bash
cd apps/dashboard && npm install && npm run build
```

For the real billboard (serial transport) also install `pip install -e ".[billboard]"`.

## 2. Secrets and certificates

```bash
.venv/bin/python scripts/gen_secrets.py --computer1-host <C1 address> --computer2-host <C2 address>
```

```bash
.venv/bin/python scripts/dev_certs.py --computer1 localhost <C1 address> --computer2 localhost <C2 address>
```

`gen_secrets.py` writes `.env.control` and `.env.distribution`. `dev_certs.py` writes a
local certificate authority and one certificate per computer into `certs/`. All of these
are git-ignored. For two computers:

* Computer 1 needs `.env.control`, `certs/ca.crt`, `certs/computer1.crt`, `certs/computer1.key`.
* Computer 2 needs `.env.distribution`, `certs/computer2.crt`, `certs/computer2.key`.
* Move them out of band (USB stick). Never through the repository, e-mail or chat.
* `certs/ca.key` stays on the machine that generated it.

Install `certs/ca.crt` as a trusted authority in the browser that opens the dashboard and
on every device that opens the receiver client page. Do not click through certificate
warnings as a habit, and do not disable verification in code.

Three independent secrets are used: `CBS_PAYLOAD_KEY` (command encryption),
`CBS_SERVICE_TOKEN` (Computer 1 authenticating to Computer 2) and `CBS_TOTP_ENC_KEY`
(TOTP secrets at rest, Computer 1 only). Losing `CBS_TOTP_ENC_KEY` means every user must
re-enroll.

## 3. Start

Computer 2 first:

```bash
.venv/bin/python scripts/run.py distribution
```

Computer 1:

```bash
.venv/bin/python scripts/run.py control
```

Defaults: Computer 1 serves `https://<C1>:8443` (dashboard and API), Computer 2 serves
`https://<C2>:9443` (internal API, receiver WSS, receiver client page at `/client/`).
Open those two ports on the LAN firewall only. Nothing needs to be reachable from the Internet.
Both clocks should be synchronised: TOTP tolerates one 30-second step and envelopes
tolerate 30 seconds of skew.

## 4. First administrator and two-factor enrollment

On Computer 1 (environment variables from `.env.control` must be loaded):

```bash
set -a; . ./.env.control; set +a; .venv/bin/python -m control_api.cli create-admin --username <name>
```

Open the dashboard, sign in with the password, scan the QR code with any TOTP
authenticator app, enter the code, and save the recovery codes. Further accounts are
created under **Administration**; each enrolls its own authenticator at first login.

## 5. Receivers

Issue one token per TV, radio or phone view on Computer 2:

```bash
set -a; . ./.env.distribution; set +a; .venv/bin/python -m distribution.cli enroll-client --receiver TV-1
```

Receivers in the default scenario: `TV-1`, `RADIO-1`, `PHONE-1`. Open
`https://<C2>:9443/client/` on the device, paste the token and press **Connect and enable
media** (browsers only allow sound after a deliberate action). Optional local media goes
in `media/` (see `media/README.md`).

## 6. Billboard

Default is `CBS_BILLBOARD_TRANSPORT=mock`, which needs no hardware and reports the
evidence level `mock transport`. For hardware set `CBS_BILLBOARD_TRANSPORT=serial`,
`CBS_BILLBOARD_PORT` and `CBS_BILLBOARD_BAUD`. The serial path is untested; see
`firmware/billboard/README.md`.

## 7. SMS

Mock mode is the default everywhere. Add the consenting test phone under
**Administration -> SMS test recipients**. Real SMS additionally needs a provider adapter
(not written yet), `CBS_SMS_REAL_ENABLED=1` on Computer 2, an allowlisted recipient, and
the operator's explicit confirmation for each run. See `docs/STATUS.md`.

## 8. Backup

Each backend owns one SQLite file under `var/`. Stop the backend, copy the file, start
again. Back up `.env.*` separately and privately; a database backup without
`CBS_TOTP_ENC_KEY` cannot recover TOTP secrets, and that separation is intentional.
