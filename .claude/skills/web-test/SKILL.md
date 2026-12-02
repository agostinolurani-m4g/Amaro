---
name: web-test
description: Esegue la suite unittest di apps/web con le variabili d'ambiente richieste e confronta i risultati con i fallimenti già noti. Usala dopo ogni modifica a apps/web e prima di un commit.
---
# Test di apps/web

Dalla cartella `apps/web` (bash):

```bash
export NEXI_ENDPOINT=https://example.test/nexi NEXI_SUCCESS_URL=https://example.test/s NEXI_FAILURE_URL=https://example.test/f SESSION_SECRET=test M4G_SITE_PASSWORD=test
python -m unittest discover -s tests -p "test_*.py" 2>&1 | grep -E "^(FAIL|ERROR):|^Ran|^OK|^FAILED"
```

PowerShell: `$env:NEXI_ENDPOINT="https://example.test/nexi"; ...` poi lo stesso comando.

Solo un modulo: `python -m unittest discover -s tests -p "test_gestionale.py"` (i test importano `_no_real_email`, quindi serve `-s tests`).

## Fallimenti noti (preesistenti, dicembre 2026)

- `test_m4g_pages.M4gPageTests.test_merch_page_no_delivery_notice`
- `test_m4g_pages.M4gPaidEmailTests.test_bulk_logistics_email`
- `test_m4g_pages.M4gPageTests.test_bar_legal_and_multi_voucher_codes`
- `test_m4g_pages.M4gPageTests.test_bar_manual_payment_flow`
- `test_manual_review_email.ManualReviewEmailTests.test_admin_member_document_download`

Riporta sempre: totale test, nuovi fallimenti rispetto a questa lista, eventuali fallimenti risolti (aggiorna la lista).

Nota: i test usano il DB `apps/web/amaro.db` (gitignored); per isolarli imposta `DATABASE_URL=sqlite:////tmp/amaro_test.db`.
