PATTERN: consent_asymmetry
TITLE: Consent-banner asymmetry
SOURCE: FairClick detection playbook (written by the FairClick project, not official text)

# Consent-banner asymmetry

What it looks like: Accepting tracking is one prominent click while refusing is missing, hidden behind settings, or styled weaker.

DOM signals: Cookie/consent banner with an Accept control and no Reject control; Reject shown as a small or faint link while Accept is a large button (compare computed font size and contrast).

Do not flag (hard negatives): Banners with Accept and Reject as equal buttons; non-consent promo modals.
