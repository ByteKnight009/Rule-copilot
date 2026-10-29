"""rulesim: rule simulator and validator for the Mobileforce Rule Copilot challenge.

    from rulesim import Context, validate_rules
    ctx = Context()                      # loads ../catalog and ../template by default
    errors = validate_rules(my_rules, ctx, existing_names=[r["name"] for r in ctx.existing_rules()])
    outcome = ctx.run(quote, my_rules, replaces=["SomeExistingRule"])
"""
from .engine import Context, compare, simulate, validate_rules  # noqa: F401
