-- a copy of the database doesn't declare: remove the stored ELSTER certificate
-- and its PIN, and send test cases only
UPDATE res_company
   SET l10n_de_eric_store_certificate = false,
       l10n_de_eric_certificate_name = NULL,
       l10n_de_eric_pin = NULL,
       l10n_de_eric_test = true;

DELETE FROM ir_attachment
 WHERE res_model = 'res.company'
   AND res_field = 'l10n_de_eric_certificate';
