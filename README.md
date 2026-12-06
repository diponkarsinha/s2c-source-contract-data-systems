# s2c-practice-source

Simulated **source systems** for my Source-to-Contract (S2C) data platform.
The client (role-play: ADAM, Head of Procurement) delivers files from 5 systems.
In real life these come via SFTP, API or events; here, a Git push simulates a delivery.

## Sources

| System | Table | Format | Owner (role-play) | Delivery |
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

## Security

- `.gitignore` keeps secrets and local files out
- Secret scanning and push protection are on