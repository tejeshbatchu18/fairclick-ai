PATTERN: false_urgency
TITLE: False urgency
SOURCE: FairClick detection playbook (written by the FairClick project, not official text)

# False urgency

What it looks like: Countdown timers or pressure wording ('hurry', 'ends in', 'last chance') with no fixed, stated deadline.

DOM signals: Elements with countdown/timer class, id or data attribute; text with hh:mm:ss or 'Xh Ym left'; urgency phrases without a calendar date.

Do not flag (hard negatives): A stated calendar end date ('Sale ends 31 December 2026'); delivery cut-off timers ('order within 2h for next-day delivery').
