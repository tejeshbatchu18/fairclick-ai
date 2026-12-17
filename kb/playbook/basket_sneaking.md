PATTERN: basket_sneaking
TITLE: Basket sneaking
SOURCE: FairClick detection playbook (written by the FairClick project, not official text)

# Basket sneaking

What it looks like: Items appear in the cart that the user did not choose, for example from a pre-ticked add-on or added automatically.

DOM signals: Cart line items that match a checkbox that was ticked by default on the product page, items not offered on the product page at all, or 'we've added this for you' markers.

Do not flag (hard negatives): The product the user chose; add-ons that were unticked by default and ticked by the user; tax, shipping and fee rows.
