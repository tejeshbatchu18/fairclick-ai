PATTERN: forced_account
TITLE: Forced account or unnecessary data
SOURCE: FairClick detection playbook (written by the FairClick project, not official text)

# Forced account or unnecessary data

What it looks like: Checkout requires creating an account with no guest option, or asks for personal data not needed for the order.

DOM signals: Checkout-like page with a required password field or 'create an account to continue' and no guest option; required fields for date of birth, gender, ID numbers, income.

Do not flag (hard negatives): Guest checkout offered; sign-in pages that are not checkout; optional personal fields.
