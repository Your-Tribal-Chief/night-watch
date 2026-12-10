"""The keyword table of Rule Language §2, as data.

FEATURES drives both the feature engine (app/features.py) and the LLM prompt.
Each feature row says which event types count, the key shared with the current
event, the window, whether the current event counts, and the value when nothing
counts.
"""

OUT4 = ("TRANSFER", "MFS_CASHOUT", "CARD_TXN", "BILL_PAY")
OUT4_WORDS = "transfers, MFS cash-outs, card payments or bill payments"

# kind: count | distinct | sum | max | last | since
# field: dotted path read for distinct/sum/max/last
# where: extra filter on past events: ("eq", path, value) | ("gte", path, n) | ("lte", path, n)
#        | ("missing_or_null", path)
# include_current: the current event also counts if it qualifies
# none: 0 or None (missing) when nothing counts


def F(name, kind, types, key, window, include_current, none, field=None, where=None, desc=""):
    return {
        "name": name, "kind": kind, "types": tuple(types), "key": key, "window": window,
        "include_current": include_current, "none": none, "field": field, "where": where,
        "desc": desc,
    }


FEATURES = {}


def _add(f):
    FEATURES[f["name"]] = f


_add(F("f.agents_90m", "distinct", ["MFS_CASHOUT"], "account_id", 90, True, 0, field="agent_id",
       desc="Number of different MFS agents (agent_id) among MFS cash-outs of the same account in the 90 minutes "
            "before this event. The current event also counts if it is an MFS cash-out. 0 if none."))
_add(F("f.bills_20m", "count", ["BILL_PAY"], "account_id", 20, False, 0,
       desc="Number of earlier bill payments of the same account in the 20 minutes before this event. "
            "Current event does not count. 0 if none."))
_add(F("f.card_30m", "count", ["CARD_TXN"], "card_id", 30, False, 0,
       desc="Number of earlier card payments of the same card in the 30 minutes before this event. "
            "Current event does not count. 0 if none."))
_add(F("f.card_cnt_5m", "count", ["CARD_TXN"], "card_id", 5, False, 0,
       desc="Number of earlier card payments of the same card in the 5 minutes before this event. "
            "Current event does not count. 0 if none."))
_add(F("f.card_count_10m", "count", ["CARD_TXN"], "card_id", 10, False, 0,
       desc="Number of earlier card payments of the same card in the 10 minutes before this event. "
            "Current event does not count. 0 if none."))
_add(F("f.card_max_120m", "max", ["CARD_TXN"], "card_id", 120, True, None, field="amount",
       desc="Largest amount among card payments of the same card in the 120 minutes before this event. "
            "The current event also counts if it is a card payment. Missing if none."))
_add(F("f.card_max_30m", "max", ["CARD_TXN"], "card_id", 30, False, None, field="amount",
       desc="Largest amount among earlier card payments of the same card in the 30 minutes before this event. "
            "Current event does not count. Missing if none."))
_add(F("f.card_txn_15m", "count", ["CARD_TXN"], "card_id", 15, False, 0,
       desc="Number of earlier card payments of the same card in the 15 minutes before this event. "
            "Current event does not count. 0 if none."))
_add(F("f.cash_count_60m", "count", ["MFS_CASHOUT"], "customer.id", 60, False, 0,
       desc="Number of earlier MFS cash-outs of the same customer in the 60 minutes before this event. "
            "Current event does not count. 0 if none."))
_add(F("f.cash_max_45m", "max", ["MFS_CASHOUT"], "account_id", 45, False, None, field="amount",
       desc="Largest amount among earlier MFS cash-outs of the same account in the 45 minutes before this event. "
            "Current event does not count. Missing if none."))
_add(F("f.cashouts_10m", "count", ["MFS_CASHOUT"], "account_id", 10, False, 0,
       desc="Number of earlier MFS cash-outs of the same account in the 10 minutes before this event. "
            "Current event does not count. 0 if none."))
_add(F("f.cp_senders_30m", "distinct", ["TRANSFER"], "counterparty.account_id", 30, True, 0, field="account_id",
       desc="Number of different sending accounts among transfers to the same payee account in the 30 minutes "
            "before this event. The current event also counts if it is a transfer. 0 if none."))
_add(F("f.cust_amt_60m", "sum", ["TRANSFER", "LOGIN"], "customer.id", 60, False, 0, field="amount",
       desc="Sum of amount over the earlier transfers or logins of the same customer in the 60 minutes before "
            "this event (events without an amount are skipped). Current event does not count. 0 if none."))
_add(F("f.dev_big_60m", "count", ["TRANSFER", "MFS_CASHOUT"], "device_id", 60, False, 0,
       where=("gte", "amount", 10000),
       desc="Number of earlier transfers or MFS cash-outs of the same device whose amount is at least 10000, in "
            "the 60 minutes before this event. Current event does not count. 0 if none."))
_add(F("f.dev_fail_30m", "count", ["LOGIN"], "device_id", 30, False, 0, where=("eq", "success", False),
       desc="Number of earlier failed logins (success false) of the same device in the 30 minutes before this "
            "event. Current event does not count. 0 if none."))
_add(F("f.dev_people_60m", "distinct", ["LOGIN", "TRANSFER"], "device_id", 60, False, 0, field="customer.id",
       desc="Number of different customers among earlier logins or transfers of the same device in the 60 "
            "minutes before this event. Current event does not count. 0 if none."))
_add(F("f.devices_60m", "distinct", ["LOGIN"], "customer.id", 60, False, 0, field="device_id",
       desc="Number of different devices among earlier logins of the same customer in the 60 minutes before this "
            "event. Current event does not count. 0 if none."))
_add(F("f.failed_25m", "count", ["LOGIN"], "customer.id", 25, False, 0, where=("eq", "success", False),
       desc="Number of earlier failed logins of the same customer in the 25 minutes before this event. "
            "Current event does not count. 0 if none."))
for _n in (20, 30, 45, 60):
    _add(F(f"f.failed_logins_{_n}m", "count", ["LOGIN"], "customer.id", _n, False, 0,
           where=("eq", "success", False),
           desc=f"Number of earlier failed logins of the same customer in the {_n} minutes before this event. "
                f"Current event does not count. 0 if none."))
_add(F("f.last_memo", "last", ["TRANSFER"], "account_id", None, False, None, field="memo",
       desc="The memo of the latest earlier transfer of the same account. Missing if none or if it has no memo."))
_add(F("f.last_out_memo", "last", ["TRANSFER", "MFS_CASHOUT"], "account_id", None, False, None, field="memo",
       desc="The memo of the latest earlier transfer or MFS cash-out of the same account. Missing if none or if "
            "it has no memo."))
_add(F("f.last_reset_method", "last", ["PASSWORD_RESET"], "customer.id", None, False, None, field="method",
       desc="The method of the latest earlier password reset of the same customer. Missing if none."))
_add(F("f.mins_since_device_change", "since", ["DEVICE_CHANGE"], "customer.id", None, False, None,
       desc="Whole minutes since the latest earlier device change of the same customer. Missing if none."))
_add(F("f.mins_since_fail", "since", ["LOGIN"], "customer.id", None, False, None, where=("eq", "success", False),
       desc="Whole minutes since the latest earlier failed login of the same customer. Missing if none."))
_add(F("f.mins_since_login", "since", ["LOGIN"], "customer.id", None, False, None, where=("eq", "success", True),
       desc="Whole minutes since the latest earlier successful login of the same customer. Missing if none."))
_add(F("f.mins_since_out", "since", OUT4, "account_id", None, False, None,
       desc=f"Whole minutes since the latest earlier outgoing payment ({OUT4_WORDS}) of the same account. "
            f"Missing if none."))
_add(F("f.mins_since_reset", "since", ["PASSWORD_RESET"], "customer.id", None, False, None,
       desc="Whole minutes since the latest earlier password reset of the same customer. Missing if none."))
_add(F("f.mins_since_sim_swap", "since", ["SIM_SWAP"], "customer.id", None, False, None,
       desc="Whole minutes since the latest earlier SIM swap of the same customer. Missing if none."))
_add(F("f.new_device", "last", ["DEVICE_CHANGE"], "customer.id", None, False, None, field="new_device_id",
       desc="The new device id of the latest earlier device change of the same customer. Missing if none."))
_add(F("f.out_cnt_60m", "count", OUT4, "account_id", 60, False, 0,
       desc=f"Number of earlier outgoing payments ({OUT4_WORDS}) of the same account in the 60 minutes before "
            f"this event. Current event does not count. 0 if none."))
for _n in (10, 15, 20, 25, 30):
    _add(F(f"f.out_count_{_n}m", "count", OUT4, "account_id", _n, False, 0,
           desc=f"Number of earlier outgoing payments ({OUT4_WORDS}) of the same account in the {_n} minutes "
                f"before this event. Current event does not count. 0 if none."))
_add(F("f.out_new_sum_90m", "sum", ["TRANSFER"], "account_id", 90, False, 0, field="amount",
       where=("missing_or_null", "counterparty.first_seen"),
       desc="Sum of amount over earlier transfers of the same account to payees never paid before "
            "(first_seen missing or null) in the 90 minutes before this event. Current event does not count. "
            "0 if none."))
_add(F("f.out_sum_30m_inc", "sum", OUT4, "account_id", 30, True, 0, field="amount",
       desc=f"Sum of amount over outgoing payments ({OUT4_WORDS}) of the same account in the 30 minutes before "
            f"this event. The current event ALSO counts. 0 if none."))
for _n in (15, 30, 60, 90):
    _add(F(f"f.out_sum_{_n}m", "sum", OUT4, "account_id", _n, False, 0, field="amount",
           desc=f"Sum of amount over earlier outgoing payments ({OUT4_WORDS}) of the same account in the {_n} "
                f"minutes before this event. Current event does not count. 0 if none."))
_add(F("f.payers_60m", "distinct", ["TRANSFER"], "counterparty.account_id", 60, False, 0, field="account_id",
       desc="Number of different sending accounts among earlier transfers to the same payee account in the 60 "
            "minutes before this event. Current event does NOT count. 0 if none."))
_add(F("f.senders_15m", "distinct", ["TRANSFER"], "counterparty.account_id", 15, True, 0, field="account_id",
       desc="Number of different sending accounts among transfers to the same payee account in the 15 minutes "
            "before this event. The current event also counts if it is a transfer. 0 if none."))
_add(F("f.senders_to_cp_60m", "distinct", ["TRANSFER"], "counterparty.account_id", 60, True, 0,
       field="account_id",
       desc="Number of different sending accounts among transfers to the same payee account in the 60 minutes "
            "before this event. The current event ALSO counts if it is a transfer. 0 if none."))
_add(F("f.small_card_10m", "count", ["CARD_TXN"], "card_id", 10, False, 0, where=("lte", "amount", 100),
       desc="Number of earlier card payments of the same card whose amount is at most 100, in the 10 minutes "
            "before this event. Current event does not count. 0 if none."))
_add(F("f.tr_max_60m", "max", ["TRANSFER"], "account_id", 60, False, None, field="amount",
       desc="Largest amount among earlier transfers of the same account in the 60 minutes before this event. "
            "Current event does not count. Missing if none."))

BUILTINS = {
    "account.balance": "integer. What the customer could still spend from the account just before this event "
                       "(available balance).",
    "txn.hour": "integer 0-23. The hour a clock in Dhaka showed when the event happened.",
    "txn.geo_is_home": "boolean. Whether the event's geo (place) is exactly the customer's home geo.",
    "txn.amount_pct_of_monthly_avg": "integer. floor(amount x 100 / max(1, avg_monthly_out)): the amount as a "
                                     "percentage of the customer's average monthly outgoing amount.",
    "counterparty.is_new": "boolean. Whether this is a transfer to a payee this customer has never paid before "
                           "(first_seen is null).",
    "counterparty.first_seen_days": "integer. How many days ago (Dhaka calendar) the customer first paid this "
                                    "payee. Missing if never paid.",
    "counterparty.confirmed_fraud": "boolean. Whether the bank's analysts have confirmed this payee as a "
                                    "fraudster.",
    "counterparty.mins_since_beneficiary_add": "integer. Full minutes since this customer last added this payee "
                                               "as a beneficiary. Missing if never.",
}

EVENT_FIELDS = {
    "event.type": "The event type (TRANSFER, MFS_CASHOUT, CARD_TXN, BILL_PAY, ...).",
    "event.amount": "The amount in whole Taka.",
    "event.account_id": "The customer's own account.",
    "event.customer.id": "The customer.",
    "event.customer.segment": "STUDENT, SALARIED, BUSINESS, ELDERLY, EXPAT_FAMILY or GENERAL.",
    "event.customer.age_band": "18-25, 26-35, 36-45, 46-59 or 60+.",
    "event.customer.account_age_days": "Days since the customer's account was opened.",
    "event.customer.last_active_days": "Days since the customer was last active before tonight.",
    "event.customer.avg_monthly_out": "The customer's average monthly outgoing amount in Taka.",
    "event.customer.home_geo": "The customer's usual city or district.",
    "event.geo": "Where this event was made (transfer, MFS cash-out, login).",
    "event.device_id": "The device used (transfer, login, password reset).",
    "event.rail": "The transfer rail: NPSB, BEFTN, RTGS or INTERNAL.",
    "event.memo": "Free text the customer wrote on a transfer or MFS cash-out.",
    "event.counterparty.account_id": "The payee's account (transfer).",
    "event.counterparty.bank": "The payee's bank (transfer).",
    "event.counterparty.name": "The payee's name (transfer).",
    "event.counterparty.first_seen": "The date this customer first paid this payee, or null if never.",
    "event.agent_id": "The MFS agent who paid the cash out.",
    "event.card_id": "The card used (card payment).",
    "event.merchant.id": "The merchant (card payment).",
    "event.merchant.category": "What the merchant sells, e.g. GROCERY (card payment).",
    "event.merchant.country": "The merchant's country, e.g. BD (card payment).",
    "event.entry_mode": "How the card was used: ONLINE or POS.",
    "event.biller_category": "What kind of bill, e.g. ELECTRICITY (bill payment).",
    "event.source": "Who paid the salary.",
    "event.source_country": "Where the remittance came from.",
    "event.success": "Whether the login worked.",
    "event.old_device_id": "The device before the change.",
    "event.new_device_id": "The device after the change.",
    "event.method": "How the password was reset, e.g. SMS_OTP.",
    "event.beneficiary.account_id": "The account saved as a payee.",
    "event.beneficiary.bank": "The saved payee's bank.",
    "event.beneficiary.name": "The saved payee's name.",
    "event.ref_seq": "The seq of the earlier event a verdict is about.",
    "event.verdict": "FRAUD or LEGIT.",
}

# Names whose values go into `facts` when a rule reads them.
GRADED_FACTS = set(BUILTINS) | set(FEATURES)
