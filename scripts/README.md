# scripts — setup helpers / kurulum yardımcıları

[EN](#en) · [TR](#tr)

<a id="en"></a>
## EN

| Script | Purpose |
|--------|---------|
| `gen_secrets.py` | Writes `.env.control` and `.env.distribution` with fresh keys; refuses to overwrite |
| `dev_certs.py` | Local certificate authority and one HTTPS certificate per computer, in `certs/` |
| `run.py` | Starts `control` or `distribution` over HTTPS with its `.env` file |

All output is git-ignored. Move secrets between computers out of band (USB stick).

<a id="tr"></a>
## TR

`gen_secrets.py` yeni anahtarlarla `.env.control` ve `.env.distribution` dosyalarını yazar,
var olanların üzerine yazmaz; `dev_certs.py` `certs/` içinde yerel sertifika otoritesi ve her
bilgisayar için bir HTTPS sertifikası üretir; `run.py` `control` veya `distribution` arka ucunu
kendi `.env` dosyasıyla HTTPS üzerinden başlatır. Çıktıların hiçbiri git'e girmez. Gizli
bilgileri bilgisayarlar arasında ağ dışı yoldan (USB bellek) taşıyın.
