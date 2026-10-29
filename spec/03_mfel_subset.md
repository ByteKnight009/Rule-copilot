# Spec 03: MFEL subset reference

The Mobileforce Expression Language (MFEL) is used throughout the platform for rule conditions, computed fields, and formulas. This challenge uses a subset of it. Every rule condition and every `=`-prefixed formula your system emits must be valid under this spec.

## Where expressions appear

- `triggerCondition` in a rule: a bare expression, for example `PROD_QTY('X-100', 'devices') > 0`.
- Formula values in `actionParams`, such as `quantity`: the expression prefixed with `=`, for example `"=PROD_QTY('X-100', 'devices')"`.

## Values and truthiness

- **Numbers** are double precision: `42`, `0.5`, `50000`. No thousands separators, no currency symbols.
- **Strings** use single or double quotes: `'Hardware/Servers'` or `"Hardware/Servers"`. In single-quoted strings, write a literal quote by doubling it: `'it''s'`.
- There is **no boolean type**. Comparisons and logical operators return `1` or `0`. The empty string, `0`, and `"0"` are falsy; everything else is truthy.
- **Arrays of objects** represent the products in a section (see Variables). Access fields with `.` and elements with `[n]` (zero-based).

## Operators

From lowest to highest precedence:

| Precedence | Operators | Meaning |
| --- | --- | --- |
| 1 | `\|\|` | Logical OR |
| 2 | `&&` | Logical AND |
| 3 | `==` `!=` `===` `!==` `=` | Equality. A single `=` also means equality; prefer `==`. `===`/`!==` also compare types. |
| 4 | `<` `<=` `>` `>=` | Comparison. Numeric when both sides are numbers, otherwise string comparison. |
| 5 | `&` | String concatenation. There is no CONCAT function. |
| 6 | `+` `-` | Addition, subtraction |
| 7 | `*` `/` `%` | Multiplication, division, modulo |
| 8 | `^` | Power (right-associative) |
| 9 | `!` `-` `+` (prefix) | Logical NOT, negation |
| 10 | `.field` `[index]` `f(...)` | Member access, indexing, function call |

Use parentheses whenever precedence could be misread. All binary operators except `^` are left-associative.

## Grammar

```
expr        := or
or          := and ( '||' and )*
and         := equality ( '&&' equality )*
equality    := relational ( ( '==' | '!=' | '===' | '!==' | '=' ) relational )*
relational  := concat ( ( '<' | '<=' | '>' | '>=' ) concat )*
concat      := additive ( '&' additive )*
additive    := multiplicative ( ( '+' | '-' ) multiplicative )*
multiplicative := power ( ( '*' | '/' | '%' ) power )*
power       := unary ( '^' power )?
unary       := ( '!' | '-' | '+' ) unary | postfix
postfix     := primary ( '.' IDENT | '[' expr ']' )*
primary     := NUMBER | STRING | IDENT | IDENT '(' arguments? ')' | '(' expr ')'
arguments   := expr ( ',' expr )*

NUMBER      := digits ( '.' digits )? | '.' digits
STRING      := "'" ( any char except "'" | "''" )* "'" | '"' ( any char except '"' | '\' escape )* '"'
IDENT       := [A-Za-z_][A-Za-z0-9_]*
```

Whitespace, including newlines, is allowed between tokens. Function names are case-insensitive (`has_prod` = `HAS_PROD`); variable names are case-sensitive.

## General functions

| Function | Returns |
| --- | --- |
| `IF(cond, then, else)` | `then` if `cond` is truthy, else `else` |
| `AND(a, b, ...)` / `OR(a, b, ...)` / `NOT(a)` | Logical functions, equivalent to the operators |
| `ABS(n)` | Absolute value |
| `INT(n)` | `n` rounded down to an integer |
| `ROUND(n [, digits])` | `n` rounded to `digits` decimal places (default 0) |
| `MAX(a, b, ...)` / `MIN(a, b, ...)` | Largest / smallest argument |
| `IN(element, array)` | `1` if `element` is in `array` |
| `IS_SET(expr)` | `1` if `expr` has a non-empty value |
| `COUNT(array)` | Number of elements |
| `SUM(array [, field])` | Sum of the elements, or of `field` across an array of objects |
| `THERE_EXISTS(array, x, expr)` | `1` if `expr` is truthy for at least one element bound to the name `x` |
| `FOR_ALL(array, x, expr)` | `1` if `expr` is truthy for every element bound to `x` |

In `THERE_EXISTS` and `FOR_ALL`, the second argument is a new variable name, not an existing variable. Example: `THERE_EXISTS(devices, d, d.cpq_quantity > 10)`.

## CPQ functions

These inspect what is on the quote. `group` is optional; when omitted, the function looks at all sections.

| Function | Returns |
| --- | --- |
| `HAS_PROD(code [, group])` | `1` if any line has this product code |
| `PROD_COUNT(code [, group])` | Number of lines with this product code |
| `PROD_QTY(code [, group])` | Total quantity of this product code |
| `PROD_LIST_TOTAL(code [, group])` | Sum of list totals for this code (before any discounts) |
| `PROD_SYSTEM_TOTAL(code [, group])` | Sum after pricing-rule discounts only |
| `PROD_NET_TOTAL(code [, group])` | Sum after all discounts |
| `HAS_CAT(category [, group])` | `1` if any line's product is in this category |
| `CAT_COUNT(category [, group])` | Number of lines in this category |
| `CAT_QTY(category [, group])` | Total quantity of lines in this category |
| `CAT_LIST_TOTAL` / `CAT_SYSTEM_TOTAL` / `CAT_NET_TOTAL(category [, group])` | Category totals, as for the `PROD_` versions |
| `QTY([group])` | Total quantity of all lines (in one section, or all) |
| `PROD_IN_CAT(code, category)` | `1` if the product with this code is in this category; only works for products on the quote |

**Categories (challenge convention):** a category argument is the category's full path, for example `'Hardware/Networking/Switches'`. A category matches products in that category **and all of its sub-categories**, so `'Hardware/Networking'` includes switches, wireless, and firewalls.

**Bundles:** sub-products (bundle components) are part of their parent's line. They are not separate lines, and CPQ functions do not count them.

Totals functions (`*_LIST_TOTAL`, `*_SYSTEM_TOTAL`, `*_NET_TOTAL`) return `0` in Configuration rules, because prices haven't been calculated yet at that step.

## Variables

| Variable | Available in | Value |
| --- | --- | --- |
| `{group}` (for example `devices`) | All rules | Array of the section's lines. Each element has the line fields below. |
| `{group}_cpq_list_subtotal` | Pricing, Approval, Validation | Sum of the section's line list totals |
| `{group}_cpq_system_subtotal` | Approval, Validation | Sum after pricing-rule discounts |
| `{group}_cpq_net_subtotal` | Approval, Validation | Sum after all discounts |
| `cpq_code`, `cpq_quantity`, `cpq_list_total_price` | `updatePrice` rules only | Fields of the line currently being evaluated |

Each line in a `{group}` array has these fields: `cpq_code`, `cpq_name`, `cpq_quantity`, `cpq_list_total_price`, `cpq_system_total_price`, `cpq_net_total_price`, `cpq_user_discount`, and `cpq_user_discount_type` (`"percent"` or `"amount"`).

In Pricing rules, every section's list subtotal is already known when the rules run, because list totals depend only on the price book. System and net subtotals are not final until pricing completes.

Any other identifier is invalid. Referencing an undefined variable is a validation error, not a value of `0`.

## Examples

Valid:

```
HAS_PROD('PRN-X', 'devices') && !HAS_PROD('TNR-X', 'devices')
CAT_QTY('Equipment/Printers', 'devices') > 2 * PROD_QTY('SVC-PRN', 'services')
PROD_IN_CAT(cpq_code, 'Services') && devices_cpq_list_subtotal >= 10000
THERE_EXISTS(devices, d, d.cpq_user_discount_type == 'percent' && d.cpq_user_discount > 20)
(devices_cpq_net_subtotal + plans_cpq_net_subtotal) > 100000
```

Invalid:

| Expression | Problem |
| --- | --- |
| `=HAS_PROD('PRN-X')` | Conditions have no leading `=` (only `actionParams` formulas do) |
| `PROD_QTY(PRN-X) > 0` | Product code must be a quoted string |
| `devices_total > 1,000` | Unknown variable; thousands separator |
| `CONCAT('a', 'b')` | No such function; use `'a' & 'b'` |
| `HAS_PROD('PRN-X', 'devices', 2)` | Too many arguments |
| `THERE_EXISTS(devices, d.cpq_code == 'X')` | Missing the variable-name argument |
| `CAT_QTY('Printers')` | Category must be the full path from the top of the tree |
