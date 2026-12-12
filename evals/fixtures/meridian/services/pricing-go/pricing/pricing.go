package pricing

// Pricing package used by the store settlement.
//
// All amounts are int64 cents; nothing touches float. Tax and percentages use integer
// multiply/divide with explicit rounding, because floats already drift at the cent level

import (
	"errors"
	"fmt"
)

// Line is one line of an order.
type Line struct {
	SKU      string
	Qty      int64
	UnitCent int64 // unit price, cents
	Discount int64 // line discount, cents
	TaxBps   int64 // tax rate in basis points (1300 = 13%)
}

// Gross is the undiscounted subtotal.
func (l Line) Gross() int64 { return l.UnitCent * l.Qty }

// Net is the discounted subtotal.
func (l Line) Net() (int64, error) {
	if l.Discount < 0 {
		return 0, errors.New("discount must not be negative")
	}
	if l.Discount > l.Gross() {
		return 0, fmt.Errorf("%s: discount %d exceeds gross %d", l.SKU, l.Discount, l.Gross())
	}
	return l.Gross() - l.Discount, nil
}

// Tax is computed on the discounted amount, rounded to the cent.
func (l Line) Tax() (int64, error) {
	net, err := l.Net()
	if err != nil {
		return 0, err
	}
	if l.TaxBps < 0 {
		return 0, errors.New("tax must not be negative")
	}
	return divRound(net*l.TaxBps, 10000), nil
}

// Total is net plus tax.
func (l Line) Total() (int64, error) {
	net, err := l.Net()
	if err != nil {
		return 0, err
	}
	tax, err := l.Tax()
	if err != nil {
		return 0, err
	}
	return net + tax, nil
}

// divRound is a rounding integer division (num/den >= 0).
func divRound(num, den int64) int64 {
	if den <= 0 {
		return 0
	}
	return (num + den/2) / den
}

// Discount is an order-level discount. Percent is in basis points.
type Discount struct {
	Code     string
	Percent  int64 // basis points; 0 means unused
	Fixed    int64 // fixed amount off, cents
	MinGross int64 // threshold; 0 means none
	Stack    bool
	Priority int
}

// Applies reports whether this discount can be used on the order.
func (d Discount) Applies(gross int64) bool {
	if d.MinGross > 0 && gross < d.MinGross {
		return false
	}
	return true
}

// AmountOff is how much this takes off the given base.
func (d Discount) AmountOff(base int64) int64 {
	var off int64
	if d.Percent > 0 {
		off += divRound(base*d.Percent, 10000)
	}
	if d.Fixed > 0 {
		off += d.Fixed
	}
	if off > base {
		off = base
	}
	return off
}

// Select picks the discounts in force: the best of the exclusive ones, all stackable ones.
func Select(gross int64, all []Discount) []Discount {
	var best *Discount
	stack := make([]Discount, 0, len(all))
	for i := range all {
		d := all[i]
		if !d.Applies(gross) {
			continue
		}
		if d.Stack {
			stack = append(stack, d)
			continue
		}
		if best == nil || d.AmountOff(gross) > best.AmountOff(gross) {
			best = &all[i]
		}
	}
	out := make([]Discount, 0, len(stack)+1)
	if best != nil {
		out = append(out, *best)
	}
	out = append(out, stack...)
	return out
}

// Quote is the priced result of a whole order.
type Quote struct {
	Gross    int64
	Discount int64
	Net      int64
	Tax      int64
	Total    int64
	Codes    []string
}

// Compute prices a whole order.
//
// Order of operations: discounts apply in turn to a shrinking base, then the order discount is
// spread back onto each line by its share, tax is computed per discounted line, and everything is
func Compute(lines []Line, all []Discount) (Quote, error) {
	if len(lines) == 0 {
		return Quote{}, errors.New("empty order")
	}
	var gross int64
	for _, l := range lines {
		gross += l.Gross()
	}

	chosen := Select(gross, all)
	remaining := gross
	var off int64
	for _, d := range chosen {
		part := d.AmountOff(remaining)
		off += part
		remaining -= part
	}

	shares, err := allocate(off, lineWeights(lines))
	if err != nil {
		return Quote{}, err
	}

	q := Quote{Gross: gross, Discount: off}
	for i, l := range lines {
		l.Discount += shares[i]
		net, err := l.Net()
		if err != nil {
			return Quote{}, err
		}
		tax, err := l.Tax()
		if err != nil {
			return Quote{}, err
		}
		q.Net += net
		q.Tax += tax
		q.Total += net + tax
	}
	for _, d := range chosen {
		q.Codes = append(q.Codes, d.Code)
	}
	if q.Total != q.Net+q.Tax {
		return Quote{}, errors.New("quote inconsistent")
	}
	return q, nil
}

func lineWeights(lines []Line) []int64 {
	out := make([]int64, len(lines))
	for i, l := range lines {
		out[i] = l.Gross()
	}
	return out
}

// allocate splits total by weights so the parts add up to total exactly.
func allocate(total int64, weights []int64) ([]int64, error) {
	if len(weights) == 0 {
		return nil, errors.New("no weights")
	}
	var sum int64
	for _, w := range weights {
		if w < 0 {
			return nil, errors.New("negative weight")
		}
		sum += w
	}
	if sum == 0 {
		return nil, errors.New("zero weights")
	}
	out := make([]int64, len(weights))
	var given int64
	for i, w := range weights {
		part := total * w / sum
		out[i] = part
		given += part
	}
	// hand out remainders in order so the sum stays exact
	for i := 0; given < total; i = (i + 1) % len(out) {
		out[i]++
		given++
	}
	return out, nil
}