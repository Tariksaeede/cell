# scenarios — synthetic topology and fixtures

[EN](#en) · [TR](#tr)

<a id="en"></a>
## EN

`campus-grid.json`: six 100 m macro cells and one overlapping micro cell in a local metric
frame, ten virtual receivers, and the billboard, TV and radio clients, each with a serving
cell. `fixtures/geo-fixtures.json`: the six GEO scenarios with expected cells, receivers and
metrics, worked out by hand from the grid (please review). SMS recipients are not in the
scenario: an administrator maps each one to a cell in the dashboard.

A Marmara topology in WGS84 coordinates with base stations and radio transmitters is planned
(`docs/SPEC_GAP.md`, phase 1).

<a id="tr"></a>
## TR

`campus-grid.json`: yerel metrik düzlemde altı adet 100 m makro hücre ve bunlarla örtüşen bir
mikro hücre, on sanal alıcı ve her biri bir hizmet hücresine bağlı tabela, TV ve radyo
istemcileri. `fixtures/geo-fixtures.json`: altı GEO senaryosu ve beklenen hücre, alıcı ve
metrikler; ızgaradan elle hesaplandı (lütfen gözden geçirin). SMS alıcıları senaryoda yer
almaz; yönetici her birini panelden bir hücreye bağlar. WGS84 koordinatlı, baz istasyonu ve
radyo vericisi içeren Marmara topolojisi planlanmıştır.
