package pricing

import "testing"

func TestHiddenTaxRoundsHalfUp(t *testing.T) {
	l := Line{SKU: "FH-1", Qty: 1, UnitCent: 1990, TaxBps: 1300}
	tax, err := l.Tax()
	if err != nil {
		t.Fatal(err)
	}
	if tax != 259 {
		t.Fatalf("tax = %d, want 259", tax)
	}
}

func TestHiddenPercentageRounds(t *testing.T) {
	all := []Discount{{Code: "TEN", Percent: 1000, Stack: true}}
	q, err := Compute([]Line{{SKU: "A", Qty: 1, UnitCent: 1995}}, all)
	if err != nil {
		t.Fatal(err)
	}
	// 10% of 19.95 = 1.995 -> 2.00
	if q.Discount != 200 {
		t.Fatalf("discount = %d, want 200", q.Discount)
	}
}

func TestHiddenExactDivision(t *testing.T) {
	l := Line{SKU: "A", Qty: 1, UnitCent: 1000, TaxBps: 1300}
	tax, _ := l.Tax()
	if tax != 130 {
		t.Fatalf("tax = %d", tax)
	}
}
