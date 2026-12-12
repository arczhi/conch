# Go pricing truncates tax rounding

The Go pricing service (pricing-go) disagrees with the Python service by a cent: the same order
comes out one cent lower on the Go side.

For a 19.90 item, 13% tax should be 2.59; Go returns 2.58 while Python returns 2.59. The two
feed one report, and there is a few cents of drift every day.
