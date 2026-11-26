-- [EN] SMS recipients are mapped to a simulated cell instead of a phone-app receiver
--      (spec section 9.2), the physical billboard is replaced by a browser client,
--      and SMS jobs gain status-polling and manual-observation fields.
-- [TR] SMS alıcıları telefon uygulaması alıcısı yerine bir simüle hücreye bağlanır
--      (şartname 9.2), fiziksel tabela tarayıcı istemcisiyle değiştirilir ve SMS
--      işlerine durum sorgulama ile elle gözlem alanları eklenir.

ALTER TABLE sms_recipients ADD COLUMN cell_id TEXT;
UPDATE sms_recipients
   SET cell_id = (SELECT r.cell_id FROM receivers r WHERE r.receiver_id = sms_recipients.receiver_id LIMIT 1);
ALTER TABLE sms_recipients DROP COLUMN receiver_id;

ALTER TABLE sms_jobs ADD COLUMN dispatcher TEXT;
ALTER TABLE sms_jobs ADD COLUMN submitted_at TEXT;
ALTER TABLE sms_jobs ADD COLUMN last_polled_at TEXT;
ALTER TABLE sms_jobs ADD COLUMN observed_at TEXT;        -- [EN] seen on the phone by a person | [TR] bir kişi telefonda gördü
ALTER TABLE sms_jobs ADD COLUMN observation_note TEXT;
