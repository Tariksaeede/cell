# Status, traceability and open inputs

Updated 26 November 2026. For the comparison with specification v2 (Turkey maps, CAP v2,
hazard outages) see [SPEC_GAP.md](SPEC_GAP.md).

## Durum özeti (TR)

210 otomatik test geçiyor. İki arka uç tek makinede ayrı HTTPS süreçleri olarak çalıştırıldı
ve bir tarayıcıyla uçtan uca denendi: SMS koduyla giriş, hücreye bağlı alıcı, gerçek SMS kipi,
yazılım tabelası ve elle gözlem kaydı. Bu denemede telefon yerine ağ geçidi uygulamasının
API'sini taklit eden bir sunucu kullanıldı. **Gerçek bir telefonla, iki ayrı bilgisayarda veya
gerçek bir SMS ile henüz denenmedi.** Sıradaki adım: [SMS_GATEWAY.md](SMS_GATEWAY.md) adımlarını
kendi telefonunuzla uygulamak.

## What "tested" means

* **Automated:** 210 tests (`pytest`). Both backends run in-process, joined by the real HTTP
  contract, with a fake clock. SMS uses the mock dispatcher, an in-memory imitation of the
  *SMS Gateway for Android* API (requests go through the real HTTP adapter), or a scripted
  serial port for the GSM modem.
* **Live on one machine:** both backends as separate HTTPS processes with SMS login codes and
  real-SMS mode on, pointed at a stand-in HTTP server imitating the gateway app, driven in a
  headless browser: SMS-code sign-in (wrong code refused), recipient added in cell C2, gateway
  check, preview of a one-part GSM-7 SMS with Turkish letters transliterated, confirmed real
  run, billboard warning and restore at expiry, gateway status polled to *Delivered*, manual
  observation recorded.
* **Not yet:** a real Android phone, a real SMS, a GSM modem, two physical computers, radio
  audio, any performance experiment.

| Test file | Cases | Covers |
|-----------|-------|--------|
| `test_auth.py` | 23 | FR-01, FR-02 with TOTP |
| `test_otp.py` | 22 | FR-01 with codes by SMS and by email |
| `test_config.py` | 9 | YAML settings, refusal of unsafe combinations |
| `test_xml.py` | 45 | FR-03, FR-04 (20 valid + 20 invalid) |
| `test_geo.py` | 14 | FR-05, FR-06 (six fixtures) |
| `test_crypto.py` | 21 | FR-07, FR-13 |
| `test_workflow.py` | 19 | FR-03..FR-13 end to end, billboard/TV/radio clients |
| `test_sms.py` | 25 | FR-11 outbox rules in mock mode |
| `test_sms_dispatchers.py` | 20 | Android gateway and GSM modem adapters, GSM-7 counting |
| `test_sms_real_path.py` | 12 | Real-mode path to an imitation gateway phone, polling, TTL, observation |

## Requirement traceability

| ID | Requirement | State |
|----|-------------|-------|
| FR-01 | Login with mandatory second factor | **Done.** Code by SMS or email (spec 4.1) or TOTP, chosen in `config/simulation.yaml` |
| FR-02 | Server-side operator / administrator permissions | **Done** |
| FR-03 | Manual warning entry and history | **Done** (current flat schema; CAP v2 pending) |
| FR-04 | CAP-inspired XML | **Done for the current schema**; CAP v2 structure pending, see SPEC_GAP |
| FR-05 / FR-06 | Target, synthetic cells, outages | **Done** on the local grid; Marmara WGS84 topology pending |
| FR-07 | AES-256-GCM transfer | **Done** |
| FR-08 | Virtual receivers; phones | Virtual receivers **done**. Spec v2 has no mobile app: phones are reached by SMS only |
| FR-09 | Billboard | **Done as a software billboard** (browser client, rotating signage, full-screen warning). No hardware |
| FR-10 | TV overlay, radio interruption | **Done** in the browser client; radio audio not listened to; spec's dual tone and TTS pending |
| FR-11 | SMS to an eligible phone during a run | Mock **done**. Real path **implemented** (Android gateway, GSM modem), tested against an imitation; **real phone test pending** |
| FR-12 | Expiry, logs, metrics, repeatable tests | Expiry, logs, metrics **done**; experiments not run |
| FR-13 | Tamper and duplicate rejection | **Done** |

## Decisions taken in this update

* **Billboard:** physical billboard dropped (your decision); software billboard served by
  Computer 2's client page, viewable on any screen including Computer 1's.
* **SMS:** no provider account; an Android phone with *SMS Gateway for Android* in Local
  Server mode is the recommended dispatcher. USB GSM modem kept as a fallback adapter.
* **SMS eligibility:** an administrator maps each consenting recipient to a simulated cell
  (spec 9.2). The phone's real carrier cell plays no part.
* **Real SMS text** always starts with `TEST ONLY`, whatever the alert's CAP status.
* **Turkish letters** are transliterated in SMS by default to stay in GSM-7 (`sms.transliterate`).
* **Second factor:** default stays `totp` because it works offline; switch to `sms` or `email`
  in the YAML file. SMS login codes need a different phone from the gateway phone.

## Inputs only you can provide

1. **Try the gateway with your phone:** follow [SMS_GATEWAY.md](SMS_GATEWAY.md) up to the
   `sms-test` step and tell me what `sms-gateway-check` and `sms-test` print.
2. **Second factor for the demo:** `sms`, `email` or `totp`? (All three work.)
3. **Specification:** is v2 the target? See the phase plan in [SPEC_GAP.md](SPEC_GAP.md).
4. **Province boundaries source** for the Turkey maps (proposal: geoBoundaries, CC BY 4.0).
5. **Two machines:** their addresses, to generate certificates; and the real deadline.
