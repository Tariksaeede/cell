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

For the USB GSM modem SMS option also install `pip install -e ".[modem]"`.

Simulation parameters (second-factor method, SMS dispatcher and limits, billboard slides,
timeouts) live in `config/simulation.yaml`. Secrets and machine-specific values live in the
`.env.*` files created below.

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

The second factor is chosen with `auth.mfa_method` in `config/simulation.yaml`:

* `totp` (default, works offline): sign in with the password, scan the QR code with any
  authenticator app, enter the code, save the recovery codes.
* `sms`: the code is sent by the SMS gateway phone (see [SMS_GATEWAY.md](SMS_GATEWAY.md)).
  Create the administrator with `--phone +90…`; that phone must not be the gateway phone.
  Put the gateway credentials in `.env.control` as well.
* `email`: the code is sent by SMTP (`auth.email` in the YAML file, `CBS_SMTP_USERNAME` and
  `CBS_SMTP_PASSWORD` in `.env.control`; for Gmail use an app password). Needs Internet on
  Computer 1. Create the administrator with `--email`.

Further accounts are created under **Administration**, with the email or phone the method needs.

## 5. Receivers

Issue one token per billboard, TV or radio screen on Computer 2:

```bash
set -a; . ./.env.distribution; set +a; .venv/bin/python -m distribution.cli enroll-client --receiver TV-1
```

Receivers in the default scenario: `BILLBOARD-1`, `TV-1`, `RADIO-1`. Open
`https://<C2>:9443/client/` in a browser, paste the token and press **Connect and enable
media** (browsers only allow sound after a deliberate action). The page can be shown on any
screen on the LAN, including Computer 1's. Optional local media goes in `media/` (see
`media/README.md`).

## 6. Software billboard

The billboard is the same client page with the `BILLBOARD-1` token. It rotates the normal
signage slides from `clients.billboard` in `config/simulation.yaml` and switches to a
full-screen warning. Put it full screen (F11) on whichever monitor plays the billboard.

## 7. SMS

Mock mode is the default everywhere. Add the consenting test phone under
**Administration -> Test recipients** and map it to a simulated cell. Real SMS goes through
an Android phone running *SMS Gateway for Android* (or a USB GSM modem): follow
[SMS_GATEWAY.md](SMS_GATEWAY.md). It also needs `sms.real_enabled: true`, an allowlisted
recipient and the operator's confirmation for each run.

## 8. Backup

Each backend owns one SQLite file under `var/`. Stop the backend, copy the file, start
again. Back up `.env.*` separately and privately; a database backup without
`CBS_TOTP_ENC_KEY` cannot recover TOTP secrets, and that separation is intentional.
