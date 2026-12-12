# stacked discounts use the wrong base

One SKU carries two stackable 10% discounts (member 10% + campaign 10%). We take 20% off,
but it should be 19%.

The rule is that each stacked discount applies to the balance left by the previous one,
not to the original amount. Right now every layer uses the gross, so the more layers the worse.
