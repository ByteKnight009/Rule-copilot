"""rulesim engine: pricing, quote simulation, and rule validation for the Rule Copilot challenge."""
import copy
import csv
import io
import json
import os
from decimal import Decimal, ROUND_HALF_UP

from . import mfel

LABEL_METHOD = {"Per Unit": "unit", "Flat Fee": "flat", "Volume": "volume", "Tiered": "tiered", "Block": "block"}


def money(x):
    return Decimal(str(x)).quantize(Decimal("0.01"), ROUND_HALF_UP)


def fmt_num(x):
    if x is None or x == "":
        return ""
    d = Decimal(str(x))
    if d == d.to_integral():
        return str(int(d))
    return format(d.normalize(), "f")




# ------------------------------------------------------------------ pricing
def line_list_total(entry, qty):
    m, tiers = entry["method"], sorted(entry["tiers"])
    q = Decimal(str(qty))
    if m == "unit":
        total = Decimal(str(tiers[0][1])) * q
    elif m == "flat":
        total = Decimal(str(tiers[0][1]))
    else:
        applicable = [t for t in tiers if Decimal(str(t[0])) <= q] or [tiers[0]]
        if m == "volume":
            total = Decimal(str(applicable[-1][1])) * q
        elif m == "block":
            total = Decimal(str(applicable[-1][1]))
        else:  # tiered (graduated): unit k (1-indexed) priced by tier with start <= k < next start
            total = Decimal(0)
            for i, (s, price) in enumerate(tiers):
                lo = max(Decimal(str(s)), Decimal(1))
                hi = Decimal(str(tiers[i + 1][0])) - 1 if i + 1 < len(tiers) else q
                hi = min(hi, q)
                if hi >= lo:
                    total += (hi - lo + 1) * Decimal(str(price))
    total = total + Decimal(str(entry.get("fixed", 0)))
    total = max(total, Decimal(str(entry["min_price"])))
    return money(total)


class Book:
    def __init__(self, name, rows):
        self.name = name
        self.groups = {}
        for r in rows:
            if r["Tag"] or r["Active"] != "Yes":
                continue
            key = (r["Product Code"], r["Eff. Date"], r["Exp. Date"])
            e = self.groups.setdefault(key, dict(code=r["Product Code"], method=LABEL_METHOD[r["Method"]], tiers=[],
                                                 min_price=float(r["Min. Price"] or 0),
                                                 fixed=float(r["Fixed Price"] or 0),
                                                 eff=r["Eff. Date"], exp=r["Exp. Date"]))
            e["tiers"].append((float(r["Tier Start Qty."] or 0), float(r["Unit Price"])))

    def entry(self, code, as_of):
        for (c, eff, exp), e in self.groups.items():
            if c == code and (not eff or eff <= as_of) and (not exp or as_of <= exp):
                return e
        raise KeyError(f"No active untagged price for {code} in {self.name} on {as_of}")


# ------------------------------------------------------------------ quote simulation
class Cpq:
    def __init__(self, quote, cats):
        self.q, self.cats = quote, cats

    def lines(self, group):
        groups = [group] if group else list(self.q["groups"])
        for g in groups:
            for ln in self.q["groups"].get(g, []):
                yield ln

    def in_cat(self, code, cat):
        c = self.cats.get(code, "")
        return c == cat or c.startswith(cat + "/")

    def call(self, name, a):
        grp = a[1] if len(a) > 1 else None
        if name == "QTY":
            return sum(float(l["quantity"]) for l in self.lines(a[0] if a else None))
        if name == "PROD_IN_CAT":
            return 1 if self.in_cat(a[0], a[1]) else 0
        if name.startswith("PROD_") or name == "HAS_PROD":
            sel = [l for l in self.lines(grp) if l["code"] == a[0]]
        else:
            sel = [l for l in self.lines(grp) if self.in_cat(l["code"], a[0])]
        if name in ("HAS_PROD", "HAS_CAT"):
            return 1 if sel else 0
        if name.endswith("_COUNT"):
            return float(len(sel))
        if name.endswith("_QTY"):
            return sum(float(l["quantity"]) for l in sel)
        field = {"LIST": "listTotal", "SYSTEM": "systemTotal", "NET": "netTotal"}[name.split("_")[1]]
        return sum(float(l.get(field, 0)) for l in sel)


def quote_ctx(q):
    ctx = {}
    for g, lines in q["groups"].items():
        arr = []
        for l in lines:
            arr.append({"cpq_code": l["code"], "cpq_name": l.get("name", ""), "cpq_quantity": float(l["quantity"]),
                        "cpq_list_total_price": float(l.get("listTotal", 0)),
                        "cpq_system_total_price": float(l.get("systemTotal", 0)),
                        "cpq_net_total_price": float(l.get("netTotal", 0)),
                        "cpq_user_discount": float(l.get("userDiscount", 0)),
                        "cpq_user_discount_type": l.get("userDiscountType", "percent")})
        ctx[g] = arr
        ctx[f"{g}_cpq_list_subtotal"] = sum(x["cpq_list_total_price"] for x in arr)
        ctx[f"{g}_cpq_system_subtotal"] = sum(x["cpq_system_total_price"] for x in arr)
        ctx[f"{g}_cpq_net_subtotal"] = sum(x["cpq_net_total_price"] for x in arr)
    return ctx


def eval_qty(v, q, cats):
    if isinstance(v, str) and v.startswith("="):
        return float(mfel.evaluate(v[1:], quote_ctx(q), Cpq(q, cats)))
    return float(v)


def simulate(quote, rules, books, catalog):
    """Run a quote through rules per the simulation contract (spec 04). Returns the outcome dict."""
    q = copy.deepcopy(quote)
    for g in ("hardware", "software", "services"):
        q["groups"].setdefault(g, [])
    cats = {r["Code"]: r["Categories"] for r in catalog}
    names = {r["Code"]: r["Name"] for r in catalog}
    fired, messages, approvals, actions = [], [], [], []
    rs = sorted(rules, key=lambda r: (r["triggerOrder"],))

    def cond(rule, ctx_extra=None):
        ctx = quote_ctx(q)
        if ctx_extra:
            ctx.update(ctx_extra)
        return mfel.truthy(mfel.evaluate(rule["triggerCondition"], ctx, Cpq(q, cats)))

    # 1. configuration
    for r in [r for r in rs if r["triggerType"] == "updateProductGroup"]:
        ap, grp = r["actionParams"], r["actionParams"].get("group")
        hit = cond(r)
        lines = q["groups"][grp]
        present = [l for l in lines if l["code"] == ap["productCode"]]
        at = r["actionType"]
        if at in ("addProduct", "addDeleteProduct") and hit and not present:
            qty = eval_qty(ap.get("quantity", "1"), q, cats)
            lines.append({"code": ap["productCode"], "quantity": qty, "userDiscount": 0, "userDiscountType": "percent"})
            actions.append(f"added {ap['productCode']} x{fmt_num(qty)} to {grp}")
        elif (at == "addDeleteProduct" and not hit and present) or (at == "deleteProduct" and hit and present):
            q["groups"][grp] = [l for l in lines if l["code"] != ap["productCode"]]
            actions.append(f"removed {ap['productCode']} from {grp}")
        elif at == "setQuantity" and hit and present:
            qty = eval_qty(ap["quantity"], q, cats)
            for l in present:
                if float(l["quantity"]) != qty:
                    actions.append(f"set {ap['productCode']} quantity {fmt_num(l['quantity'])} -> {fmt_num(qty)}")
                l["quantity"] = qty
        if hit:
            fired.append(r["name"])
            if r.get("triggerStop"):
                break

    # 2. pricing
    book = books[q["priceBook"]]
    for g, lines in q["groups"].items():
        for l in lines:
            e = book.entry(l["code"], q["asOfDate"])
            l["name"] = names[l["code"]]
            l["listTotal"] = line_list_total(e, l["quantity"])
    for g, lines in q["groups"].items():
        for l in lines:
            l["systemTotal"] = l["listTotal"]
    for r in [r for r in rs if r["triggerType"] == "updatePrice"]:
        for g, lines in q["groups"].items():
            for l in lines:
                line_ctx = {"cpq_code": l["code"], "cpq_quantity": float(l["quantity"]),
                            "cpq_list_total_price": float(l["listTotal"])}
                if cond(r, line_ctx):
                    ap = r["actionParams"]
                    v = Decimal(str(ap["disValue"]))
                    l["systemTotal"] = money(l["systemTotal"] * (1 - v / 100) if ap["disUnit"] == "percent"
                                             else l["systemTotal"] - v)
                    if r["name"] not in fired:
                        fired.append(r["name"])
    for g, lines in q["groups"].items():
        for l in lines:
            d = Decimal(str(l.get("userDiscount", 0)))
            l["netTotal"] = money(l["systemTotal"] * (1 - d / 100) if l.get("userDiscountType", "percent") == "percent"
                                  else l["systemTotal"] - d)

    # 3. approvals, 4. validation
    for r in [r for r in rs if r["triggerType"] == "checkApproval"]:
        if cond(r):
            fired.append(r["name"])
            approvals.append({"approver": r["actionParams"]["approver"], "reason": r["actionParams"]["reason"]})
            if r.get("triggerStop"):
                break
    for r in [r for r in rs if r["triggerType"] == "validate"]:
        if cond(r):
            fired.append(r["name"])
            messages.append({"type": r["actionType"], "message": r["actionParams"]["message"]})
            if r.get("triggerStop"):
                break

    children = {}
    for r in catalog:
        if r["Parent Product Code"]:
            children.setdefault(r["Parent Product Code"], []).append(r)
    out_groups = {}
    for g, lines in q["groups"].items():
        out_groups[g] = []
        for l in lines:
            o = {"code": l["code"], "name": l["name"], "quantity": float(fmt_num(l["quantity"])),
                 "userDiscountPct": float(l.get("userDiscount", 0)),
                 "listTotal": float(l["listTotal"]), "systemTotal": float(l["systemTotal"]),
                 "netTotal": float(l["netTotal"])}
            if l["code"] in children:
                o["components"] = [{"code": c["Code"], "quantity": float(c["Qty Default"]) * float(l["quantity"])}
                                   for c in children[l["code"]]]
            out_groups[g].append(o)
    subtotals = {g: {"list": float(sum(Decimal(str(x["listTotal"])) for x in ls)),
                     "net": float(sum(Decimal(str(x["netTotal"])) for x in ls))} for g, ls in out_groups.items()}
    tot_list = sum(s["list"] for s in subtotals.values())
    tot_net = sum(s["net"] for s in subtotals.values())
    return {
        "quoteId": q["quoteId"],
        "configurationChanges": actions,
        "lines": out_groups,
        "groupSubtotals": subtotals,
        "quoteListTotal": round(tot_list, 2),
        "quoteNetTotal": round(tot_net, 2),
        "messages": messages,
        "blocked": any(m["type"] == "error" for m in messages),
        "approvalsRequired": approvals,
        "rulesFired": fired,
    }




# ------------------------------------------------------------------ loading
KIT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCHEMA_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "schemas")


def read_csv(path):
    with open(path, newline="", encoding="utf-8-sig") as f:
        return list(csv.DictReader(f))


def load_json(path):
    with open(path, encoding="utf-8") as f:
        return json.load(f)


class Context:
    """Catalog, price books, and quote template the rules run against."""

    def __init__(self, catalog_dir=None, template_path=None):
        catalog_dir = catalog_dir or os.path.join(KIT_ROOT, "catalog")
        template_path = template_path or os.path.join(KIT_ROOT, "template", "quote_template.json")
        self.catalog = read_csv(os.path.join(catalog_dir, "products.csv"))
        self.books = {}
        for m in load_json(os.path.join(catalog_dir, "price_books.json")):
            self.books[m["name"]] = Book(m["name"], read_csv(os.path.join(catalog_dir, m["file"])))
        self.template = load_json(template_path)
        self.codes = {r["Code"]: r for r in self.catalog}
        self.categories = set()
        for r in self.catalog:
            parts = r["Categories"].split("/")
            for i in range(1, len(parts) + 1):
                self.categories.add("/".join(parts[:i]))
        self.groups = {g["name"] for g in self.template["productGroups"]}
        self.approvers = set(self.template.get("approverGroups", []))

    def existing_rules(self):
        return self.template["rules"]

    def compose(self, rules, replaces=()):
        """Existing template rules minus the replaced ones, plus the new rules."""
        kept = [r for r in self.existing_rules() if r["name"] not in set(replaces)]
        return kept + list(rules)

    def run(self, quote, rules, replaces=(), include_existing=True):
        allrules = self.compose(rules, replaces) if include_existing else list(rules)
        return simulate(quote, allrules, self.books, self.catalog)


# ------------------------------------------------------------------ validation
VALID_COMBOS = {
    ("Configuration", "validate"): {"error", "warning"},
    ("Configuration", "updateProductGroup"): {"addProduct", "addDeleteProduct", "deleteProduct", "setQuantity"},
    ("Configuration", "pageLoad"): {"restrictProductGroup"},
    ("Pricing", "updatePrice"): {"addDiscount"},
    ("Approval", "checkApproval"): {"needsApproval"},
}
LINE_VARS = {"cpq_code", "cpq_quantity", "cpq_list_total_price"}


def schema_errors(rules):
    """JSON-schema errors for a list of rule objects (requires the jsonschema package)."""
    try:
        import jsonschema
    except ImportError:
        return ["jsonschema is not installed: pip install jsonschema"]
    schema = load_json(os.path.join(SCHEMA_DIR, "rules.schema.json"))
    validator = jsonschema.Draft202012Validator(schema)
    doc = {"quoteTemplate": "x", "productGroups": [{"name": "x", "label": "x"}], "approverGroups": [], "rules": rules}
    return [f"{'/'.join(str(p) for p in e.path)}: {e.message}" for e in validator.iter_errors(doc)]


def validate_rules(rules, ctx, existing_names=()):
    """Schema, MFEL, and reference checks. Returns a list of error strings (empty = valid)."""
    errs = schema_errors(rules)
    names = [r.get("name") for r in rules]
    for n in set(names):
        if names.count(n) > 1:
            errs.append(f"duplicate rule name {n}")
        if n in existing_names:
            errs.append(f"{n}: name already used by an existing template rule (list it in replaces, or rename)")
    group_vars = set()
    for g in ctx.groups:
        group_vars |= {g, f"{g}_cpq_list_subtotal", f"{g}_cpq_system_subtotal", f"{g}_cpq_net_subtotal"}
    for r in rules:
        name = r.get("name", "?")
        combo = (r.get("scope"), r.get("triggerType"))
        if r.get("actionType") not in VALID_COMBOS.get(combo, set()):
            errs.append(f"{name}: actionType {r.get('actionType')} not allowed with scope/trigger {combo}")
        exprs = [("triggerCondition", r.get("triggerCondition", ""))]
        ap = r.get("actionParams", {}) or {}
        q = ap.get("quantity")
        if isinstance(q, str) and q.startswith("="):
            exprs.append(("quantity", q[1:]))
        elif q is not None:
            try:
                float(q)
            except (TypeError, ValueError):
                errs.append(f"{name}: quantity must be a number string or an =formula")
        for label, text in exprs:
            if text.startswith("="):
                errs.append(f"{name}: {label} must not start with '='")
                text = text[1:]
            try:
                tree = mfel.parse(text)
            except mfel.MfelError as e:
                errs.append(f"{name}: {label}: {e}")
                continue
            allowed = group_vars | (LINE_VARS if r.get("triggerType") == "updatePrice" and label == "triggerCondition" else set())
            bad = mfel.free_vars(tree) - allowed
            if bad:
                errs.append(f"{name}: {label}: unknown variable(s) {sorted(bad)}")
            for fn, i, lit in mfel.string_args(tree):
                if (fn == "HAS_PROD" or (fn.startswith("PROD_") and fn != "PROD_IN_CAT")) and i == 0 \
                        and lit not in ctx.codes:
                    errs.append(f"{name}: {label}: unknown product code '{lit}'")
                if ((fn == "HAS_CAT" or fn.startswith("CAT_")) and i == 0) or (fn == "PROD_IN_CAT" and i == 1):
                    if lit not in ctx.categories:
                        errs.append(f"{name}: {label}: unknown category '{lit}'")
                if i == 1 and fn not in ("PROD_IN_CAT",) and (fn.startswith(("PROD_", "CAT_")) or fn in ("HAS_PROD", "HAS_CAT")) \
                        and lit not in ctx.groups:
                    errs.append(f"{name}: {label}: unknown section '{lit}'")
                if fn == "QTY" and i == 0 and lit not in ctx.groups:
                    errs.append(f"{name}: {label}: unknown section '{lit}'")
        if "productCode" in ap:
            p = ctx.codes.get(ap["productCode"])
            if not p:
                errs.append(f"{name}: unknown productCode {ap['productCode']}")
            elif ap.get("product") != p["Name"]:
                errs.append(f"{name}: product must be '{p['Name']}' to match code {ap['productCode']}")
        if "group" in ap and ap["group"] not in ctx.groups:
            errs.append(f"{name}: unknown section {ap['group']}")
        if "category" in ap and ap["category"] not in ctx.categories:
            errs.append(f"{name}: unknown category {ap['category']}")
        if "approver" in ap and ap["approver"] not in ctx.approvers:
            errs.append(f"{name}: unknown approver group {ap['approver']}")
    return errs


# ------------------------------------------------------------------ comparison
def compare(got, expected):
    """Behavioral comparison used by the scorer. Returns {check: bool}."""
    def lineset(o):
        return {g: sorted((l["code"], l["quantity"]) for l in ls) for g, ls in o["lines"].items()}

    def totals(o):
        return {g: sorted((l["code"], l["listTotal"], l["systemTotal"], l["netTotal"]) for l in ls)
                for g, ls in o["lines"].items()}

    def msgs(o):
        return sorted(m["type"] for m in o["messages"])

    return {
        "lines": lineset(got) == lineset(expected),
        "totals": totals(got) == totals(expected),
        "messages": msgs(got) == msgs(expected),
        "blocked": got["blocked"] == expected["blocked"],
        "approvals": sorted(a["approver"] for a in got["approvalsRequired"]) ==
                     sorted(a["approver"] for a in expected["approvalsRequired"]),
    }
