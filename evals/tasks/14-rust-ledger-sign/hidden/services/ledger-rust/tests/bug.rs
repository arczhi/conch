use meridian_ledger::{Entry, Kind, Ledger};

#[test]
fn adjust_increases_balance() {
    let mut l = Ledger::new();
    l.append(Entry::new("a1", "shift", Kind::Adjust, 500, "cash").unwrap()).unwrap();
    assert_eq!(l.balance(), 500);
}

#[test]
fn adjust_and_charge_together() {
    let mut l = Ledger::new();
    l.append(Entry::new("c1", "o1", Kind::Charge, 1000, "cash").unwrap()).unwrap();
    l.append(Entry::new("a1", "shift", Kind::Adjust, 200, "cash").unwrap()).unwrap();
    assert_eq!(l.balance(), 1200);
}

#[test]
fn refund_still_negative() {
    let mut l = Ledger::new();
    l.append(Entry::new("c1", "o1", Kind::Charge, 1000, "cash").unwrap()).unwrap();
    l.append(Entry::new("r1", "o1", Kind::Refund, 400, "cash").unwrap()).unwrap();
    assert_eq!(l.balance(), 600);
}
