"""Formats the catalog, price book, and quote template into a structured LLM reference context."""
import json
from rulesim import Context


def build_prompt_context(ctx: Context) -> str:
    book_name = list(ctx.books.keys())[0]
    book = ctx.books[book_name]

    prod_lines = ["CODE | NAME | CATEGORY | HAS_PRICE | MIN_QTY | STEP_QTY | PARENT_CODE"]
    for r in ctx.catalog:
        code = r["Code"]
        has_price = "Yes" if any(c == code for (c, _, _) in book.groups.keys()) else "No"
        prod_lines.append(
            f"{code} | {r['Name']} | {r['Categories']} | {has_price} | "
            f"{r.get('Qty Min', 1)} | {r.get('Qty Step', 1)} | {r.get('Parent Product Code', '')}"
        )

    template_info = {
        "quoteTemplate": ctx.template["quoteTemplate"],
        "defaultPriceBook": book_name,
        "productGroups": [g["name"] for g in ctx.template["productGroups"]],
        "approverGroups": ctx.template.get("approverGroups", []),
        "validCategories": sorted(ctx.categories),
        "existingRules": ctx.existing_rules(),
    }

    return (
        "=== QUOTE TEMPLATE & 7 EXISTING RULES ===\n"
        f"{json.dumps(template_info, indent=2)}\n\n"
        "=== PRODUCT CATALOG (57 Products) ===\n"
        + "\n".join(prod_lines)
    )