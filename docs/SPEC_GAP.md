# Specification v2 vs. this repository / Şartname v2 ve bu depo

Compared against `integrated_cell_broadcasting_system_specification.md` (the expanded,
Turkey-focused specification) and the shorter AI-context version, on 26 November 2026.
"Done" means implemented and covered by automated tests; anything checked only by hand or
not at all is labelled so.

## Özet (TR)

Şu anda **yapılmış olanlar**: e-posta/SMS kodu ile iki faktörlü giriş (`OTPDeliveryService`,
TOTP seçeneği de duruyor), soyut `SMSDispatcher` ile gerçek SMS yolu (Android telefon ağ
geçidi ve GSM modem bağdaştırıcıları), hücre → telefon numarası eşlemesi, yazılım tabelası,
TV ve radyo tarayıcı istemcileri, GSM-7 parça sayacı ve Türkçe harf dönüşümü, AES-256-GCM ve
tekrar saldırısı koruması, iki aşamalı doğrulama, süre dolunca içeriğin geri gelmesi ve
merkezi `config/simulation.yaml`.

**Henüz yapılmayanlar** (büyükten küçüğe): CAP yapısının şartnamedeki hale getirilmesi
(`<info>`/`<area>` blokları, WGS84 `lat,lon` çokgenleri, çoklu çokgen, `tr-TR` + `en-US` bilgi
blokları, `Update`/`Cancel` ve `references`), `pyproj` ile metrik CRS ve Marmara topolojisi
(baz istasyonları **ve** radyo vericileri), çift Türkiye haritası (81 il), hibrit kesinti
motoru (manuel + afet fiziği, tohumlu PRNG), afet ön ayarları ve şablonlar, çalışma anında
ayar paneli, radyo için çift ton ve Türkçe TTS, ve tüm eski kaynak dosyalarda iki dilli yorumlar.

Önerilen sıra aşağıda. Kapsam uyarısı: v2 şartnamesi, teslim raporundaki "iki öğrenci için
pratik kalsın" önerisinin birkaç katıdır; özellikle afet fiziği kesinti modeli ve ülke çapı
ön ayarlar için önceliği danışman hocayla netleştirmenizi öneririm.

## Status by specification area (EN)

| Spec area | State | Notes |
|-----------|-------|-------|
| 2FA, Email or SMS OTP behind `OTPDeliveryService` (4.1) | **Done** | `email` (SMTP), `sms` (through the gateway phone), `console` (development only). TOTP kept as `totp`. 5-minute codes, attempt limits, resend cooldown |
| AES-256-GCM, unique nonce, tamper and replay rejection (4.2) | **Done** | Unchanged from the baseline |
| Dual-stage validation (5.4) | **Done for the current schema** | Will be redone with the new CAP structure |
| CAP structure: `info`/`area`, `category`, `parameter`, repeatable `info` (tr-TR/en-US), repeatable `polygon` (5.2) | Not started | Current XML is flat with local x,y metres |
| `status` Actual + red frame + confirmation modal (6.2) | Not started | Current profile allows Test/Exercise only. Real SMS will keep its `TEST ONLY` prefix regardless |
| `msgType` Update / Cancel with `references`, clients refresh/clear (5.3) | Not started | A local stop exists; it is not CAP Cancel |
| WGS84 + `pyproj` metric CRS, coordinate-order module (5.5) | Not started | Needed before maps and presets |
| Marmara synthetic topology with cells **and** radio transmitters, elevation, tier, grid zone (7.1) | Not started | Current topology is a 7-cell synthetic grid |
| Reached / Missed / Spillover classification (7.2) | **Done** (as eligible / cell_unavailable / outside_target_receptions) | Will be renamed to the spec's terms with the new topology |
| Outage Mode A, manual (7.3) | Partly | Per-run cell outages chosen in the dashboard; no Map 2 toggles, no radio transmitters, no `outage_reason` |
| Outage Mode B, hazard physics with seeded PRNG (7.3) | Not started | Largest single item |
| Map 1 composer with 81 provinces, districts, coasts (6.4) | Not started | Needs a licensed GeoJSON source (proposal: geoBoundaries, CC BY 4.0) |
| Map 2 live monitor with WebSocket telemetry (6.4) | Not started | Status is polled today |
| Hazard presets and parameterised bilingual templates (6.1, 6.2) | Not started | |
| Software billboard, bilingual rotation (8) | Billboard **done**; rotation not | Rotation needs bilingual `info` blocks |
| TV overlay (8) | **Done** | Checked in a browser |
| Radio: tone + announcement, restore (8) | Partly | 880 Hz beep or packaged clip; the spec's 853+960 Hz dual tone and Turkish TTS normaliser are not done; radio audio not listened to |
| Mobile: no app, SMS + virtual receivers (8) | **Done** | Phone-app channel removed |
| GSM-7 / UCS-2 counter and transliteration toggle (8) | **Done** | Estimate shown in the run preview |
| `SMSDispatcher` with mock + pluggable adapters (9.1) | **Done** | `mock`, `android_gateway`, `gsm_modem`. Real phone test pending |
| Cell -> zero or more phone numbers (9.2) | **Done** | Recipients are mapped to a cell by an administrator |
| Central config files (rule 1) | Partly | `config/simulation.yaml` + `.env`; changes need a restart. No runtime settings API/panel yet |
| Bilingual inline comments (rule 2) | Partly | New and changed files have `[EN]`/`[TR]` headers and docstrings; older modules still English-only |
| Bilingual folder READMEs (rule 3) | **Done for current folders** | Keep them in sync as folders change |
| Acceptance experiments (11) | Not started | 20/20 XML and six GEO cases exist as tests; latency/expiry trials not run |

## Proposed order of work

Each phase ends with passing tests and a short demo; later phases build on earlier ones.

1. **CAP v2 and geography core.** New XSD and model (`info`/`area`/`parameter`/`references`,
   repeatable `info` and `polygon`, `lat,lon` WGS84), one coordinate-conversion module,
   `pyproj` metric CRS (EPSG:5254 or UTM 35N), Update/Cancel lifecycle on Computer 2 and in
   the clients, and a new Marmara topology with cells and radio transmitters. New 20/20 XML
   corpus and new GEO fixtures in real coordinates.
2. **Maps and manual outage.** Leaflet Map 1 (draw/select target) and Map 2 (live stations,
   receivers, outage reasons), click-to-toggle Mode A outages, live status over WebSocket,
   runtime settings API and panel with reset-to-defaults.
3. **Operator speed features.** Hazard presets (coastal buffer, neighbour provinces,
   magnitude circle, wind plume), bilingual templates with automatic `en-US` block,
   Actual-status confirmation modal, billboard language rotation, radio dual tone and TTS.
4. **Hazard-physics outage (Mode B)** with a seeded PRNG, the six Turkey scenarios, and the
   experiment harness for the 20 / 100 / 10 trials.

Things I need from you for phase 1: confirmation that v2 is the target, and agreement to
use geoBoundaries (CC BY 4.0) or another source you prefer for Turkish province boundaries.
