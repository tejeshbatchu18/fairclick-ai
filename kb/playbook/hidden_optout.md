PATTERN: hidden_optout
TITLE: Hidden or low-contrast opt-out
SOURCE: FairClick detection playbook (written by the FairClick project, not official text)

# Hidden or low-contrast opt-out

What it looks like: The way to decline or opt out is tiny or hard to see compared with the main action.

DOM signals: Opt-out/decline controls under 12px, below 3:1 contrast, or under 60% of the main button's font size (computed from CSS).

Do not flag (hard negatives): Normal-size opt-outs; small footer links that are not opt-outs (privacy policy); consent-banner controls (handled by consent asymmetry).
