# Source data profile (round 1)

Profiled on 2026-12-07 with DuckDB 1.1.3 (DBeaver), files in `data/initial/`.

| Table | Format | Grain (1 row =) | Key | Rows | Date range | Problems found |
|---|---|---|---|---|---|---|
| sap_po_items | CSV `;`, decimal comma, dates YYYYMMDD | 1 PO line | EBELN+EBELP | 3,244 | PO date 2026-01-01 → 2026-10-30 | Key unique (0 duplicates). 20 lines deleted (LOEKZ = L). 4 lines where amount ≠ qty × price. 5 lines to a blocked supplier. 6 lines on a closed cost centre. 3 lines with an unknown category code. 3 lines on an inactive category. 2,423 lines without contract (normal: off-contract spend). 6 currencies (EUR, USD, CHF, GBP, INR, CNY). |
| sap_invoices | Parquet (typed: dates DATE, amounts DOUBLE) | 1 invoice line | BELNR+GJAHR+BUZEI | 2,451 | Fill in from step 8 | Fill in from your queries. Expect: invoices without a PO, invoices on deleted PO lines, credit memos (SHKZG = H, negative), reversals (STBLG), billed above PO price, quantity above PO. |
| sap_suppliers | XML (SAP IDoc CREMAS) | 1 supplier | LIFNR | 208 | Created 2015-01-11 → updated 2026-10-30 | Key unique. 8 VAT numbers used by 2 supplier IDs (duplicate suppliers). 6 blocked suppliers (SPERR). 6 suppliers updated before created. |
| sap_fx_rates | XML (monthly average, 1 EUR = rate × currency) | 1 currency per month | month+currency | 109 | 2025-01 → 2026-10 | Key unique. 5 currencies, 22 months each, except INR: 21. Missing rate: INR 2026-08, which PO lines need. |
| sap_cost_centers | CSV `,`, dates YYYY-MM-DD | 1 cost centre | kostl | 20 | Valid from 2015-01-01 | Key unique. 3 closed cost centres; 6 PO lines booked on them after closing. |
| ariba_contracts | JSON (nested list `contracts`) | 1 contract | contract_id | 268 | Start 2023-01-18 → end 2029-11-16 | Key unique. 3 contracts end before they start. 4 signed after they start. 5 soft-deleted. 10 overlapping contract pairs (same supplier + category). 4 contracts whose supplier VAT is not in SAP. Status: 210 Active, 49 Expired, 9 Draft. |
| ref_categories | CSV `,`, dates YYYY-MM-DD | 1 category | category_id | 25 | Valid from 2015-01-01 | Key unique. 3-level tree (2 / 8 / 15). 2 inactive categories (used by 3 PO lines). |
