# Real SMS without an SMS provider / SMS sağlayıcısı olmadan gerçek SMS

[EN](#en) · [TR](#tr)

---

<a id="en"></a>
## EN

### Short answer

You do not need an SMS provider account. One of your own Android phones, with its normal SIM
card, can act as the SMS gateway. Computer 2 sends it an HTTP request over the LAN and the
phone sends an ordinary SMS from its SIM. The recipient (a teammate's phone) gets the message
in its normal SMS app. The cost is whatever your mobile plan charges per SMS.

This path is **implemented and tested against an imitation of the gateway app's API**. It has
**not been tried with a real phone yet**: that is the next step, and it needs your phone.

### Options compared

| Option | What you need | State in this project |
|--------|---------------|-----------------------|
| **Android phone as gateway** (recommended) | One Android phone with a SIM, the free open-source app *SMS Gateway for Android* (Apache-2.0, `github.com/capcom6/android-sms-gateway`), same Wi-Fi as Computer 2 | `android_gateway` dispatcher implemented; status polling, TTL, no-resend rules tested with an imitation phone |
| USB GSM modem | A USB 3G/4G modem that accepts AT commands, plus a SIM | `gsm_modem` dispatcher implemented, minimal (one plain-ASCII SMS ≤ 160 chars, no delivery reports), **untested on hardware** |
| Cloud SMS API (Twilio, Netgsm, …) | An account; in Turkey usually a registered sender name and company/individual verification; Internet on Computer 2 | Not implemented. Can be added behind the same interface if the department provides an account |
| ADB from the computer | — | Not viable: Android does not let a computer send an SMS silently over ADB without root or a person tapping *Send* |

### Two phones, two roles

* **Gateway phone (A)**: runs the app and sends. Keep it on a charger near Computer 2.
* **Recipient phone (B)**: a consenting team member's phone, registered in the dashboard and
  mapped to a simulated cell. It needs nothing installed.
* If you also use SMS login codes (`auth.mfa_method: sms`), the operator's phone that receives
  the code must also be a different phone from A.

### Setup, step by step

1. **Network.** Put phone A and Computer 2 on the same Wi-Fi. Campus networks (eduroam) often
   block device-to-device traffic ("client isolation"); if Computer 2 cannot reach the phone,
   use a small router or a laptop/phone hotspot for the demo LAN. Give phone A a fixed address
   (DHCP reservation) or update the address in the config each time.
2. **App.** Install *SMS Gateway for Android* on phone A (from its GitHub releases or app
   store listing). Allow the SMS permission. Turn **Local Server** on and press **Start Service**.
   The app shows the phone's local address (for example `http://192.168.1.50:8080`) and a
   username and password. Exclude the app from battery optimisation.
3. **Confirm the API path.** From Computer 2's browser open `http://<phone-ip>:8080/docs`.
   The app's README documents `POST /message`, its OpenAPI file documents `POST /messages`.
   Use whichever the running app shows. If the app refuses plain HTTP from Computer 2, read
   the *Build Variants* section of its README and install the variant that allows it.
4. **Configure Computer 2.** In `config/simulation.yaml`:
   ```yaml
   sms:
     dispatcher: android_gateway
     real_enabled: true          # only for the real-SMS demonstration; false otherwise
     android_gateway:
       base_url: http://192.168.1.50:8080
       messages_path: /message   # or /messages, see step 3
   ```
   In `.env.distribution` (never in git): `CBS_SMS_GATEWAY_USERNAME=…` and `CBS_SMS_GATEWAY_PASSWORD=…`.
   Restart Computer 2.
5. **Check without sending.**
   ```bash
   set -a; . ./.env.distribution; set +a; .venv/bin/python -m distribution.cli sms-gateway-check
   ```
   Expect `"reachable": true` and `"credentials_accepted": true`. The same check is under
   *Administration → Check SMS gateway* in the dashboard.
6. **Register phone B.** Dashboard → *Administration → Test recipients*: label, number in
   international form (`+90 5xx …`), the simulated cell it belongs to, and the consent box.
7. **One test SMS (gateway spike, gate G0).**
   ```bash
   set -a; . ./.env.distribution; set +a; .venv/bin/python -m distribution.cli sms-test --recipient "Burak's phone"
   ```
   Type `YES`. The command prints the gateway states (Pending → Sent → Delivered) for up to a
   minute and appends them, with a masked number, to `var/sms_test_log.jsonl`. Write down when
   the SMS actually appeared on phone B.
8. **Real run from the dashboard.** Select *SMS to test phone* and *Real SMS*, press
   *Preview*: you see the exact text, its encoding and SMS-part estimate, and which recipients
   are in a selected, operational cell. Tick the confirmation and start. When the SMS appears on
   phone B, enter the time under the run status (*Record observation*).

### What the system guarantees

* Real SMS is off unless `sms.real_enabled` is true, a real dispatcher is configured, the
  recipient is allowlisted with consent, and the operator confirms that specific run.
* Every real SMS starts with `TEST ONLY`. At most one recipient and five real sends per run
  (configurable down, never up).
* Exactly one outbox job per run, recipient and channel: refreshes, reconnects and repeated
  requests never create another SMS.
* Our job ID is sent as the gateway message ID, and a TTL equal to the remaining alert lifetime
  is set, so a message stuck in the phone's queue is not sent after the warning has expired.
* If the answer from the phone is lost, the job becomes `unknown` and is looked up on the phone
  by its ID. It is never resent automatically.
* Gateway states (`accepted`, `sent`, `delivered`) and the manual observation are stored and
  shown separately. A delivery report does not prove a person read the message.
* Turkish letters ğ ş ı İ ç are transliterated by default (`sms.transliterate`) so the message
  stays in GSM-7 and fits in fewer SMS parts. The billboard, TV and radio keep the original text.

### Troubleshooting

| Symptom | Likely cause |
|---------|--------------|
| `reachable: false` | Different network, client isolation, phone asleep, service stopped, wrong address |
| `credentials_accepted: false` | Username/password in `.env.distribution` do not match the app |
| `gateway_rejected` | Wrong `messages_path`, or the number format; check `/docs` on the phone |
| Stays `accepted` (Pending) | No signal or credit on phone A, SIM not selected (`sim_number` on dual-SIM phones) |
| `failed` with a reason | Shown as reported by the phone, e.g. no service |
| `unknown`, *needs operator review* | The phone could not be asked; check phone A's app before doing anything |

### Do you need to ask your advisor?

Not for the technique: the gateway phone works without any provider. It is worth telling the
advisor that real SMS will be sent from a team member's own SIM to consenting team phones only,
and asking whether the department would rather provide a SIM or a provider account. The other
open question for the advisor is whether a code by SMS/email is the expected second factor
(both are implemented, as is an authenticator app).

---

<a id="tr"></a>
## TR

### Kısa cevap

SMS sağlayıcı hesabına ihtiyacınız yok. Kendi Android telefonlarınızdan biri, normal SIM
kartıyla, SMS ağ geçidi olarak çalışabilir. Bilgisayar 2 yerel ağ üzerinden telefona bir HTTP
isteği gönderir ve telefon SIM kartından sıradan bir SMS gönderir. Alıcı (bir ekip üyesinin
telefonu) mesajı normal SMS uygulamasında görür. Maliyet, hattınızın SMS ücreti kadardır.

Bu yol **kodlandı ve ağ geçidi uygulamasının API'sinin bir taklidine karşı test edildi**.
**Henüz gerçek bir telefonla denenmedi**: bir sonraki adım budur ve sizin telefonunuzu gerektirir.

### Seçeneklerin karşılaştırması

| Seçenek | Gerekenler | Projedeki durum |
|---------|------------|-----------------|
| **Ağ geçidi olarak Android telefon** (önerilen) | SIM'li bir Android telefon, ücretsiz ve açık kaynak *SMS Gateway for Android* uygulaması (Apache-2.0), Bilgisayar 2 ile aynı Wi-Fi | `android_gateway` gönderici kodlandı; durum sorgulama, TTL ve tekrar göndermeme kuralları taklit telefonla test edildi |
| USB GSM modem | AT komutu kabul eden USB 3G/4G modem ve SIM | `gsm_modem` gönderici sade haliyle kodlandı (tek, en fazla 160 karakter düz ASCII SMS, teslim raporu yok), **donanımda test edilmedi** |
| Bulut SMS API (Twilio, Netgsm, …) | Hesap; Türkiye'de genellikle kayıtlı gönderici adı ve kurumsal/bireysel doğrulama; Bilgisayar 2'de İnternet | Kodlanmadı. Bölüm bir hesap sağlarsa aynı arayüzün arkasına eklenebilir |
| Bilgisayardan ADB | — | Uygun değil: Android, root veya bir kişinin *Gönder*'e basması olmadan ADB üzerinden sessizce SMS göndermeye izin vermez |

### İki telefon, iki rol

* **Ağ geçidi telefonu (A)**: uygulamayı çalıştırır ve gönderir. Bilgisayar 2'nin yanında şarjda tutun.
* **Alıcı telefon (B)**: onay vermiş bir ekip üyesinin telefonu; panelde kaydedilir ve bir simüle
  hücreye bağlanır. Üzerine hiçbir şey kurulmaz.
* SMS ile giriş kodu da kullanıyorsanız (`auth.mfa_method: sms`), kodu alan operatör telefonu
  da A'dan farklı bir telefon olmalıdır.

### Adım adım kurulum

1. **Ağ.** Telefon A ile Bilgisayar 2'yi aynı Wi-Fi'ye bağlayın. Kampüs ağları (eduroam) çoğu
   zaman cihazlar arası trafiği engeller ("istemci yalıtımı"); Bilgisayar 2 telefona
   ulaşamıyorsa gösterim için küçük bir modem/router veya bir dizüstü/telefon hotspot'u
   kullanın. Telefon A'ya sabit adres verin (DHCP rezervasyonu) ya da her seferinde ayardaki
   adresi güncelleyin.
2. **Uygulama.** *SMS Gateway for Android*'i telefon A'ya kurun (GitHub sürümlerinden veya
   uygulama mağazasından). SMS iznini verin. **Local Server**'ı açın ve **Start Service**'e
   basın. Uygulama telefonun yerel adresini (örn. `http://192.168.1.50:8080`), bir kullanıcı adı
   ve parola gösterir. Uygulamayı pil optimizasyonundan hariç tutun.
3. **API yolunu doğrulayın.** Bilgisayar 2'nin tarayıcısında `http://<telefon-ip>:8080/docs`
   adresini açın. Uygulamanın README'si `POST /message`, OpenAPI dosyası `POST /messages`
   yazıyor; çalışan uygulama hangisini gösteriyorsa onu kullanın. Uygulama Bilgisayar 2'den
   gelen düz HTTP'yi reddederse README'deki *Build Variants* bölümünü okuyup buna izin veren
   sürümü kurun.
4. **Bilgisayar 2'yi ayarlayın.** `config/simulation.yaml` içinde yukarıdaki İngilizce
   bölümdeki `sms:` örneğini kullanın. `.env.distribution` dosyasına (asla git'e değil)
   `CBS_SMS_GATEWAY_USERNAME=…` ve `CBS_SMS_GATEWAY_PASSWORD=…` yazın. Bilgisayar 2'yi yeniden başlatın.
5. **Göndermeden kontrol edin.** `python -m distribution.cli sms-gateway-check` komutunu
   çalıştırın; `"reachable": true` ve `"credentials_accepted": true` görmelisiniz. Aynı kontrol
   panelde *Administration → Check SMS gateway* altında da var.
6. **Telefon B'yi kaydedin.** Panel → *Administration → Test recipients*: etiket, uluslararası
   biçimde numara (`+90 5xx …`), ait olduğu simüle hücre ve onay kutusu.
7. **Tek test SMS'i (ağ geçidi denemesi, G0 aşaması).** `python -m distribution.cli sms-test
   --recipient "Burak's phone"` çalıştırıp `YES` yazın. Komut ağ geçidi durumlarını (Pending →
   Sent → Delivered) en fazla bir dakika yazdırır ve maskeli numarayla `var/sms_test_log.jsonl`
   dosyasına ekler. SMS'in telefon B'de gerçekte ne zaman göründüğünü not edin.
8. **Panelden gerçek çalıştırma.** *SMS to test phone* ve *Real SMS* seçip *Preview*'a basın:
   tam metni, kodlamasını, SMS parça tahminini ve hangi alıcıların seçili ve çalışan bir hücrede
   olduğunu görürsünüz. Onay kutusunu işaretleyip başlatın. SMS telefon B'de görünce zamanı
   çalıştırma durumunun altına girin (*Record observation*).

### Sistemin garantileri

* Gerçek SMS; `sms.real_enabled` açık, gerçek bir gönderici ayarlı, alıcı onaylı ve izin
  listesinde, operatör de o çalıştırmayı ayrıca onaylamadıkça kapalıdır.
* Her gerçek SMS `TEST ONLY` ile başlar. Çalıştırma başına en fazla bir alıcı ve beş gerçek
  gönderim (ayarla azaltılabilir, artırılamaz).
* Çalıştırma, alıcı ve kanal başına tam olarak bir giden kutusu işi: sayfa yenileme, yeniden
  bağlanma ve tekrarlanan istekler asla yeni SMS oluşturmaz.
* İş kimliğimiz ağ geçidine mesaj kimliği olarak gönderilir ve uyarının kalan süresi kadar bir
  TTL verilir; telefonun kuyruğunda kalan bir mesaj uyarı bittikten sonra gönderilmez.
* Telefonun yanıtı kaybolursa iş `unknown` olur ve kimliğiyle telefonda sorgulanır. Asla
  kendiliğinden tekrar gönderilmez.
* Ağ geçidi durumları (`accepted`, `sent`, `delivered`) ile elle gözlem ayrı saklanır ve ayrı
  gösterilir. Teslim raporu, birinin mesajı okuduğunu kanıtlamaz.
* Türkçe ğ ş ı İ ç harfleri varsayılan olarak dönüştürülür (`sms.transliterate`); böylece mesaj
  GSM-7'de kalır ve daha az SMS parçasına sığar. Tabela, TV ve radyo özgün metni gösterir.

### Sorun giderme

| Belirti | Olası neden |
|---------|-------------|
| `reachable: false` | Farklı ağ, istemci yalıtımı, telefon uykuda, servis durmuş, yanlış adres |
| `credentials_accepted: false` | `.env.distribution` içindeki kullanıcı adı/parola uygulamadakiyle aynı değil |
| `gateway_rejected` | Yanlış `messages_path` veya numara biçimi; telefondaki `/docs` sayfasına bakın |
| `accepted` (Pending) durumunda kalıyor | Telefon A'da çekim veya bakiye yok, SIM seçili değil (çift SIM'de `sim_number`) |
| Nedenli `failed` | Telefonun bildirdiği şekilde gösterilir, örn. servis yok |
| `unknown`, *needs operator review* | Telefona sorulamadı; bir şey yapmadan önce telefon A'daki uygulamaya bakın |

### Danışman hocaya sormanız gerekiyor mu?

Teknik açıdan gerekmiyor: ağ geçidi telefonu hiçbir sağlayıcı olmadan çalışır. Yine de hocaya
gerçek SMS'in bir ekip üyesinin kendi SIM kartından yalnızca onay vermiş ekip telefonlarına
gönderileceğini söylemeniz ve bölümün bir SIM veya sağlayıcı hesabı vermeyi tercih edip
etmeyeceğini sormanız iyi olur. Hocaya sorulacak diğer açık konu, beklenen ikinci faktörün SMS/e-posta
kodu olup olmadığıdır (bunların ikisi de, doğrulayıcı uygulama da kodlandı).
