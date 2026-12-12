# CSV export does not escape

The CSV we hand to finance falls apart in Excel: any row whose customer name contains a comma
(say `Zhang San, key account`) pushes every later field one column over.

The export is hand-concatenated and never escapes per the CSV rules. Finance says this has
happened three times this week.
