# packages/contracts — shared contracts (cbs_contracts)

[EN](#en) · [TR](#tr)

<a id="en"></a>
## EN

Imported by both computers so the bytes they exchange are built identically. No network,
no database file of its own.

| File | Purpose |
|------|---------|
| `alert.py` | Canonical `Alert`, XML generation, safe parsing, schema + semantic validation |
| `schema/alert-1.0.xsd` | Project XSD (namespace `urn:gtu:emergency-sim:alert:1`), loaded locally only |
| `envelope.py` | AES-256-GCM envelope, associated data, freshness checks |
| `commands.py` | Run/stop commands, channel names, state and event vocabularies, evidence levels |
| `config.py` | Loader for `config/simulation.yaml` |
| `db.py` | SQLite connection, transactions, migration runner |
| `timeutil.py` | UTC RFC 3339 timestamps |

<a id="tr"></a>
## TR

Her iki bilgisayar da bunu içe aktarır; böylece aralarında taşınan baytlar aynı şekilde
oluşturulur. Ağ bağlantısı veya kendi veritabanı yoktur. `alert.py` uyarı modeli, XML üretimi
ve güvenli ayrıştırma; `schema/alert-1.0.xsd` proje XSD'si (yalnızca yerelden yüklenir);
`envelope.py` AES-256-GCM zarfı; `commands.py` komutlar, kanal adları, durum ve olay
sözcükleri; `config.py` `config/simulation.yaml` okuyucusu; `db.py` SQLite yardımcıları;
`timeutil.py` UTC zaman damgaları.
