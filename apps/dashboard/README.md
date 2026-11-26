# apps/dashboard — operator web interface

[EN](#en) · [TR](#tr)

<a id="en"></a>
## EN

React + TypeScript single-page app, built into `dist/` and served by Computer 1 from the same
origin as the API. It holds no secrets: the session is an HttpOnly cookie and only the CSRF
token is kept in memory.

| File | Purpose |
|------|---------|
| `src/App.tsx` | Session state, tabs, sign-out |
| `src/Auth.tsx` | Password, code by SMS/email (with resend), TOTP enrollment/verification, recovery codes |
| `src/Workspace.tsx` | Alert form, history, schematic map |
| `src/MapView.tsx` | SVG map of the synthetic cells; drag to draw the target |
| `src/RunPanel.tsx` | Channels, outages, SMS mode, preview, launch, status, SMS observation |
| `src/Admin.tsx` | Accounts and contacts, SMS recipients by cell, gateway check |
| `src/api.ts`, `src/types.ts`, `src/styles.css` | API client, shared types, styles (light/dark) |

```bash
npm install && npm run build
```

`npm run dev` serves on Vite's port and proxies `/api` to `https://localhost:8443`.

<a id="tr"></a>
## TR

React + TypeScript tek sayfa uygulaması; `dist/` klasörüne derlenir ve Bilgisayar 1 tarafından
API ile aynı kökenden sunulur. Gizli bilgi tutmaz: oturum HttpOnly bir çerezdir, bellekte
yalnızca CSRF belirteci durur. `App.tsx` oturum ve sekmeler; `Auth.tsx` parola, SMS/e-posta kodu
(yeniden gönderme dahil), TOTP; `Workspace.tsx` uyarı formu ve geçmiş; `MapView.tsx` sentetik
hücre haritası; `RunPanel.tsx` kanallar, kesintiler, SMS kipi, önizleme, başlatma, durum, SMS
gözlemi; `Admin.tsx` hesaplar, hücreye bağlı SMS alıcıları, ağ geçidi kontrolü. Derleme komutu
yukarıdadır.
