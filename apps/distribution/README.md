# apps/distribution — Computer 2 (CBC simulation and distribution hub)

[EN](#en) · [TR](#tr)

<a id="en"></a>
## EN

Runs on Computer 2. Authenticates Computer 1, decrypts and re-validates every command
(stage 2), selects simulated cells, sends events to the billboard/TV/radio browser clients,
records virtual receptions, runs the durable SMS outbox and serves the client page.

| File | Purpose |
|------|---------|
| `main.py` | App factory: internal API (service token), client WebSocket and receipts, client page |
| `config.py` | Settings from `config/simulation.yaml` + `.env.distribution` |
| `engine.py` | Intake, run start, client fan-out, SMS outbox, status polling, expiry, restart recovery |
| `targeting.py` | Cell selection rule and coverage/reach metrics (pure functions) |
| `sms.py` | Exact alert SMS text (`TEST ONLY` prefix, transliteration, part estimate) |
| `cli.py` | `enroll-client`, `sms-gateway-check`, `sms-test` |
| `static/index.html` | Billboard / TV / radio client page at `/client/` |
| `migrations/` | SQLite schema |

Config keys: `sms.*`, `clients.*`, `lan.clock_skew_seconds`, `simulation.sender`.
Secrets: `CBS_PAYLOAD_KEY`, `CBS_SERVICE_TOKEN`, `CBS_SMS_GATEWAY_USERNAME/PASSWORD`.

```bash
.venv/bin/python scripts/run.py distribution
```

```bash
set -a; . ./.env.distribution; set +a; .venv/bin/python -m distribution.cli enroll-client --receiver BILLBOARD-1
```

```bash
set -a; . ./.env.distribution; set +a; .venv/bin/python -m distribution.cli sms-gateway-check
```

<a id="tr"></a>
## TR

Bilgisayar 2'de çalışır. Bilgisayar 1'in kimliğini doğrular, her komutun şifresini çözüp
yeniden doğrular (2. aşama), simüle hücreleri seçer, tabela/TV/radyo tarayıcı istemcilerine
olay gönderir, sanal alımları kaydeder, kalıcı SMS giden kutusunu çalıştırır ve istemci
sayfasını sunar.

Dosyalar: `main.py` iç API, istemci WebSocket'i ve alındı bildirimleri; `config.py` ayarlar;
`engine.py` alım, çalıştırma, dağıtım, SMS giden kutusu, durum sorgulama, süre dolumu ve
yeniden başlatma sonrası uzlaştırma; `targeting.py` hücre seçim kuralı ve metrikler; `sms.py`
SMS metninin tam hali; `cli.py` belirteç üretimi, ağ geçidi kontrolü ve tek test SMS'i;
`static/index.html` `/client/` adresindeki istemci sayfası; `migrations/` SQLite şeması.

Ayar anahtarları: `sms.*`, `clients.*`, `lan.clock_skew_seconds`. Gizli bilgiler
`.env.distribution` dosyasındadır. Komutlar yukarıdadır; gerçek SMS kurulumu için
`docs/SMS_GATEWAY.md` dosyasına bakın.
