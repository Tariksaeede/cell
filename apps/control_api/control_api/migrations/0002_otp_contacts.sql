-- [EN] One-time codes by email or SMS (spec section 4.1): each account gets an
--      email address and/or phone number, and a login challenge carries the
--      hash of the code that was sent for it.
-- [TR] E-posta veya SMS ile tek kullanımlık kodlar (şartname 4.1): her hesaba
--      e-posta ve/veya telefon eklenir; giriş sınaması, kendisi için gönderilen
--      kodun özetini taşır.

ALTER TABLE users ADD COLUMN email TEXT;
ALTER TABLE users ADD COLUMN phone_e164 TEXT;

ALTER TABLE sessions ADD COLUMN otp_hash TEXT;
ALTER TABLE sessions ADD COLUMN otp_expires_at TEXT;
ALTER TABLE sessions ADD COLUMN otp_sent_count INTEGER NOT NULL DEFAULT 0;
ALTER TABLE sessions ADD COLUMN otp_last_sent_at TEXT;
ALTER TABLE sessions ADD COLUMN otp_channel TEXT;
ALTER TABLE sessions ADD COLUMN otp_destination TEXT;      -- [EN] masked only | [TR] yalnızca maskeli
