"""Balances, holds and freezes for one night (Problem Statement §10)."""


class Ledger:
    def __init__(self, accounts):
        self.balance = {a["account_id"]: a["balance"] for a in accounts}
        self.reserved = {a["account_id"]: 0 for a in accounts}
        self.frozen = set()
        # seq -> {"account", "amount", "receiver" (A- account or None), "open"}
        self.holds = {}

    def available(self, acct):
        return self.balance[acct] - self.reserved[acct]

    def credit(self, acct, amount):
        self.balance[acct] += amount

    def debit(self, acct, amount, receiver=None):
        self.balance[acct] -= amount
        if receiver is not None and receiver in self.balance:
            self.balance[receiver] += amount

    def hold(self, seq, acct, amount, receiver=None):
        self.reserved[acct] += amount
        self.holds[seq] = {"account": acct, "amount": amount, "receiver": receiver, "open": True}

    def resolve(self, seq, verdict):
        """Apply a verdict to an open hold. Returns True when money moved."""
        h = self.holds.get(seq)
        if h is None or not h["open"]:
            return False
        h["open"] = False
        self.reserved[h["account"]] -= h["amount"]
        if verdict == "LEGIT":
            self.debit(h["account"], h["amount"], h["receiver"])
        return True
