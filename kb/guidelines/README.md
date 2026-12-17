# Official guideline text goes here

This folder must contain **official text only**, copied from the official source.
Nothing in this folder may be written from memory. (This README is not loaded.)

While the folder has no guideline files, FairClick uses placeholder chunks marked
`PENDING - load official text` and shows a warning.

## Accepted formats

1. **One file per pattern** (`.txt` or `.md`), with header lines at the top:

```
SOURCE: <document title, as published>
REFERENCE: <notification number / annexure / clause>
JURISDICTION: IN
VERSION: <date of the notification>
PATTERN: <exact pattern name as written in the official text>
LABEL: <optional: the FairClick working label it matches, e.g. false_urgency>

<the official definition and illustrations, copied exactly>
```

2. **One file with many sections.** Use the same header lines (without `PATTERN:`), then
   mark each pattern with a heading line: `## <exact pattern name>` or `=== <exact pattern name> ===`.
   For a pasted PDF where patterns are numbered (`1. <Name>`), add `SPLIT: numbered`, and
   `SPLIT_AFTER: <text of the line where the list starts>` so earlier numbered clauses
   are kept as one preamble chunk instead of being split.

3. **A PDF** (`.pdf`) of the official notification. Text is extracted with pypdf, then the
   same splitting rules apply. Put a sidecar file `<same name>.meta.txt` next to it with the
   header lines (SOURCE, REFERENCE, SPLIT, SPLIT_AFTER ...).

After adding files run `python -m rag.kb_build` to see how each section maps to FairClick's
working labels. Fix any wrong mapping in `kb/pattern_map.json`.
