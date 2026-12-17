PATTERN: drip_pricing
TITLE: Drip pricing
SOURCE: FairClick detection playbook (written by the FairClick project, not official text)

# Drip pricing

What it looks like: Fees that first appear late in the journey, or an order total that grows from cart to checkout without the increase being disclosed earlier.

DOM signals: Fee lines (convenience, platform, handling, service, packaging) present on a later page but not mentioned on any earlier page; checkout total higher than cart total.

Do not flag (hard negatives): Fees disclosed on the product or cart page before checkout; totals that drop after a coupon; a single-page scan (no journey to compare).
