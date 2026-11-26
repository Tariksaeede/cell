# apps/control_api — Computer 1 (originator)

[EN](#en) · [TR](#tr)

<a id="en"></a>
## EN

Runs on Computer 1. Serves the dashboard and the operator API, enforces two-factor login and
permissions, turns form input into project XML (stage 1 validation), keeps alert history and
the audit trail, and sends encrypted run commands to Computer 2.

| File | Purpose |
|------|---------|
| `main.py` | App factory, error format, security headers, picks the login-code delivery service |
| `config.py` | Settings from `config/simulation.yaml` + `.env.control` |
| `core.py` | Request context, sessions, permission checks, CSRF/origin checks, audit helper |
| `auth.py` | Password → restricted challenge → code by SMS/email or TOTP → full session |
| `otp.py` | `OTPDeliveryService`: email (SMTP), SMS (gateway), console (development only) |
| `security.py` | Argon2id, TOTP, token hashing, recovery codes, TOTP secret encryption |
| `alerts.py` | Alert form, XML generation and validation, history, expiry |
| `runs.py` | Preview, launch (idempotent), stop, status, SMS observation |
| `admin.py` | Accounts and contacts, SMS test recipients, gateway check, audit trail |
| `distribution_client.py` | HTTPS client to Computer 2 with the service token |
| `cli.py` | `create-admin` |
| `migrations/` | SQLite schema, applied in order at start-up |

Config keys: `auth.*`, `lan.*`, `simulation.*`, and `sms.*` when `auth.mfa_method` is `sms`.
Secrets: `CBS_PAYLOAD_KEY`, `CBS_SERVICE_TOKEN`, `CBS_TOTP_ENC_KEY`, `CBS_SMTP_*`, `CBS_SMS_GATEWAY_*`.

```bash
.venv/bin/python scripts/run.py control
```

```bash
set -a; . ./.env.control; set +a; .venv/bin/python -m control_api.cli create-admin --username <name> --phone +90...
```

```bash
.venv/bin/python -m pytest tests/test_auth.py tests/test_otp.py
```

<a id="tr"></a>
## TR

Bilgisayar 1'de çalışır. Paneli ve operatör API'sini sunar, iki faktörlü girişi ve yetkileri
uygular, form girdisini proje XML'ine çevirir (1. aşama doğrulama), uyarı geçmişini ve denetim
kaydını tutar, şifreli çalıştırma komutlarını Bilgisayar 2'ye gönderir.

Dosyalar: `main.py` uygulama fabrikası ve giriş kodu teslim servisinin seçimi; `config.py`
`config/simulation.yaml` + `.env.control` ayarları; `core.py` oturum, yetki, CSRF ve denetim
yardımcıları; `auth.py` parola → kısıtlı sınama → SMS/e-posta kodu veya TOTP → tam oturum;
`otp.py` `OTPDeliveryService` (e-posta, SMS, yalnızca geliştirme için konsol); `security.py`
Argon2id, TOTP, belirteç özetleri, kurtarma kodları; `alerts.py` uyarı formu, XML üretimi ve
doğrulaması; `runs.py` önizleme, başlatma, durdurma, durum, SMS gözlemi; `admin.py` hesaplar,
SMS test alıcıları, ağ geçidi kontrolü, denetim kaydı; `distribution_client.py` Bilgisayar 2
istemcisi; `cli.py` `create-admin`; `migrations/` SQLite şeması.

Ayar anahtarları: `auth.*`, `lan.*`, `simulation.*`; `auth.mfa_method` `sms` ise `sms.*`.
Gizli bilgiler `.env.control` dosyasındadır. Çalıştırma ve test komutları yukarıdadır.
