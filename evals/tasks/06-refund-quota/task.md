# pending refunds do not claim quota

Two refund requests on the same order both went through, and together they refund more than
was ever collected.

The quota only counts settled refunds and ignores the ones still in approval. A pending refund
has not paid out yet, but it has claimed the quota, so it must be deducted too; only a rejected
one gives the quota back.
