"""Rule texts written to the conventions of Rule Language §1.7, with the rule each must compile to."""


def L(fact, op, value=None):
    return {"fact": fact, "op": op, "value": value}


def R(when, decision, reason, freeze=False, stop=False):
    return {"when": when, "then": {"decision": decision, "reason": reason, "freeze": freeze}, "stop": stop}


CASES = [
    ("If the amount is more than 20000 Taka and the customer is aged 60 or more, hold it for the analysts as a "
     "social engineering scam, and keep checking the rest.",
     R({"all": [L("event.amount", "gt", 20000), L("event.customer.age_band", "eq", "60+")]},
       "HOLD", "SOCIAL_ENGINEERING_SCAM")),

    ("Decline it as mule activity and don't check any further rules if the number of different accounts that "
     "sent transfers to the same payee account in the 60 minutes before this one, not counting this one, is 3 "
     "or more.",
     R(L("f.payers_60m", "gte", 3), "DECLINE", "MULE_ACTIVITY", stop=True)),

    ("If the number of different accounts that sent transfers to this payee account in the 60 minutes before "
     "this event, this transfer included, is at least 4, decline it as mule activity, freeze the account, and "
     "don't check any further rules.",
     R(L("f.senders_to_cp_60m", "gte", 4), "DECLINE", "MULE_ACTIVITY", freeze=True, stop=True)),

    ("If the customer has failed to log in 3 or more times in the 15 minutes before this event, hold it for the "
     "analysts as an account takeover, and keep checking the rest.",
     R(L("undefined.failed_logins_15m", "gte", 3), "HOLD", "ACCOUNT_TAKEOVER")),

    ("When the customer's risk score is 80 or more, decline it as an account takeover and keep checking the rest.",
     R(L("undefined.risk_score", "gte", 80), "DECLINE", "ACCOUNT_TAKEOVER")),

    ("If whether the payee is new equals the number 1, decline it as an account takeover, and don't check any "
     "further rules.",
     R(L("counterparty.is_new", "eq", 1), "DECLINE", "ACCOUNT_TAKEOVER", stop=True)),

    ('Approve it with no fraud reason and keep checking the rest if the amount equals the string "7000".',
     R(L("event.amount", "eq", "7000"), "APPROVE", "NONE")),

    ('If the memo contains any of these, ignoring case: "Lottery", "পুরস্কার", "prize money", hold it for the '
     "analysts as a social engineering scam and keep checking the rest.",
     R(L("event.memo", "contains_any", ["Lottery", "পুরস্কার", "prize money"]), "HOLD", "SOCIAL_ENGINEERING_SCAM")),

    ("Hold it for the analysts as mule activity and keep checking the rest when the memo is missing or null.",
     R(L("event.memo", "is_missing"), "HOLD", "MULE_ACTIVITY")),

    ("If the transfer was sent by RTGS and the payee's bank is one of an empty list of values, which is never "
     "true, decline it as mule activity, and keep checking the rest.",
     R({"all": [L("event.rail", "eq", "RTGS"), L("event.counterparty.bank", "in", [])]}, "DECLINE",
       "MULE_ACTIVITY")),

    ("Decline it as card testing and don't check any further rules when it is not the case that either the "
     'merchant\'s country is one of these: "BD" or the card was used at a point of sale.',
     R({"not": {"any": [L("event.merchant.country", "in", ["BD"]), L("event.entry_mode", "eq", "POS")]}},
       "DECLINE", "CARD_TESTING", stop=True)),

    ('If the merchant\'s country is none of these: "BD", and the same card made 3 or more card payments of 100 '
     "Taka or less in the 10 minutes before this one, decline it as card testing, freeze the account, and don't "
     "check any further rules.",
     R({"all": [L("event.merchant.country", "not_in", ["BD"]), L("f.small_card_10m", "gte", 3)]},
       "DECLINE", "CARD_TESTING", freeze=True, stop=True)),

    ("If the customer was last active 365 days ago or more and the amount is at least 200 percent of their "
     "average monthly outgoing amount, hold it for the analysts as a dormant reactivation. Keep checking the rest.",
     R({"all": [L("event.customer.last_active_days", "gte", 365), L("txn.amount_pct_of_monthly_avg", "gte", 200)]},
       "HOLD", "DORMANT_REACTIVATION")),

    ("Hold it for the analysts as an account takeover and keep checking the rest if all of these are true: the "
     "customer changed device 30 minutes ago or less, the payment is not being made from the customer's home "
     "place, and the hour on a clock in Dhaka is less than 5.",
     R({"all": [L("f.mins_since_device_change", "lte", 30), L("txn.geo_is_home", "eq", False),
                L("txn.hour", "lt", 5)]}, "HOLD", "ACCOUNT_TAKEOVER")),

    ("If the customer is elderly, the payee was added as a beneficiary 10 minutes ago or less, and the amount "
     "is no more than 90000 Taka, decline it as a social engineering scam and keep checking the rest.",
     R({"all": [L("event.customer.segment", "eq", "ELDERLY"), L("counterparty.mins_since_beneficiary_add", "lte", 10),
                L("event.amount", "lte", 90000)]}, "DECLINE", "SOCIAL_ENGINEERING_SCAM")),

    ("Decline it as mule activity, freeze the account and don't check any further rules if the bank's analysts "
     "have confirmed this payee as a fraudster.",
     R(L("counterparty.confirmed_fraud", "eq", True), "DECLINE", "MULE_ACTIVITY", freeze=True, stop=True)),

    ("If the account's MFS cash-outs in the 90 minutes before this event, this one included, were paid by 3 or "
     "more different agents, hold it for the analysts as mule activity and keep checking the rest.",
     R(L("f.agents_90m", "gte", 3), "HOLD", "MULE_ACTIVITY")),

    ("If the total amount of outgoing payments (transfers, MFS cash-outs, card payments or bill payments) from "
     "this account in the 30 minutes before this one, including this one, is more than 100000 Taka, decline it "
     "as an account takeover and keep checking the rest.",
     R(L("f.out_sum_30m_inc", "gt", 100000), "DECLINE", "ACCOUNT_TAKEOVER")),

    ("If the total amount of outgoing payments (transfers, MFS cash-outs, card payments or bill payments) from "
     "this account in the 60 minutes before this one is 50000 Taka or more, hold it for the analysts as an "
     "account takeover and keep checking the rest.",
     R(L("f.out_sum_60m", "gte", 50000), "HOLD", "ACCOUNT_TAKEOVER")),

    ("If the number of outgoing payments (transfers, MFS cash-outs, card payments or bill payments) from the "
     "same account in the 45 minutes before this one is 2 or more, hold it as an account takeover for the "
     "analysts and keep checking the rest.",
     R(L("undefined.out_count_45m", "gte", 2), "HOLD", "ACCOUNT_TAKEOVER")),

    ('Approve it with no fraud reason and don\'t check any further rules if the latest password reset of this '
     'customer was done by "CALL_CENTER" and the balance the customer could still spend is something other than '
     "-5.",
     R({"all": [L("f.last_reset_method", "eq", "CALL_CENTER"), L("account.balance", "neq", -5)]},
       "APPROVE", "NONE", stop=True)),

    ("Decline it as an account takeover and keep checking the rest when either both the customer reset their "
     "password 20 minutes ago or less and this device had 2 or more failed logins in the 30 minutes before this "
     "event, or the device was used by 3 or more different customers for logins or transfers in the 60 minutes "
     "before this event.",
     R({"any": [{"all": [L("f.mins_since_reset", "lte", 20), L("f.dev_fail_30m", "gte", 2)]},
                L("f.dev_people_60m", "gte", 3)]}, "DECLINE", "ACCOUNT_TAKEOVER")),

    ("Hold it for the analysts with no fraud reason and keep checking the rest if all of an empty list of "
     "conditions are met, which is always true.",
     R({"all": []}, "HOLD", "NONE")),

    ('If the memo of this account\'s latest earlier transfer contains any of these, ignoring case: "urgent", '
     "and the payee was first paid 2 days ago or less, decline it as a social engineering scam and keep "
     "checking the rest.",
     R({"all": [L("f.last_memo", "contains_any", ["urgent"]), L("counterparty.first_seen_days", "lte", 2)]},
       "DECLINE", "SOCIAL_ENGINEERING_SCAM")),

    ("If it is not the case that the customer logged in successfully 60 minutes ago or less, and the event's "
     "geo is \"Cox's Bazar\", hold it for the analysts as an account takeover and keep checking the rest.",
     R({"all": [{"not": L("f.mins_since_login", "lte", 60)}, L("event.geo", "eq", "Cox's Bazar")]},
       "HOLD", "ACCOUNT_TAKEOVER")),

    ("If the largest card payment of the same card in the 30 minutes before this one is 5000 Taka or more and "
     "the card was used online, decline it as card testing and keep checking the rest.",
     R({"all": [L("f.card_max_30m", "gte", 5000), L("event.entry_mode", "eq", "ONLINE")]},
       "DECLINE", "CARD_TESTING")),
]

CASES2 = [
    ("Hold it for the analysts as mule activity and keep checking the rest. This applies when the number of "
     "different accounts that sent transfers to this payee account in the 30 minutes before this event, this "
     "transfer included, is 2 or more.",
     R(L("f.cp_senders_30m", "gte", 2), "HOLD", "MULE_ACTIVITY")),

    ("If this account made 4 or more outgoing payments (transfers, MFS cash-outs, card payments or bill "
     "payments) in the 60 minutes before this one, decline it as an account takeover and keep checking the rest.",
     R(L("f.out_cnt_60m", "gte", 4), "DECLINE", "ACCOUNT_TAKEOVER")),

    ("If the customer failed to log in at least 1 time in the 25 minutes before this event and the customer "
     "logged in from 2 or more different devices in the 60 minutes before this event, hold it for the analysts "
     "as an account takeover and keep checking the rest.",
     R({"all": [L("f.failed_25m", "gte", 1), L("f.devices_60m", "gte", 2)]}, "HOLD", "ACCOUNT_TAKEOVER")),

    ("Decline it as card testing and don't check any further rules when three things come together: the same "
     "card made 2 or more card payments in the 15 minutes before this one, the same card made 5 or more card "
     "payments in the 10 minutes before this one, and the largest card payment of the same card in the 120 "
     "minutes before this event, this one included, is more than 20000 Taka.",
     R({"all": [L("f.card_txn_15m", "gte", 2), L("f.card_count_10m", "gte", 5), L("f.card_max_120m", "gt", 20000)]},
       "DECLINE", "CARD_TESTING", stop=True)),

    ("If the customer made 2 or more MFS cash-outs in the 60 minutes before this one and the largest MFS "
     "cash-out of this account in the 45 minutes before this one is 25000 Taka or more, decline it as mule "
     "activity, freeze the account and don't check any further rules.",
     R({"all": [L("f.cash_count_60m", "gte", 2), L("f.cash_max_45m", "gte", 25000)]}, "DECLINE", "MULE_ACTIVITY",
       freeze=True, stop=True)),

    ('Approve it with no fraud reason and keep checking the rest if the memo of the account\'s latest earlier '
     'transfer or MFS cash-out is one of these: "rent", "Rent", and the new device from the customer\'s latest '
     'device change is "D-77".',
     R({"all": [L("f.last_out_memo", "in", ["rent", "Rent"]), L("f.new_device", "eq", "D-77")]}, "APPROVE", "NONE")),

    ("If the sum of the amounts of this customer's transfers and logins in the 60 minutes before this one is "
     "100000 Taka or more, or this device made 2 or more transfers or MFS cash-outs of at least 10000 Taka in "
     "the 60 minutes before this one, hold it for the analysts as an account takeover, and keep checking the rest.",
     R({"any": [L("f.cust_amt_60m", "gte", 100000), L("f.dev_big_60m", "gte", 2)]}, "HOLD", "ACCOUNT_TAKEOVER")),

    ("Decline it as a social engineering scam and keep checking the rest if the total amount this account sent "
     "by transfer to payees it had never paid before in the 90 minutes before this one is more than 150000 Taka, "
     "and the account's largest transfer in the 60 minutes before this one is at least 50000 Taka.",
     R({"all": [L("f.out_new_sum_90m", "gt", 150000), L("f.tr_max_60m", "gte", 50000)]}, "DECLINE",
       "SOCIAL_ENGINEERING_SCAM")),

    ("If the account paid 3 or more bills in the 20 minutes before this one, and the total amount of outgoing "
     "payments (transfers, MFS cash-outs, card payments or bill payments) from this account in the 45 minutes "
     "before this one is 30000 Taka or more, decline it as an account takeover and keep checking the rest.",
     R({"all": [L("f.bills_20m", "gte", 3), L("undefined.out_sum_45m", "gte", 30000)]}, "DECLINE",
       "ACCOUNT_TAKEOVER")),

    ("If the minutes since this account's latest outgoing payment (a transfer, MFS cash-out, card payment or bill "
     "payment) is less than 2, and the customer's latest failed login was 5 minutes ago or less, and the event "
     "type is something other than \"BILL_PAY\", hold it for the analysts as an account takeover and keep "
     "checking the rest.",
     R({"all": [L("f.mins_since_out", "lt", 2), L("f.mins_since_fail", "lte", 5), L("event.type", "neq", "BILL_PAY")]},
       "HOLD", "ACCOUNT_TAKEOVER")),
]

CASES3 = [
    ("Decline it as a dormant reactivation and freeze the account. Do this when any one of these holds: the "
     "account was opened 30 days ago or less, the customer was last active 400 days ago or more, or the transfer "
     "rail is one of these: \"RTGS\", \"BEFTN\". Don't check any further rules.",
     R({"any": [L("event.customer.account_age_days", "lte", 30), L("event.customer.last_active_days", "gte", 400),
                L("event.rail", "in", ["RTGS", "BEFTN"])]}, "DECLINE", "DORMANT_REACTIVATION", freeze=True,
       stop=True)),

    ("If whether the payee is new is equal to the number 0, approve it with no fraud reason and keep checking "
     "the rest.",
     R(L("counterparty.is_new", "eq", 0), "APPROVE", "NONE")),

    ("Hold it for the analysts as an account takeover and keep checking the rest if the new device from the "
     "customer's latest device change is missing or null and the customer's segment is none of these: "
     "\"STUDENT\", \"GENERAL\".",
     R({"all": [L("f.new_device", "is_missing"), L("event.customer.segment", "not_in", ["STUDENT", "GENERAL"])]},
       "HOLD", "ACCOUNT_TAKEOVER")),

    ("If the memo contains any of these, ignoring case: \"\", decline it as a social engineering scam and keep "
     "checking the rest.",
     R(L("event.memo", "contains_any", [""]), "DECLINE", "SOCIAL_ENGINEERING_SCAM")),

    ("Approve it with no fraud reason and keep checking the rest if the balance the customer could still spend "
     "before this event is less than -1 or the hour on a Dhaka clock is 23.",
     R({"any": [L("account.balance", "lt", -1), L("txn.hour", "eq", 23)]}, "APPROVE", "NONE")),

    ("If it is not the case that any one of these is true: the merchant's category is \"GROCERY\", or the "
     "merchant is \"M-17\", then hold it for the analysts as card testing and keep checking the rest.",
     R({"not": {"any": [L("event.merchant.category", "eq", "GROCERY"), L("event.merchant.id", "eq", "M-17")]}},
       "HOLD", "CARD_TESTING")),

    ("Decline it as mule activity and keep checking the rest when the incoming remittance came from \"AE\" and "
     "the customer's average monthly outgoing amount is 0.",
     R({"all": [L("event.source_country", "eq", "AE"), L("event.customer.avg_monthly_out", "eq", 0)]},
       "DECLINE", "MULE_ACTIVITY")),

    ("If the payee's name is \"Rakib Traders\" and whether the event's place is the customer's home place is "
     "the string \"false\", hold it for the analysts as mule activity, and keep checking the rest.",
     R({"all": [L("event.counterparty.name", "eq", "Rakib Traders"), L("txn.geo_is_home", "eq", "false")]},
       "HOLD", "MULE_ACTIVITY")),
]
