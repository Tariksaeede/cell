# packages/sms — SMS dispatchers (cbs_sms)

[EN](#en) · [TR](#tr)

<a id="en"></a>
## EN

The `SMSDispatcher` interface and its adapters, shared by Computer 2 (alert SMS) and
Computer 1 (SMS login codes). Setup guide: [docs/SMS_GATEWAY.md](../../docs/SMS_GATEWAY.md).

| File | Purpose |
|------|---------|
| `dispatchers.py` | `SMSDispatcher`; `MockSMSDispatcher`; `AndroidGatewayDispatcher` (SMS Gateway for Android, Local Server); `GsmModemDispatcher` (AT commands, untested on hardware); `build_dispatcher` |
| `gsm7.py` | GSM-7 / UCS-2 detection, SMS-part estimate, Turkish transliteration |
| `phone.py` | E.164 normalisation and masking |

Config keys: `sms.dispatcher`, `sms.android_gateway.*`, `sms.gsm_modem.*`, `sms.transliterate`.
Results are `mock`, `accepted`, `sent`, `delivered`, `failed` or `unknown`; an unknown outcome is
never resent automatically.

<a id="tr"></a>
## TR

`SMSDispatcher` arayüzü ve bağdaştırıcıları; Bilgisayar 2 (uyarı SMS'i) ve Bilgisayar 1 (SMS
giriş kodları) tarafından ortak kullanılır. `dispatchers.py` arayüz, mock, Android ağ geçidi
(SMS Gateway for Android, Local Server) ve GSM modem (AT komutları, donanımda test edilmedi);
`gsm7.py` GSM-7 / UCS-2 tespiti, SMS parça tahmini, Türkçe harf dönüşümü; `phone.py` E.164
biçimi ve maskeleme. Ayar anahtarları yukarıdadır. Sonucu bilinmeyen bir gönderim asla
kendiliğinden tekrar gönderilmez. Kurulum: `docs/SMS_GATEWAY.md`.
