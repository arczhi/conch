# import coerces SKUs to numbers

After importing the stores' backfill CSV, every SKU turned into a number: `FH-0007` came in as
`7`, and `ELEC-0031` errored out.

SKUs are strings and the leading zeros matter. The importer must not coerce them to numbers.
