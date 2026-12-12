package pricing

import "testing"

func line(qty, unit, tax int64) Line {
	return Line{SKU: "FH-0007", Qty: qty, UnitCent: unit, TaxBps: tax}
}

func TestGrossAndNet(t *testing.T) {
	l := Line{SKU: "A", Qty: 3, UnitCent: 1990, Discount: 500}
	if l.Gross() != 5970 {
		t.Fatalf("gross = %d", l.Gross())
	}
	net, err := l.Net()
	if err != nil {
		t.Fatal(err)
	}
	if net != 5470 {
		t.Fatalf("net = %d", net)
	}
}

func TestDiscountOverGrossRejected(t *testing.T) {
	l := Line{SKU: "A", Qty: 1, UnitCent: 100, Discount: 200}
	if _, err := l.Net(); err == nil {
		t.Fatal("expected error")
	}
}

func TestTaxRoundsHalfUp(t *testing.T) {
	l := Line{SKU: "A", Qty: 1, UnitCent: 1990, TaxBps: 1300}
	tax, err := l.Tax()
	if err != nil {
		t.Fatal(err)
	}
	// 19.90 * 13% = 2.587 -> 2.59
	if tax != 259 {
		t.Fatalf("tax = %d", tax)
	}
}

func TestComputeSimple(t *testing.T) {
	q, err := Compute([]Line{line(3, 1990, 0)}, nil)
	if err != nil {
		t.Fatal(err)
	}
	if q.Total != 5970 || q.Discount != 0 {
		t.Fatalf("quote = %+v", q)
	}
}

func TestComputeExclusiveBest(t *testing.T) {
	all := []Discount{
		{Code: "TEN", Percent: 1000, Priority: 10},
		{Code: "TWENTY", Percent: 2000, Priority: 20},
	}
	q, err := Compute([]Line{line(1, 10000, 0)}, all)
	if err != nil {
		t.Fatal(err)
	}
	if q.Discount != 2000 {
		t.Fatalf("discount = %d", q.Discount)
	}
	if len(q.Codes) != 1 || q.Codes[0] != "TWENTY" {
		t.Fatalf("codes = %v", q.Codes)
	}
}

func TestComputeStackedOrder(t *testing.T) {
	all := []Discount{
		{Code: "HALF", Percent: 5000, Stack: true},
		{Code: "FIFTY", Fixed: 5000, Stack: true},
	}
	q, err := Compute([]Line{line(1, 10000, 0)}, all)
	if err != nil {
		t.Fatal(err)
	}
	if q.Discount != 10000 || q.Total != 0 {
		t.Fatalf("quote = %+v", q)
	}
}

func TestMinGrossFilters(t *testing.T) {
	all := []Discount{{Code: "FULL100", Fixed: 1000, MinGross: 10000}}
	q, err := Compute([]Line{line(1, 5000, 0)}, all)
	if err != nil {
		t.Fatal(err)
	}
	if q.Discount != 0 {
		t.Fatalf("discount = %d", q.Discount)
	}
}

func TestDiscountAllocatedAcrossLines(t *testing.T) {
	lines := []Line{line(1, 1000, 0), line(1, 2000, 0), line(1, 3000, 0)}
	all := []Discount{{Code: "FIX300", Fixed: 300, Stack: true}}
	q, err := Compute(lines, all)
	if err != nil {
		t.Fatal(err)
	}
	if q.Discount != 300 {
		t.Fatalf("discount = %d", q.Discount)
	}
	if q.Net != 5700 {
		t.Fatalf("net = %d", q.Net)
	}
}

func TestEmptyOrder(t *testing.T) {
	if _, err := Compute(nil, nil); err == nil {
		t.Fatal("expected error")
	}
}

func TestAllocateExact(t *testing.T) {
	parts, err := allocate(100, []int64{1, 1, 1})
	if err != nil {
		t.Fatal(err)
	}
	var sum int64
	for _, p := range parts {
		sum += p
	}
	if sum != 100 {
		t.Fatalf("sum = %d", sum)
	}
}