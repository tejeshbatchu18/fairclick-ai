PATTERN: countdown_reset
TITLE: Countdown reset (re-scan)
SOURCE: FairClick detection playbook (written by the FairClick project, not official text)

# Countdown reset (re-scan)

What it looks like: A countdown that does not run down between two scans, or whose deadline moves.

DOM signals: Two snapshots of the same page: remaining time not reduced by about the elapsed time (tolerance max(5s, 20%)); data-deadline attribute changed.

Do not flag (hard negatives): Timers that run down consistently; small jitter; a single scan.
