# Node checkout truncates tax

The Node checkout service (checkout-node) computes tax one notch low: 13% on 19.90 gives 2.58
where it should be 2.59.

Node never rounds - it truncates.
