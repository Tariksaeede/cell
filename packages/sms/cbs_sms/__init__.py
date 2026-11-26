"""SMS delivery shared by both computers.

[EN] Provider-independent SMS sending. Computer 2 uses it for alert SMS during
     a run; Computer 1 can use it to send one-time login codes. Concrete
     dispatchers: ``mock`` (nothing leaves the machine), ``android_gateway``
     (an Android phone on the LAN running "SMS Gateway for Android" sends the
     SMS through its own SIM) and ``gsm_modem`` (a USB GSM modem, AT commands).

[TR] Sağlayıcıdan bağımsız SMS gönderimi. Bilgisayar 2 bunu çalıştırma
     sırasında uyarı SMS'i için, Bilgisayar 1 ise tek kullanımlık giriş kodu
     göndermek için kullanabilir. Somut gönderici türleri: ``mock`` (makineden
     hiçbir şey çıkmaz), ``android_gateway`` (yerel ağdaki bir Android telefon
     "SMS Gateway for Android" uygulamasıyla kendi SIM kartından SMS gönderir)
     ve ``gsm_modem`` (USB GSM modem, AT komutları).
"""
