# config — simulation settings / simülasyon ayarları

[EN](#en) · [TR](#tr)

<a id="en"></a>
## EN

`simulation.yaml` holds every tunable simulation parameter, with comments in English and
Turkish: second-factor method and code timing, LAN timeouts, billboard slides, SMS dispatcher,
limits, transliteration and gateway address. Both computers read it at start-up (restart after
a change). Use another file with `CBS_CONFIG_FILE=/path/to/file.yaml`.

Secrets never go here: keys, tokens, passwords and phone numbers belong in the git-ignored
`.env.control` / `.env.distribution` files or in the dashboard (SMS recipients). Unsafe
combinations, such as console login codes without `CBS_ALLOW_CONSOLE_OTP=1`, stop start-up
with an explanation. A runtime settings panel is planned (see `docs/SPEC_GAP.md`).

<a id="tr"></a>
## TR

`simulation.yaml`, ayarlanabilir tüm simülasyon parametrelerini İngilizce ve Türkçe
açıklamalarla tutar: ikinci faktör yöntemi ve kod süreleri, ağ zaman aşımları, tabela
slaytları, SMS göndericisi, sınırlar, harf dönüşümü ve ağ geçidi adresi. İki bilgisayar da
başlangıçta okur (değişiklikten sonra yeniden başlatın). Başka bir dosya için
`CBS_CONFIG_FILE=/yol/dosya.yaml` kullanın. Gizli bilgiler buraya yazılmaz; `.env.*`
dosyalarına veya panele (SMS alıcıları) girilir. Güvensiz birleşimler başlangıcı bir
açıklamayla durdurur. Çalışma anında ayar paneli planlanmıştır.
