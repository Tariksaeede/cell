# Integrated Cell Broadcasting System for Emergency Communication

CSE 496 graduation project, Gebze Technical University · Burak Kurtaran, Tarik Saeede ·
Advisor: Prof. Dr. Hasari Çelebi

[EN](#en) · [TR](#tr)

---

<a id="en"></a>
## EN

A laboratory prototype. An authorised operator signs in with two factors, enters a **test**
warning and a target area, and starts a simulation. Computer 1 validates the warning,
builds project XML and sends it encrypted (AES-256-GCM) to Computer 2, which selects
simulated cells and drives the outputs: software billboard, TV, radio, virtual mobile
receivers, and a real SMS sent through an Android phone acting as SMS gateway.

> This is a classroom simulation. It is not connected to an operator Cell Broadcast network,
> and its XML is a CAP-inspired project profile, not CAP 1.2.

### Where things stand

| Area | State |
|------|-------|
| Two-factor login: code by SMS or email, or authenticator app | Done, tested |
| Alert entry, XML + XSD, two-stage validation | Done for the current schema; CAP v2 structure pending |
| Synthetic cells, selection, outages, metrics | Done on a local grid; Marmara WGS84 topology pending |
| AES-256-GCM transfer, replay and tamper rejection | Done, tested |
| Software billboard, TV, radio browser clients | Done; billboard and TV checked in a browser |
| SMS: mock, Android phone gateway, USB GSM modem | Implemented and tested against imitations; **real phone not tried yet** |
| Turkey maps, hazard presets, hazard-physics outages, settings panel | Not started, see [docs/SPEC_GAP.md](docs/SPEC_GAP.md) |

Read next: [docs/STATUS.md](docs/STATUS.md) · [docs/SMS_GATEWAY.md](docs/SMS_GATEWAY.md) ·
[docs/SETUP.md](docs/SETUP.md) · [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) ·
[docs/LIMITATIONS.md](docs/LIMITATIONS.md)

### Quick start (one machine, tests)

```bash
python3 -m venv .venv
```

```bash
.venv/bin/pip install -e ".[dev]"
```

```bash
.venv/bin/python -m pytest
```

### Layout

| Folder | Role |
|--------|------|
| `apps/control_api/` | Computer 1: login, alerts, XML, dispatch, audit |
| `apps/distribution/` | Computer 2: intake, targeting, client fan-out, SMS outbox, client page |
| `apps/dashboard/` | Operator web interface (React + TypeScript), served by Computer 1 |
| `packages/contracts/` | Shared alert model, XSD, envelope, commands, config loader |
| `packages/sms/` | SMS dispatchers (mock, Android gateway, GSM modem), GSM-7 tools |
| `config/` | `simulation.yaml`: every tunable simulation parameter |
| `scenarios/` | Synthetic topology and expected-result fixtures |
| `scripts/` | Secret and certificate generation, launcher |
| `tests/` | Automated tests |
| `docs/` | Status, setup, SMS guide, architecture, limitations, spec gap |

Every folder above has its own README in English and Turkish.

---

<a id="tr"></a>
## TR

Bir laboratuvar prototipi. Yetkili operatör iki faktörle giriş yapar, bir **test** uyarısı ve
hedef alan girer, simülasyonu başlatır. Bilgisayar 1 uyarıyı doğrular, proje XML'ini
oluşturur ve şifreli olarak (AES-256-GCM) Bilgisayar 2'ye gönderir. Bilgisayar 2 simüle
hücreleri seçer ve çıktıları yönetir: yazılım tabelası, TV, radyo, sanal mobil alıcılar ve SMS
ağ geçidi olarak çalışan bir Android telefon üzerinden gönderilen gerçek SMS.

> Bu bir sınıf simülasyonudur. Bir operatörün Hücre Yayını ağına bağlı değildir; XML'i CAP
> 1.2 değil, CAP'ten esinlenen bir proje profilidir.

### Mevcut durum

| Alan | Durum |
|------|-------|
| İki faktörlü giriş: SMS veya e-posta kodu ya da doğrulayıcı uygulama | Tamam, test edildi |
| Uyarı girişi, XML + XSD, iki aşamalı doğrulama | Mevcut şema için tamam; CAP v2 yapısı bekliyor |
| Simüle hücreler, seçim, kesintiler, metrikler | Yerel ızgarada tamam; Marmara WGS84 topolojisi bekliyor |
| AES-256-GCM aktarım, tekrar ve kurcalama reddi | Tamam, test edildi |
| Yazılım tabelası, TV, radyo tarayıcı istemcileri | Tamam; tabela ve TV tarayıcıda denendi |
| SMS: mock, Android telefon ağ geçidi, USB GSM modem | Kodlandı, taklitlere karşı test edildi; **gerçek telefonla henüz denenmedi** |
| Türkiye haritaları, afet ön ayarları, afet fiziği kesintileri, ayar paneli | Başlanmadı, bkz. [docs/SPEC_GAP.md](docs/SPEC_GAP.md) |

Sonra okuyun: [docs/STATUS.md](docs/STATUS.md) · [docs/SMS_GATEWAY.md](docs/SMS_GATEWAY.md) ·
[docs/SETUP.md](docs/SETUP.md)

Hızlı başlangıç için yukarıdaki üç komutu sırayla çalıştırın (sanal ortam, kurulum, testler).

### Klasörler

| Klasör | Görevi |
|--------|--------|
| `apps/control_api/` | Bilgisayar 1: giriş, uyarılar, XML, gönderim, denetim kaydı |
| `apps/distribution/` | Bilgisayar 2: alım, hedefleme, istemcilere dağıtım, SMS giden kutusu, istemci sayfası |
| `apps/dashboard/` | Operatör web arayüzü (React + TypeScript), Bilgisayar 1 sunar |
| `packages/contracts/` | Ortak uyarı modeli, XSD, zarf, komutlar, ayar okuyucu |
| `packages/sms/` | SMS göndericileri (mock, Android ağ geçidi, GSM modem), GSM-7 araçları |
| `config/` | `simulation.yaml`: ayarlanabilir tüm simülasyon parametreleri |
| `scenarios/` | Sentetik topoloji ve beklenen sonuç dosyaları |
| `scripts/` | Gizli anahtar ve sertifika üretimi, başlatıcı |
| `tests/` | Otomatik testler |
| `docs/` | Durum, kurulum, SMS rehberi, mimari, sınırlamalar, şartname karşılaştırması |

Yukarıdaki her klasörün İngilizce ve Türkçe kendi README dosyası vardır.
