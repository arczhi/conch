//! Ledger.
//!
//! Append-only, never mutated. Amounts are i64 cents. Every reconciliation starts here:
//! balance = sum(charge) - sum(refund) + sum(adjust).

use std::collections::BTreeMap;

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Kind {
    Charge,
    Refund,
    Adjust,
}

impl Kind {
    pub fn parse(text: &str) -> Result<Kind, LedgerError> {
        match text {
            "charge" => Ok(Kind::Charge),
            "refund" => Ok(Kind::Refund),
            "adjust" => Ok(Kind::Adjust),
            other => Err(LedgerError::BadKind(other.to_string())),
        }
    }

    pub fn as_str(&self) -> &'static str {
        match self {
            Kind::Charge => "charge",
            Kind::Refund => "refund",
            Kind::Adjust => "adjust",
        }
    }

    /// Entry direction: money in is positive, money out negative, an adjustment as given (+/-).
    fn sign(&self) -> i64 {
        match self {
            Kind::Charge => 1,
            Kind::Refund => -1,
            Kind::Adjust => 1,
        }
    }
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Entry {
    pub id: String,
    pub order: String,
    pub kind: Kind,
    pub amount: i64, // cents, always non-negative
    pub method: String,
}

impl Entry {
    pub fn new(id: &str, order: &str, kind: Kind, amount: i64, method: &str) -> Result<Entry, LedgerError> {
        if amount < 0 {
            return Err(LedgerError::NegativeAmount(amount));
        }
        if order.is_empty() {
            return Err(LedgerError::EmptyOrder);
        }
        Ok(Entry {
            id: id.to_string(),
            order: order.to_string(),
            kind,
            amount,
            method: method.to_string(),
        })
    }

    pub fn signed(&self) -> i64 {
        self.kind.sign() * self.amount
    }
}

#[derive(Debug, PartialEq, Eq)]
pub enum LedgerError {
    BadKind(String),
    NegativeAmount(i64),
    EmptyOrder,
    DuplicateId(String),
    Overflow,
}

impl std::fmt::Display for LedgerError {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        match self {
            LedgerError::BadKind(k) => write!(f, "unknown kind: {k}"),
            LedgerError::NegativeAmount(a) => write!(f, "negative amount: {a}"),
            LedgerError::EmptyOrder => write!(f, "entry without order id"),
            LedgerError::DuplicateId(id) => write!(f, "duplicate entry id: {id}"),
            LedgerError::Overflow => write!(f, "balance overflow"),
        }
    }
}

#[derive(Debug, Default)]
pub struct Ledger {
    entries: Vec<Entry>,
}

impl Ledger {
    pub fn new() -> Ledger {
        Ledger { entries: Vec::new() }
    }

    pub fn append(&mut self, entry: Entry) -> Result<(), LedgerError> {
        if self.entries.iter().any(|e| e.id == entry.id) {
            return Err(LedgerError::DuplicateId(entry.id));
        }
        self.entries.push(entry);
        Ok(())
    }

    pub fn len(&self) -> usize {
        self.entries.len()
    }

    pub fn is_empty(&self) -> bool {
        self.entries.is_empty()
    }

    pub fn balance(&self) -> i64 {
        self.entries.iter().map(|e| e.signed()).sum()
    }

    /// Accumulate with checked arithmetic; overflow returns an error instead of panicking or
    pub fn balance_checked(&self) -> Result<i64, LedgerError> {
        let mut total: i64 = 0;
        for e in &self.entries {
            total = total.checked_add(e.signed()).ok_or(LedgerError::Overflow)?;
        }
        Ok(total)
    }

    /// Net totals per payment method.
    pub fn by_method(&self) -> BTreeMap<String, i64> {
        let mut out: BTreeMap<String, i64> = BTreeMap::new();
        for e in &self.entries {
            *out.entry(e.method.clone()).or_insert(0) += e.signed();
        }
        out
    }

    /// Net amount of one order.
    pub fn for_order(&self, order: &str) -> i64 {
        self.entries
            .iter()
            .filter(|e| e.order == order)
            .map(|e| e.signed())
            .sum()
    }

    /// Reconcile: the ledger balance must equal the expected amount given from outside.
    pub fn reconcile(&self, expected: i64) -> Reconcile {
        let actual = self.balance();
        Reconcile {
            expected,
            actual,
            delta: actual - expected,
            balanced: actual == expected,
        }
    }

    pub fn entries(&self) -> &[Entry] {
        &self.entries
    }
}

#[derive(Debug, PartialEq, Eq)]
pub struct Reconcile {
    pub expected: i64,
    pub actual: i64,
    pub delta: i64,
    pub balanced: bool,
}

#[cfg(test)]
mod tests {
    use super::*;

    fn ledger() -> Ledger {
        let mut l = Ledger::new();
        l.append(Entry::new("l1", "o1", Kind::Charge, 10000, "cash").unwrap()).unwrap();
        l.append(Entry::new("l2", "o1", Kind::Refund, 2500, "cash").unwrap()).unwrap();
        l
    }

    #[test]
    fn balance_after_refund() {
        assert_eq!(ledger().balance(), 7500);
    }

    #[test]
    fn refund_is_negative() {
        let l = ledger();
        assert_eq!(l.entries()[1].signed(), -2500);
    }

    #[test]
    fn adjust_can_be_positive() {
        let mut l = Ledger::new();
        l.append(Entry::new("a1", "shift", Kind::Adjust, 500, "cash").unwrap()).unwrap();
        assert_eq!(l.balance(), 500);
    }

    #[test]
    fn duplicate_id_rejected() {
        let mut l = ledger();
        let err = l.append(Entry::new("l1", "o2", Kind::Charge, 1, "cash").unwrap());
        assert_eq!(err, Err(LedgerError::DuplicateId("l1".into())));
    }

    #[test]
    fn negative_amount_rejected() {
        assert!(Entry::new("x", "o", Kind::Charge, -1, "cash").is_err());
    }

    #[test]
    fn empty_order_rejected() {
        assert!(Entry::new("x", "", Kind::Charge, 1, "cash").is_err());
    }

    #[test]
    fn by_method_splits() {
        let mut l = ledger();
        l.append(Entry::new("l3", "o2", Kind::Charge, 5000, "card").unwrap()).unwrap();
        let m = l.by_method();
        assert_eq!(m.get("cash"), Some(&7500));
        assert_eq!(m.get("card"), Some(&5000));
    }

    #[test]
    fn for_order_filters() {
        let l = ledger();
        assert_eq!(l.for_order("o1"), 7500);
        assert_eq!(l.for_order("o9"), 0);
    }

    #[test]
    fn reconcile_balanced() {
        let r = ledger().reconcile(7500);
        assert!(r.balanced);
        assert_eq!(r.delta, 0);
    }

    #[test]
    fn reconcile_short() {
        let r = ledger().reconcile(8000);
        assert!(!r.balanced);
        assert_eq!(r.delta, -500);
    }

    #[test]
    fn kind_parse_roundtrip() {
        assert_eq!(Kind::parse("refund"), Ok(Kind::Refund));
        assert!(Kind::parse("nope").is_err());
    }

    #[test]
    fn overflow_reported() {
        let mut l = Ledger::new();
        l.append(Entry::new("a", "o", Kind::Charge, i64::MAX, "cash").unwrap()).unwrap();
        l.append(Entry::new("b", "o", Kind::Charge, 1, "cash").unwrap()).unwrap();
        assert_eq!(l.balance_checked(), Err(LedgerError::Overflow));
    }
}