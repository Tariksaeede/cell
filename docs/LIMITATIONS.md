# Known limitations

## What the project is not

* Not a public-warning network. No commercial Cell Broadcast Centre, base station, SDR,
  FM or TV transmission, or carrier integration.
* Not CAP-compliant. The XML uses the project namespace `urn:gtu:emergency-sim:alert:1`
  and a project XSD. Polygons are `x,y` pairs in a local metric frame, unlike CAP.
* Cell selection is a prototype rule over synthetic polygons. Nothing is inferred from a
  phone's real tower, cell ID or signal. SMS targets a registered number; the "cell" that
  decides SMS eligibility is the simulated cell assigned to that phone in the scenario.
* No handover, interference, propagation, congestion or mobility. Receivers are stationary.

## Evidence levels

Status screens deliberately distinguish what was actually observed:

| Evidence | Meaning |
|----------|---------|
| `modeled` | The simulator decided a virtual receiver would receive. Nothing was displayed anywhere. |
| `app receipt` | A receiver client reported that it painted the warning. Not proof a person read it. |
| `mock transport` | Billboard frames were recorded in memory. No hardware involved. |
| `serial write` | Bytes were written to the serial port; nothing acknowledged them. |
| `firmware ack` | The controller acknowledged the frame. Not proof the display lit up. |
| `mock gateway` | The SMS was recorded locally. No message left the lab. |
| `provider accepted / sent / delivered` | What an SMS provider reported. Not proof of receipt on the phone. |

Manual observation of the phone's SMS app is a separate fact and must be recorded by hand.

## Engineering limits in this version

* One language (English), one active run at a time, one scenario (`campus-grid`).
* Encryption is one-directional (Computer 1 -> Computer 2 commands). Status reads from
  Computer 2 are plain JSON protected by TLS and the service credential.
* Local stop is not CAP cancellation. Alert update and cancel messages are not implemented.
* An SMS that was submitted cannot be recalled by stop or expiry.
* SMS text is readable by the recipient and travels through the SMS system; the
  inter-computer AES key does not protect it.
* Receiver clients report `displayed` after the browser paints. Background tabs, a locked
  phone or battery restrictions can delay or prevent that; such runs show `no receipt`.
* Receiver events are polled from the database every 0.2 s, which adds up to that much
  latency per client and is included in any timing you measure.
* The map is a schematic in local metres. Leaflet and pyproj from the proposed stack are
  not used because no geographic coordinates are involved yet.
* Retention/cleanup, experiment export, and status polling of already-accepted real SMS
  are not implemented.
* The dashboard has no screens yet for: MFA reset, role change, audit trail, receiver
  enrollment (API or CLI only).
