PATTERN: preselected_addon
TITLE: Pre-selected add-on
SOURCE: FairClick detection playbook (written by the FairClick project, not official text)

# Pre-selected add-on

What it looks like: Ticked checkbox for a paid or optional extra (warranty, insurance, donation, tip, marketing consent) before the user acts; a paid radio option selected by default while a free or cheaper option exists.

DOM signals: input[type=checkbox][checked] whose label or nearby text has a price; radio group where the checked option costs more than another option.

Do not flag (hard negatives): Required consent boxes (terms of sale) that the user must tick anyway; convenience boxes such as 'billing address same as shipping' or 'remember me'; free option selected by default.
