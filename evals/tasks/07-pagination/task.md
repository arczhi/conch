# pagination offset off by one

Paging the order list drops rows: page 2 starts with the last row of page 1, so the whole
list shifts by one.

The frontend sends page numbers starting at 1; the backend computes the offset wrong.
