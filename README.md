# s2c-source-contract-data-systems

Simulated **source systems** for the Source-to-Contract (S2C) data platform
([s2c-procurement-analytics-data-pipeline](https://github.com/diponkarsinha/s2c-procurement-analytics-data-pipeline)).
A fictional procurement department delivers data from SAP, Ariba Contracts, Ariba Sourcing, a supplier-risk vendor and reference lists.
In real life these come via SFTP, API or events; here, a Git push simulates a delivery.

## Sources

| System | Table | Format | Business owner (simulated) | Delivery |
|---|---|---|---|---|
| SAP | po_items | CSV | Procurement ops | Daily |
| SAP | invoices | Parquet | Accounts payable | Daily |
| SAP | suppliers | XML | Master data team | Daily (changes) |
| SAP | fx_rates | XML | Treasury | Daily |
| SAP | cost_centers | CSV | Finance controlling | Monthly |
| Ariba Contracts | contracts | JSON | Contract managers | Daily |
| Ariba Contracts | approvals | CSV | Contract managers | Daily |
| Ariba Sourcing | events | JSON | Category managers | Daily |
| Ariba Sourcing | requests | JSON (3 pages) | Category managers | Daily |
| Supplier Risk | risk_esg | JSON | External risk vendor | Weekly |
| Reference | categories | CSV | Procurement excellence | On change |
| Reference | savings_tracker | Excel | Category managers (manual) | Weekly |

## Folders

- `data/initial/`: first full delivery (history)
- `data/incoming/`: new daily deliveries (picked up by the pipeline)
- `data/generated/`: daily deltas built by the generator (not in git, rebuilt from the date)

## Daily deltas and the scale test

`scripts/generate_delivery.py` builds one day's delta from `data/initial/`, in the same formats:
new PO lines (about 70 % on contract at the contract price, some with price variance, the rest maverick),
late lines (PO date 3 days back), changes to older lines (newer `AEDAT`, one deleted with `LOEKZ = L`),
one exact duplicate row, invoices for about 60 % of the new POs plus one credit note,
two suppliers that move city (SCD2 input), the month's FX rates, one new and one activated contract.
`NETWR = MENGE x NETPR / PEINH`; quantities and prices are drawn from the history, so values look like it.

The random seed is the date (and scale): the same date always gives the same bytes, so a delivery can be rebuilt and re-sent.

```bash
pip install -r requirements.txt
python scripts/generate_delivery.py --date 20261101 --days 7     # a week of deltas
python scripts/generate_delivery.py --date 20261201 --scale 100  # scale test: 4,000 new lines in one day
DELIVER_DIR=data/generated python scripts/ingest_files.py        # dry run without LAKE_ACCOUNT
```

The `daily_delivery` workflow runs this at 05:00 UTC and delivers to `landing/` with the `_SUCCESS` manifest.
The schedule is off unless the repo variable `DAILY_DELIVERY` is `on`; "Run workflow" takes a date, days and scale.

Pinned packages (`requirements.txt`): pyarrow 26.0.1, pytest 9.2.0, ruff 0.17.7; AzCopy 10.34.3 in the workflows.

## Security

- `.gitignore` keeps secrets and local files out
- Secret scanning and push protection are on