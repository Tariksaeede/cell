# tests — automated tests / otomatik testler

[EN](#en) · [TR](#tr)

<a id="en"></a>
## EN

`pytest` runs both backends in-process, joined by the real HTTP contract (`conftest.py`), with a
fake clock. No test can send a real SMS: SMS uses the mock dispatcher, `fake_phone.py` (an
imitation of the SMS Gateway for Android API, exercised through the real HTTP adapter) or a
scripted serial port. See `docs/STATUS.md` for what each file covers.

```bash
.venv/bin/python -m pytest
```

<a id="tr"></a>
## TR

`pytest`, iki arka ucu gerçek HTTP sözleşmesiyle birbirine bağlı olarak aynı süreçte ve sahte
bir saatle çalıştırır. Hiçbir test gerçek SMS gönderemez: SMS için mock gönderici,
`fake_phone.py` (SMS Gateway for Android API'sinin gerçek HTTP bağdaştırıcısıyla kullanılan
taklidi) veya senaryolu bir seri port kullanılır. Hangi dosyanın neyi kapsadığı
`docs/STATUS.md` içindedir.
