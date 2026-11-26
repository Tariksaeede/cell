# Android test app (not started)

Proposed default is a Kotlin app for one existing Android phone, used in the foreground.
Nothing has been built. It needs the device model, Android version and build machine.

The receiver contract it must implement already exists on Computer 2:

* `WSS /clients/events` - first message `{"type":"auth","token":"<receiver token>"}`,
  then a `hello` message and `client.show` / `client.clear` events.
* `POST /clients/receipts` with `Authorization: Bearer <receiver token>` and
  `{"event_id": "...", "receipt": "displayed" | "cleared"}`.

The phone holds only its own receiver token. It never receives an operator session, a
TOTP secret, provider credentials or the inter-computer key, and it needs no SMS-reading
permission: a real SMS arrives in the phone's normal SMS app.

Interim option: the receiver client page at `https://<Computer 2>:9443/client/` can be
opened in the phone's browser with the `PHONE-1` token. It shows the warning for the
phone's simulated cell over Wi-Fi. That is a browser page, not this app, and it has not
been checked on a real phone yet.
