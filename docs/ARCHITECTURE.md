# Architecture

Two Python (FastAPI) processes that mirror the two physical computers, a React
dashboard, and a shared contract package. Each backend owns one SQLite file and they
talk only through the APIs below.

```
Browser --HTTPS--> Computer 1 (control_api) --HTTPS + service token + AES-256-GCM--> Computer 2 (distribution)
  dashboard          auth, alerts, XML,                                              intake, targeting, outbox
                     dispatch, audit      <----- status polling (HTTPS) -----        |-- virtual receivers (modeled)
                                                                                     |-- WSS -> billboard / TV / radio browser clients
                                                                                     '-- HTTP on the LAN -> Android gateway phone -> SMS
                                                                                         (or USB GSM modem; mock by default)
```

## One run

1. Operator signs in: password -> 5-minute restricted challenge -> one-time code by SMS/email,
   or TOTP -> rotated full session.
2. Operator saves a warning. Computer 1 builds the canonical `Alert`, serialises project
   XML, and validates that XML with the XSD and semantic rules.
3. Preview asks Computer 2 what would happen (cells, receivers, exact SMS text with its
   encoding and part estimate). It creates nothing.
4. Launch: Computer 1 stores a dispatch with a run ID and an idempotency key, seals a
   `RunCommand` in an envelope, and posts it with the service token.
5. Computer 2 checks the service token, authenticates and decrypts the envelope, checks
   freshness, parses and validates the XML again, and inserts the run and the
   accepted-message record in one transaction. Repeats return the stored outcome.
6. The worker applies the selection rule to the scenario snapshot, records modeled
   virtual receptions, emits client events and queues SMS jobs for recipients mapped to
   selected, operational cells. Real jobs are polled for gateway status.
7. Clients display and send receipts. The dashboard polls status through Computer 1.
8. On expiry or local stop, clients are cleared and unsent SMS is canceled.

## Independent state machines

* Alert: draft, valid, rejected, expired
* Run: created (Computer 1), accepted, running, completed, stopped, failed, interrupted
* Channel delivery: pending, attempted, displayed, completed, failed, skipped
* SMS job: pending, submitting, mock, accepted, sent, delivered, failed, undelivered,
  unknown, canceled-before-submit

A failed channel never fails the run; the run summary becomes `completed-with-errors`.

## Envelope

Fields: `version, key_id, message_id, run_id, sent_at, expires_at, nonce, ciphertext`.
Binary fields are Base64. Associated data is the ASCII JSON array
`[version, key_id, message_id, run_id, sent_at, expires_at]` with no whitespace
(`cbs_contracts.envelope.associated_data`). 32-byte key, fresh 12-byte random nonce per
encryption with every used nonce logged on Computer 1, full 16-byte tag. GCM does not
stop replay: Computer 2 also enforces a 60-second envelope lifetime and records every
`message_id`.

## Restart behaviour

On start Computer 2 marks any accepted or running run `interrupted`, cancels unsent SMS,
marks a job caught mid-submission `unknown`, clears client output, and only
then accepts new runs. Real sending never resumes on its own.

## APIs

Computer 1: `/api/auth/*` (login, `otp/verify`, `otp/resend`, `mfa/*` for TOTP), `/api/alerts`,
`/api/alerts/{id}/validate`, `/api/scenario`, `/api/runs`, `/api/runs/preview`, `/api/runs/{id}`,
`/api/runs/{id}/events`, `/api/runs/{id}/stop`, `/api/runs/{id}/sms-jobs/{job}/observation`,
`/api/admin/users`, `/api/admin/users/{id}/mfa-reset`, `/api/admin/test-recipients`,
`/api/admin/sms-gateway`, `/api/admin/audit`.

Computer 2: `/internal/runs`, `/internal/runs/{id}/stop`, `/internal/runs/{id}/status`,
`/internal/scenarios/{id}`, `/internal/targeting/preview`, `/internal/sms-recipients`,
`/internal/runs/{id}/sms-jobs/{job}/observation`, `/internal/sms-gateway/check`
(all need the service token); `WSS /clients/events`, `POST /clients/receipts` (receiver
token); `/client/` (receiver page).

Errors are `{"error": {"code", "message", "correlation_id"}}`.
