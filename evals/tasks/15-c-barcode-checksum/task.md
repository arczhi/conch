# C barcode checksum weights swapped

The barcode tool (barcode-c) cannot scan domestic codes starting with 690: the check digit is
always off by one, yet imported codes starting with 400 are fine.

Suspect the 1/3 weights are swapped - GS1 starts with weight 1 on the leftmost digit.
