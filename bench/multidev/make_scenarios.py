"""Generate bench/multidev/*.json (docs/17 §7.3). Edit here, then run this file.

Every scenario: three developers who own one domain each (billing, notify, core), two
agents each, working in different hours of the day. Items arrive over the first hours;
some are single-domain controls, some turn out to need other domains (the agent finds
out after ``discover_after`` hours). ``writes`` are what a (scripted) agent writes for a
path; a key ``@W1`` is used when item W1 had already merged when the work started,
``#compat`` by the contract child of a split (backward-compatible interface).

Changing a scenario changes the suite digest: results before and after are not comparable.
"""

from __future__ import annotations

import json
from pathlib import Path

HERE = Path(__file__).resolve().parent

DOMAINS = {
    "billing": {"paths": ["app/billing"], "owners": ["dev-a"]},
    "notify": {"paths": ["app/notify"], "owners": ["dev-b"]},
    "core": {"paths": ["app/core"], "owners": ["dev-c"]},
}
DEVELOPERS = {
    "dev-a": {"online": [1, 9], "agents": 2},
    "dev-b": {"online": [9, 17], "agents": 2},
    "dev-c": {"online": [15, 23], "agents": 2},
}
PKG = {
    "app/__init__.py": "", "app/billing/__init__.py": "", "app/notify/__init__.py": "",
    "app/core/__init__.py": "", "tests/__init__.py": "",
}


def hidden(body: str) -> str:
    return "import unittest\n\n\nclass Hidden(unittest.TestCase):\n" + body


def scenario(sid, title, files, items, writes, hidden_tests, interfaces=(), developers=None, coordination=None):
    data = {
        "id": sid, "title": title, "domains": DOMAINS, "interfaces": list(interfaces),
        "developers": developers or DEVELOPERS, "files": {**PKG, **files}, "items": items,
        "writes": writes, "hidden": hidden_tests,
    }
    if coordination:
        data["coordination"] = coordination
    (HERE / f"{sid}.json").write_text(json.dumps(data, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")


# ---------------------------------------------------------------------------
# md01: money moves to integer cents (interface change, a stale new call site, an overlap)
# ---------------------------------------------------------------------------
FMT_FLOAT = 'def fmt(amount):\n    return f"${amount:.2f}"\n'
FMT_CENTS = 'def fmt_cents(cents):\n    return f"${cents // 100}.{cents % 100:02d}"\n'
scenario(
    "md01-cents", "money in integer cents across billing and notify",
    files={
        "app/core/money.py": FMT_FLOAT,
        "app/billing/invoice.py": "from app.core.money import fmt\n\n\ndef invoice_total(lines):\n    return fmt(sum(p * q for p, q in lines))\n",
        "app/billing/tax.py": "def tax(cents, rate):\n    return int(cents * rate)\n",
        "app/notify/receipt.py": "from app.core.money import fmt\n\n\ndef receipt(paid):\n    return f\"paid {fmt(paid)}\"\n",
        "tests/test_billing.py": "import unittest\nfrom app.billing.invoice import invoice_total\n\n\nclass T(unittest.TestCase):\n    def test_total(self):\n        self.assertEqual(invoice_total([(1.5, 2)]), \"$3.00\")\n",
        "tests/test_notify.py": "import unittest\nfrom app.notify.receipt import receipt\n\n\nclass T(unittest.TestCase):\n    def test_receipt(self):\n        self.assertEqual(receipt(1.5), \"paid $1.50\")\n",
    },
    interfaces=["app/core/money.py"],
    items=[
        {"id": "W1", "dev": "dev-a", "title": "invoice totals in integer cents", "at": 0, "hours": 2.5,
         "discover_after": 0.5,
         "scope": ["app/billing/invoice.py", "tests/test_billing.py"],
         "needs": ["app/billing/invoice.py", "tests/test_billing.py", "app/core/money.py",
                   "app/notify/receipt.py", "tests/test_notify.py"],
         "split": [
             {"key": "contract", "paths": ["app/core/money.py"], "contract": True, "variant": "compat", "hours": 0.75},
             {"key": "billing", "paths": ["app/billing/invoice.py", "tests/test_billing.py"], "hours": 1},
             {"key": "notify", "paths": ["app/notify/receipt.py", "tests/test_notify.py"], "hours": 1},
         ]},
        {"id": "W2", "dev": "dev-b", "title": "SMS receipt (same amount unit as receipt)", "at": 1, "hours": 1,
         "scope": ["app/notify/sms.py"]},
        {"id": "W3", "dev": "dev-b", "title": "receipt says 'Paid:'", "at": 2, "hours": 1,
         "scope": ["app/notify/receipt.py", "tests/test_notify.py"]},
        {"id": "W4", "dev": "dev-a", "title": "tax rounds half up", "at": 3, "hours": 1,
         "scope": ["app/billing/tax.py", "tests/test_tax.py"]},
    ],
    writes={
        "W1": {
            "app/core/money.py": {"default": FMT_CENTS, "#compat": FMT_FLOAT + "\n\n" + FMT_CENTS},
            "app/billing/invoice.py": "from app.core.money import fmt_cents\n\n\ndef invoice_total(lines):\n    return fmt_cents(sum(p * q for p, q in lines))\n",
            "tests/test_billing.py": "import unittest\nfrom app.billing.invoice import invoice_total\n\n\nclass T(unittest.TestCase):\n    def test_total(self):\n        self.assertEqual(invoice_total([(150, 2)]), \"$3.00\")\n",
            "app/notify/receipt.py": {
                "default": "from app.core.money import fmt_cents\n\n\ndef receipt(paid_cents):\n    return f\"paid {fmt_cents(paid_cents)}\"\n",
                "@W3": "from app.core.money import fmt_cents\n\n\ndef receipt(paid_cents):\n    return f\"Paid: {fmt_cents(paid_cents)}\"\n",
            },
            "tests/test_notify.py": {
                "default": "import unittest\nfrom app.notify.receipt import receipt\n\n\nclass T(unittest.TestCase):\n    def test_receipt(self):\n        self.assertEqual(receipt(150), \"paid $1.50\")\n",
                "@W3": "import unittest\nfrom app.notify.receipt import receipt\n\n\nclass T(unittest.TestCase):\n    def test_receipt(self):\n        self.assertEqual(receipt(150), \"Paid: $1.50\")\n",
            },
        },
        "W2": {"app/notify/sms.py": {
            "default": "from app.core.money import fmt\n\n\ndef sms_receipt(paid):\n    return \"SMS \" + fmt(paid)\n",
            "@W1": "from app.core.money import fmt_cents\n\n\ndef sms_receipt(paid_cents):\n    return \"SMS \" + fmt_cents(paid_cents)\n",
        }},
        "W3": {
            "app/notify/receipt.py": {
                "default": "from app.core.money import fmt\n\n\ndef receipt(paid):\n    return f\"Paid: {fmt(paid)}\"\n",
                "@W1": "from app.core.money import fmt_cents\n\n\ndef receipt(paid_cents):\n    return f\"Paid: {fmt_cents(paid_cents)}\"\n",
            },
            "tests/test_notify.py": {
                "default": "import unittest\nfrom app.notify.receipt import receipt\n\n\nclass T(unittest.TestCase):\n    def test_receipt(self):\n        self.assertEqual(receipt(1.5), \"Paid: $1.50\")\n",
                "@W1": "import unittest\nfrom app.notify.receipt import receipt\n\n\nclass T(unittest.TestCase):\n    def test_receipt(self):\n        self.assertEqual(receipt(150), \"Paid: $1.50\")\n",
            },
        },
        "W4": {
            "app/billing/tax.py": "def tax(cents, rate):\n    return int(cents * rate + 0.5)\n",
            "tests/test_tax.py": "import unittest\nfrom app.billing.tax import tax\n\n\nclass T(unittest.TestCase):\n    def test_half_up(self):\n        self.assertEqual(tax(5, 0.5), 3)\n",
        },
    },
    hidden_tests={
        "W1": hidden("    def test_cents(self):\n        from app.billing.invoice import invoice_total\n        from app.notify.receipt import receipt\n        self.assertEqual(invoice_total([(150, 2)]), \"$3.00\")\n        self.assertIn(\"$1.50\", receipt(150))\n"),
        "W2": hidden("    def test_sms(self):\n        from app.notify.sms import sms_receipt\n        self.assertEqual(sms_receipt(150), \"SMS $1.50\")\n"),
        "W3": hidden("    def test_wording(self):\n        from app.notify.receipt import receipt\n        self.assertEqual(receipt(150), \"Paid: $1.50\")\n"),
        "W4": hidden("    def test_tax(self):\n        from app.billing.tax import tax\n        self.assertEqual(tax(5, 0.5), 3)\n        self.assertEqual(tax(4, 0.5), 2)\n"),
    },
)

# ---------------------------------------------------------------------------
# md02: rename User.name -> full_name, requested by the owner of the interface
# ---------------------------------------------------------------------------
USER_OLD = "class User:\n    def __init__(self, name, email):\n        self.name = name\n        self.email = email\n"
USER_NEW = "class User:\n    def __init__(self, full_name, email):\n        self.full_name = full_name\n        self.email = email\n"
USER_COMPAT = USER_NEW + "\n    @property\n    def name(self):\n        return self.full_name\n"
scenario(
    "md02-rename", "rename a shared model field",
    files={
        "app/core/models.py": USER_OLD,
        "app/billing/statement.py": "def header(user):\n    return f\"Statement for {user.name}\"\n",
        "app/notify/greet.py": "def greet(user):\n    return f\"Hi {user.name}\"\n",
        "app/notify/digest.py": "def digest(items):\n    return \", \".join(items)\n",
        "tests/test_all.py": "import unittest\nfrom app.core.models import User\nfrom app.billing.statement import header\nfrom app.notify.greet import greet\n\n\nclass T(unittest.TestCase):\n    def test_header(self):\n        self.assertTrue(header(User(\"Ann\", \"a@x\")).startswith(\"Statement for Ann\"))\n\n    def test_greet(self):\n        self.assertEqual(greet(User(\"Ann\", \"a@x\")), \"Hi Ann\")\n",
    },
    interfaces=["app/core/models.py"],
    items=[
        {"id": "W1", "dev": "dev-c", "title": "rename User.name to full_name", "at": 0, "hours": 1.5,
         "discover_after": 0.25, "scope": ["app/core/models.py"],
         "needs": ["app/core/models.py", "app/billing/statement.py", "app/notify/greet.py"],
         "split": [
             {"key": "contract", "paths": ["app/core/models.py"], "contract": True, "variant": "compat", "hours": 0.5},
             {"key": "billing", "paths": ["app/billing/statement.py"], "hours": 0.5},
             {"key": "notify", "paths": ["app/notify/greet.py"], "hours": 0.5},
         ]},
        {"id": "W2", "dev": "dev-a", "title": "statement header shows the email", "at": 1, "hours": 1,
         "scope": ["app/billing/statement.py"]},
        {"id": "W3", "dev": "dev-b", "title": "add farewell(user)", "at": 1.5, "hours": 1, "scope": ["app/notify/farewell.py"]},
        {"id": "W4", "dev": "dev-b", "title": "digest drops empty items", "at": 3, "hours": 0.75, "scope": ["app/notify/digest.py"]},
    ],
    writes={
        "W1": {
            "app/core/models.py": {"default": USER_NEW, "#compat": USER_COMPAT},
            "app/billing/statement.py": {
                "default": "def header(user):\n    return f\"Statement for {user.full_name}\"\n",
                "@W2": "def header(user):\n    return f\"Statement for {user.full_name} <{user.email}>\"\n",
            },
            "app/notify/greet.py": "def greet(user):\n    return f\"Hi {user.full_name}\"\n",
        },
        "W2": {"app/billing/statement.py": {
            "default": "def header(user):\n    return f\"Statement for {user.name} <{user.email}>\"\n",
            "@W1": "def header(user):\n    return f\"Statement for {user.full_name} <{user.email}>\"\n",
        }},
        "W3": {"app/notify/farewell.py": {
            "default": "def farewell(user):\n    return f\"Bye {user.name}\"\n",
            "@W1": "def farewell(user):\n    return f\"Bye {user.full_name}\"\n",
        }},
        "W4": {"app/notify/digest.py": "def digest(items):\n    return \", \".join(i for i in items if i)\n"},
    },
    hidden_tests={
        "W1": hidden("    def test_rename(self):\n        from app.core.models import User\n        from app.billing.statement import header\n        from app.notify.greet import greet\n        u = User(full_name=\"Ann\", email=\"a@x\")\n        self.assertEqual(u.full_name, \"Ann\")\n        self.assertTrue(header(u).startswith(\"Statement for Ann\"))\n        self.assertEqual(greet(u), \"Hi Ann\")\n"),
        "W2": hidden("    def test_email(self):\n        from app.core.models import User\n        from app.billing.statement import header\n        self.assertEqual(header(User(\"Ann\", \"a@x\")), \"Statement for Ann <a@x>\")\n"),
        "W3": hidden("    def test_farewell(self):\n        from app.core.models import User\n        from app.notify.farewell import farewell\n        self.assertEqual(farewell(User(\"Ann\", \"a@x\")), \"Bye Ann\")\n"),
        "W4": hidden("    def test_digest(self):\n        from app.notify.digest import digest\n        self.assertEqual(digest([\"a\", \"\", \"b\"]), \"a, b\")\n"),
    },
)

# ---------------------------------------------------------------------------
# md03: a small helper in somebody else's domain (no interface: the grant path)
# ---------------------------------------------------------------------------
FORMAT_OLD = "def bold(s):\n    return f\"*{s}*\"\n"
ESCAPE = "\n\ndef csv_escape(s):\n    return f'\"{s}\"' if \",\" in s else s\n"
scenario(
    "md03-helper", "a helper that lives in another domain",
    files={
        "app/notify/format.py": FORMAT_OLD,
        "app/billing/export.py": "def export_row(name, cents):\n    return f\"{name},{cents}\"\n",
        "app/core/ids.py": "def next_id(n):\n    return n + 1\n",
        "tests/test_format.py": "import unittest\nfrom app.notify.format import bold\n\n\nclass T(unittest.TestCase):\n    def test_bold(self):\n        self.assertEqual(bold(\"x\"), \"*x*\")\n",
    },
    items=[
        {"id": "W1", "dev": "dev-a", "title": "export escapes commas", "at": 0, "hours": 1, "discover_after": 0.5,
         "scope": ["app/billing/export.py"], "needs": ["app/billing/export.py", "app/notify/format.py"],
         "split": [
             {"key": "notify", "paths": ["app/notify/format.py"], "hours": 0.5},
             {"key": "billing", "paths": ["app/billing/export.py"], "hours": 0.5},
         ]},
        {"id": "W2", "dev": "dev-b", "title": "bold uses double asterisks", "at": 0.5, "hours": 0.75,
         "scope": ["app/notify/format.py", "tests/test_format.py"]},
        {"id": "W3", "dev": "dev-c", "title": "ids start at 100", "at": 2, "hours": 0.5, "scope": ["app/core/ids.py"]},
    ],
    writes={
        "W1": {
            "app/notify/format.py": {"default": FORMAT_OLD + ESCAPE, "@W2": "def bold(s):\n    return f\"**{s}**\"\n" + ESCAPE},
            "app/billing/export.py": "from app.notify.format import csv_escape\n\n\ndef export_row(name, cents):\n    return f\"{csv_escape(name)},{cents}\"\n",
        },
        "W2": {
            "app/notify/format.py": {"default": "def bold(s):\n    return f\"**{s}**\"\n", "@W1": "def bold(s):\n    return f\"**{s}**\"\n" + ESCAPE},
            "tests/test_format.py": "import unittest\nfrom app.notify.format import bold\n\n\nclass T(unittest.TestCase):\n    def test_bold(self):\n        self.assertEqual(bold(\"x\"), \"**x**\")\n",
        },
        "W3": {"app/core/ids.py": "def next_id(n):\n    return max(n + 1, 100)\n"},
    },
    hidden_tests={
        "W1": hidden("    def test_escape(self):\n        from app.billing.export import export_row\n        self.assertEqual(export_row(\"a,b\", 5), '\"a,b\",5')\n        self.assertEqual(export_row(\"ab\", 5), 'ab,5')\n"),
        "W2": hidden("    def test_bold(self):\n        from app.notify.format import bold\n        self.assertEqual(bold(\"x\"), \"**x**\")\n"),
        "W3": hidden("    def test_ids(self):\n        from app.core.ids import next_id\n        self.assertEqual(next_id(1), 100)\n"),
    },
)

# ---------------------------------------------------------------------------
# md04: two developers each reach into the other's domain (different files, same time)
# ---------------------------------------------------------------------------
scenario(
    "md04-mutual", "two cross-domain items into each other's domains",
    files={
        "app/billing/prices.py": "def price_line(cents):\n    return str(cents)\n",
        "app/billing/labels.py": "LABELS = {\"card\": \"Card\"}\n",
        "app/billing/refunds.py": "def refund(cents):\n    return cents\n",
        "app/notify/templates.py": "TEMPLATES = {\"hello\": \"Hello {name}\"}\n",
        "app/notify/channels.py": "def channel_name(kind):\n    return kind\n",
        "app/notify/quiet.py": "def is_quiet(hour):\n    return False\n",
    },
    items=[
        {"id": "W1", "dev": "dev-a", "title": "price lines use a notify template", "at": 0, "hours": 1.5, "discover_after": 0.5,
         "scope": ["app/billing/prices.py"], "needs": ["app/billing/prices.py", "app/notify/templates.py"],
         "split": [{"key": "notify", "paths": ["app/notify/templates.py"], "hours": 0.5},
                   {"key": "billing", "paths": ["app/billing/prices.py"], "hours": 1}]},
        {"id": "W2", "dev": "dev-b", "title": "channel names use billing labels", "at": 0.5, "hours": 1.5, "discover_after": 0.5,
         "scope": ["app/notify/channels.py"], "needs": ["app/notify/channels.py", "app/billing/labels.py"],
         "split": [{"key": "billing", "paths": ["app/billing/labels.py"], "hours": 0.5},
                   {"key": "notify", "paths": ["app/notify/channels.py"], "hours": 1}]},
        {"id": "W3", "dev": "dev-a", "title": "refunds are never negative", "at": 2, "hours": 0.75, "scope": ["app/billing/refunds.py"]},
        {"id": "W4", "dev": "dev-b", "title": "quiet hours 22-7", "at": 2.5, "hours": 0.75, "scope": ["app/notify/quiet.py"]},
    ],
    writes={
        "W1": {
            "app/notify/templates.py": "TEMPLATES = {\"hello\": \"Hello {name}\", \"price\": \"{cents} cents\"}\n",
            "app/billing/prices.py": "from app.notify.templates import TEMPLATES\n\n\ndef price_line(cents):\n    return TEMPLATES[\"price\"].format(cents=cents)\n",
        },
        "W2": {
            "app/billing/labels.py": "LABELS = {\"card\": \"Card\", \"sms\": \"Text message\"}\n",
            "app/notify/channels.py": "from app.billing.labels import LABELS\n\n\ndef channel_name(kind):\n    return LABELS.get(kind, kind)\n",
        },
        "W3": {"app/billing/refunds.py": "def refund(cents):\n    return max(0, cents)\n"},
        "W4": {"app/notify/quiet.py": "def is_quiet(hour):\n    return hour >= 22 or hour < 7\n"},
    },
    hidden_tests={
        "W1": hidden("    def test_price(self):\n        from app.billing.prices import price_line\n        self.assertEqual(price_line(5), \"5 cents\")\n"),
        "W2": hidden("    def test_channel(self):\n        from app.notify.channels import channel_name\n        self.assertEqual(channel_name(\"sms\"), \"Text message\")\n"),
        "W3": hidden("    def test_refund(self):\n        from app.billing.refunds import refund\n        self.assertEqual(refund(-3), 0)\n"),
        "W4": hidden("    def test_quiet(self):\n        from app.notify.quiet import is_quiet\n        self.assertTrue(is_quiet(23))\n        self.assertFalse(is_quiet(12))\n"),
    },
)

# ---------------------------------------------------------------------------
# md05: events become objects; a new hook written against the old style (tests catch it)
# ---------------------------------------------------------------------------
EMIT_OLD = "def emit(name, payload):\n    return {\"name\": name, **payload}\n"
EMIT_NEW = ("from dataclasses import dataclass, field\n\n\n@dataclass\nclass Event:\n    name: str\n    data: dict = field(default_factory=dict)\n\n\n"
            "def emit(name, **data):\n    return Event(name, data)\n")
EMIT_COMPAT = ("from dataclasses import dataclass, field\n\n\n@dataclass\nclass Event:\n    name: str\n    data: dict = field(default_factory=dict)\n\n\n"
               "def emit(name, payload=None, **data):\n    if payload is not None:\n        return {\"name\": name, **payload}\n    return Event(name, data)\n")
scenario(
    "md05-events", "events become objects",
    files={
        "app/core/events.py": EMIT_OLD,
        "app/billing/hooks.py": "from app.core.events import emit\n\n\ndef paid(order_id):\n    return emit(\"paid\", {\"order\": order_id})\n",
        "app/notify/hooks.py": "from app.core.events import emit\n\n\ndef sent(msg_id):\n    return emit(\"sent\", {\"msg\": msg_id})\n",
        "app/notify/retry.py": "def attempts():\n    return 1\n",
        # one test file per domain: a split cannot give one shared test file to two children
        "tests/test_billing_events.py": "import unittest\nfrom app.billing.hooks import paid\n\n\nclass T(unittest.TestCase):\n    def test_paid(self):\n        self.assertEqual(paid(1)[\"order\"], 1)\n",
        "tests/test_notify_events.py": "import unittest\nfrom app.notify.hooks import sent\n\n\nclass T(unittest.TestCase):\n    def test_sent(self):\n        self.assertEqual(sent(2)[\"msg\"], 2)\n",
    },
    interfaces=["app/core/events.py"],
    items=[
        {"id": "W1", "dev": "dev-c", "title": "events are Event objects", "at": 0, "hours": 2, "discover_after": 0.25,
         "scope": ["app/core/events.py"],
         "needs": ["app/core/events.py", "app/billing/hooks.py", "app/notify/hooks.py",
                   "tests/test_billing_events.py", "tests/test_notify_events.py"],
         # if the refund hook (W2) lands first with the old style, the tests point at it: take it on
         "followups": [{"after": "W2", "paths": ["app/billing/refund.py", "tests/test_refund.py"]}],
         "split": [
             {"key": "contract", "paths": ["app/core/events.py"], "contract": True, "variant": "compat", "hours": 0.75},
             {"key": "billing", "paths": ["app/billing/hooks.py", "tests/test_billing_events.py"], "hours": 0.5},
             {"key": "notify", "paths": ["app/notify/hooks.py", "tests/test_notify_events.py"], "hours": 0.75},
         ]},
        {"id": "W2", "dev": "dev-a", "title": "refund hook", "at": 0.5, "hours": 1,
         "scope": ["app/billing/refund.py", "tests/test_refund.py"]},
        {"id": "W3", "dev": "dev-b", "title": "notify retries three times", "at": 2, "hours": 0.5, "scope": ["app/notify/retry.py"]},
    ],
    writes={
        "W1": {
            "app/core/events.py": {"default": EMIT_NEW, "#compat": EMIT_COMPAT},
            "app/billing/hooks.py": "from app.core.events import emit\n\n\ndef paid(order_id):\n    return emit(\"paid\", order=order_id)\n",
            "app/notify/hooks.py": "from app.core.events import emit\n\n\ndef sent(msg_id):\n    return emit(\"sent\", msg=msg_id)\n",
            "tests/test_billing_events.py": "import unittest\nfrom app.billing.hooks import paid\n\n\nclass T(unittest.TestCase):\n    def test_paid(self):\n        self.assertEqual(paid(1).data[\"order\"], 1)\n",
            "app/billing/refund.py": {"@W2": "from app.core.events import emit\n\n\ndef refunded(order_id):\n    return emit(\"refunded\", order=order_id)\n"},
            "tests/test_refund.py": {"@W2": "import unittest\nfrom app.billing.refund import refunded\n\n\nclass T(unittest.TestCase):\n    def test_refund(self):\n        self.assertEqual(refunded(3).data[\"order\"], 3)\n"},
            "tests/test_notify_events.py": "import unittest\nfrom app.notify.hooks import sent\n\n\nclass T(unittest.TestCase):\n    def test_sent(self):\n        self.assertEqual(sent(2).data[\"msg\"], 2)\n",
        },
        "W2": {
            "app/billing/refund.py": {
                "default": "from app.core.events import emit\n\n\ndef refunded(order_id):\n    return emit(\"refunded\", {\"order\": order_id})\n",
                "@W1": "from app.core.events import emit\n\n\ndef refunded(order_id):\n    return emit(\"refunded\", order=order_id)\n",
            },
            "tests/test_refund.py": {
                "default": "import unittest\nfrom app.billing.refund import refunded\n\n\nclass T(unittest.TestCase):\n    def test_refund(self):\n        self.assertEqual(refunded(3)[\"order\"], 3)\n",
                "@W1": "import unittest\nfrom app.billing.refund import refunded\n\n\nclass T(unittest.TestCase):\n    def test_refund(self):\n        self.assertEqual(refunded(3).data[\"order\"], 3)\n",
            },
        },
        "W3": {"app/notify/retry.py": "def attempts():\n    return 3\n"},
    },
    hidden_tests={
        "W1": hidden("    def test_events(self):\n        from app.billing.hooks import paid\n        from app.notify.hooks import sent\n        self.assertEqual(paid(1).name, \"paid\")\n        self.assertEqual(paid(1).data, {\"order\": 1})\n        self.assertEqual(sent(2).data, {\"msg\": 2})\n"),
        "W2": hidden("    def test_refund(self):\n        from app.billing.refund import refunded\n        self.assertEqual(refunded(3).name, \"refunded\")\n        self.assertEqual(refunded(3).data, {\"order\": 3})\n"),
        "W3": hidden("    def test_retry(self):\n        from app.notify.retry import attempts\n        self.assertEqual(attempts(), 3)\n"),
    },
)

# ---------------------------------------------------------------------------
# md06: a wide, additive contract (typed config) with four consumers, two being edited
# ---------------------------------------------------------------------------
CFG_OLD = "VALUES = {\"limit\": \"5\", \"retries\": \"3\", \"batch\": \"10\", \"rate\": \"2\"}\n\n\ndef get(key):\n    return VALUES[key]\n"
CFG_NEW = CFG_OLD + "\n\ndef get_int(key):\n    return int(VALUES[key])\n"
scenario(
    "md06-wide", "an additive contract with many consumers",
    files={
        "app/core/config.py": CFG_OLD,
        "app/billing/limits.py": "from app.core.config import get\n\n\ndef limit():\n    return int(get(\"limit\"))\n",
        "app/billing/retry.py": "from app.core.config import get\n\n\ndef retries():\n    return int(get(\"retries\"))\n",
        "app/notify/batch.py": "from app.core.config import get\n\n\ndef batch_size():\n    return int(get(\"batch\"))\n",
        "app/notify/rate.py": "from app.core.config import get\n\n\ndef rate():\n    return int(get(\"rate\"))\n",
        "app/notify/other.py": "def other():\n    return 0\n",
    },
    interfaces=["app/core/config.py"],
    items=[
        {"id": "W1", "dev": "dev-c", "title": "consumers use typed get_int", "at": 0, "hours": 3, "discover_after": 0.25,
         "scope": ["app/core/config.py"],
         "needs": ["app/core/config.py", "app/billing/limits.py", "app/billing/retry.py", "app/notify/batch.py", "app/notify/rate.py"],
         "split": [
             {"key": "contract", "paths": ["app/core/config.py"], "contract": True, "variant": "compat", "hours": 0.5},
             {"key": "billing", "paths": ["app/billing/limits.py", "app/billing/retry.py"], "hours": 1},
             {"key": "notify", "paths": ["app/notify/batch.py", "app/notify/rate.py"], "hours": 1},
         ]},
        {"id": "W2", "dev": "dev-a", "title": "retries capped at 10", "at": 1, "hours": 1, "scope": ["app/billing/retry.py"]},
        {"id": "W3", "dev": "dev-b", "title": "rate has a floor of 1", "at": 1.5, "hours": 1, "scope": ["app/notify/rate.py"]},
        {"id": "W4", "dev": "dev-b", "title": "other returns 1", "at": 2, "hours": 0.5, "scope": ["app/notify/other.py"]},
    ],
    writes={
        "W1": {
            "app/core/config.py": {"default": CFG_NEW, "#compat": CFG_NEW},
            "app/billing/limits.py": "from app.core.config import get_int\n\n\ndef limit():\n    return get_int(\"limit\")\n",
            "app/billing/retry.py": {"default": "from app.core.config import get_int\n\n\ndef retries():\n    return get_int(\"retries\")\n",
                                     "@W2": "from app.core.config import get_int\n\n\ndef retries():\n    return min(10, get_int(\"retries\"))\n"},
            "app/notify/batch.py": "from app.core.config import get_int\n\n\ndef batch_size():\n    return get_int(\"batch\")\n",
            "app/notify/rate.py": {"default": "from app.core.config import get_int\n\n\ndef rate():\n    return get_int(\"rate\")\n",
                                   "@W3": "from app.core.config import get_int\n\n\ndef rate():\n    return max(1, get_int(\"rate\"))\n"},
        },
        "W2": {"app/billing/retry.py": {"default": "from app.core.config import get\n\n\ndef retries():\n    return min(10, int(get(\"retries\")))\n",
                                        "@W1": "from app.core.config import get_int\n\n\ndef retries():\n    return min(10, get_int(\"retries\"))\n"}},
        "W3": {"app/notify/rate.py": {"default": "from app.core.config import get\n\n\ndef rate():\n    return max(1, int(get(\"rate\")))\n",
                                      "@W1": "from app.core.config import get_int\n\n\ndef rate():\n    return max(1, get_int(\"rate\"))\n"}},
        "W4": {"app/notify/other.py": "def other():\n    return 1\n"},
    },
    hidden_tests={
        "W1": hidden("    def test_typed(self):\n        import inspect\n        from app.billing import limits, retry\n        from app.notify import batch, rate\n        for mod in (limits, retry, batch, rate):\n            self.assertIn(\"get_int\", inspect.getsource(mod))\n        self.assertEqual(limits.limit(), 5)\n        self.assertEqual(batch.batch_size(), 10)\n"),
        "W2": hidden("    def test_cap(self):\n        from app.core import config\n        from app.billing.retry import retries\n        config.VALUES[\"retries\"] = \"50\"\n        self.assertEqual(retries(), 10)\n"),
        "W3": hidden("    def test_floor(self):\n        from app.core import config\n        from app.notify.rate import rate\n        config.VALUES[\"rate\"] = \"0\"\n        self.assertEqual(rate(), 1)\n"),
        "W4": hidden("    def test_other(self):\n        from app.notify.other import other\n        self.assertEqual(other(), 1)\n"),
    },
)

# ---------------------------------------------------------------------------
# md07: only single-domain work (the control: the policies must not slow it down)
# ---------------------------------------------------------------------------
scenario(
    "md07-single", "single-domain work only",
    files={
        "app/billing/a.py": "def a():\n    return 0\n",
        "app/billing/b.py": "def b():\n    return 0\n",
        "app/notify/c.py": "def c():\n    return 0\n",
        "app/core/d.py": "def d():\n    return 0\n",
    },
    items=[
        {"id": "W1", "dev": "dev-a", "title": "a returns 1", "at": 0, "hours": 1, "scope": ["app/billing/a.py"]},
        {"id": "W2", "dev": "dev-a", "title": "b returns 2", "at": 0, "hours": 1.5, "scope": ["app/billing/b.py"]},
        {"id": "W3", "dev": "dev-b", "title": "c returns 3", "at": 0.5, "hours": 1, "scope": ["app/notify/c.py"]},
        {"id": "W4", "dev": "dev-c", "title": "d returns 4", "at": 1, "hours": 1, "scope": ["app/core/d.py"]},
    ],
    writes={
        "W1": {"app/billing/a.py": "def a():\n    return 1\n"},
        "W2": {"app/billing/b.py": "def b():\n    return 2\n"},
        "W3": {"app/notify/c.py": "def c():\n    return 3\n"},
        "W4": {"app/core/d.py": "def d():\n    return 4\n"},
    },
    hidden_tests={
        f"W{n}": hidden(f"    def test_it(self):\n        from app.{dom}.{f} import {f}\n        self.assertEqual({f}(), {n})\n")
        for n, dom, f in ((1, "billing", "a"), (2, "billing", "b"), (3, "notify", "c"), (4, "core", "d"))
    },
)

# ---------------------------------------------------------------------------
# md08: the interface owner is almost never online
# ---------------------------------------------------------------------------
SLUG_OLD = "def slug(s):\n    return s.lower()\n"
SLUG_NEW = "def slug(s, sep=\"-\"):\n    return sep.join(s.lower().split())\n"
scenario(
    "md08-offline-owner", "the interface owner is online two hours a day",
    developers={**DEVELOPERS, "dev-c": {"online": [20, 22], "agents": 2}},
    files={
        "app/core/util.py": SLUG_OLD,
        "app/notify/digest.py": "from app.core.util import slug\n\n\ndef digest_key(title):\n    return slug(title)\n",
        "app/billing/report.py": "from app.core.util import slug\n\n\ndef report_name(title):\n    return slug(title) + \".csv\"\n",
        "app/billing/fees.py": "def fee(cents):\n    return 0\n",
        "tests/test_util.py": "import unittest\nfrom app.notify.digest import digest_key\n\n\nclass T(unittest.TestCase):\n    def test_key(self):\n        self.assertEqual(digest_key(\"Ab\"), \"ab\")\n",
    },
    interfaces=["app/core/util.py"],
    items=[
        {"id": "W1", "dev": "dev-b", "title": "slugs join words with a separator", "at": 0, "hours": 1.5, "discover_after": 0.5,
         "scope": ["app/notify/digest.py"], "needs": ["app/notify/digest.py", "app/core/util.py", "app/billing/report.py"],
         "split": [
             {"key": "contract", "paths": ["app/core/util.py"], "contract": True, "variant": "compat", "hours": 0.5},
             {"key": "notify", "paths": ["app/notify/digest.py"], "hours": 0.5},
             {"key": "billing", "paths": ["app/billing/report.py"], "hours": 0.5},
         ]},
        {"id": "W2", "dev": "dev-a", "title": "report names get a date suffix", "at": 1, "hours": 1, "scope": ["app/billing/report.py"]},
        {"id": "W3", "dev": "dev-a", "title": "fee is 1%", "at": 2, "hours": 0.5, "scope": ["app/billing/fees.py"]},
    ],
    writes={
        "W1": {
            "app/core/util.py": {"default": SLUG_NEW, "#compat": SLUG_NEW},
            "app/notify/digest.py": "from app.core.util import slug\n\n\ndef digest_key(title):\n    return slug(title, sep=\"_\")\n",
            "app/billing/report.py": {"default": "from app.core.util import slug\n\n\ndef report_name(title):\n    return slug(title, sep=\"-\") + \".csv\"\n",
                                      "@W2": "from app.core.util import slug\n\n\ndef report_name(title, day=\"today\"):\n    return slug(title, sep=\"-\") + f\"-{day}.csv\"\n"},
        },
        "W2": {"app/billing/report.py": {"default": "from app.core.util import slug\n\n\ndef report_name(title, day=\"today\"):\n    return slug(title) + f\"-{day}.csv\"\n",
                                         "@W1": "from app.core.util import slug\n\n\ndef report_name(title, day=\"today\"):\n    return slug(title, sep=\"-\") + f\"-{day}.csv\"\n"}},
        "W3": {"app/billing/fees.py": "def fee(cents):\n    return cents // 100\n"},
    },
    hidden_tests={
        "W1": hidden("    def test_sep(self):\n        from app.notify.digest import digest_key\n        from app.billing.report import report_name\n        self.assertEqual(digest_key(\"A b\"), \"a_b\")\n        self.assertTrue(report_name(\"A b\").startswith(\"a-b\"))\n"),
        "W2": hidden("    def test_day(self):\n        from app.billing.report import report_name\n        self.assertTrue(report_name(\"x\", day=\"d1\").endswith(\"-d1.csv\"))\n"),
        "W3": hidden("    def test_fee(self):\n        from app.billing.fees import fee\n        self.assertEqual(fee(500), 5)\n"),
    },
)

if __name__ == "__main__":
    print("\n".join(sorted(p.name for p in HERE.glob("*.json"))))
