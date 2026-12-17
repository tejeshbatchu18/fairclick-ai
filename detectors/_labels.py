"""Working labels for detectors.

These are working names only. In Stage 3 each one is mapped to the exact
pattern name in the official guideline text loaded into kb/guidelines/
(OFFICIAL_NAME stays None until then). Do not fill these in from memory.
"""
from __future__ import annotations

WORKING_LABELS: dict[str, dict[str, str]] = {
    # P0
    "preselected_addon": {"priority": "P0", "title": "Pre-selected add-on",
                          "what": "An optional paid extra or consent box is ticked before the user acts."},
    "false_urgency": {"priority": "P0", "title": "False urgency",
                      "what": "Countdowns or pressure wording without a stated, fixed deadline."},
    "drip_pricing": {"priority": "P0", "title": "Drip pricing",
                     "what": "Fees first appear late in the journey, or the total grows between pages."},
    "confirmshaming": {"priority": "P0", "title": "Confirmshaming",
                       "what": "The decline option uses guilt or shame wording."},
    "basket_sneaking": {"priority": "P0", "title": "Basket sneaking",
                        "what": "Items appear in the cart that the user did not choose."},
    "subscription_trap": {"priority": "P0", "title": "Subscription trap",
                          "what": "Trial converts to paid with buried terms or hard cancellation."},
    # P1
    "fake_scarcity": {"priority": "P1", "title": "Scarcity / social-proof claim",
                      "what": "'Only N left' or 'N people viewing' style claims."},
    "consent_asymmetry": {"priority": "P1", "title": "Consent-banner asymmetry",
                          "what": "Accept is easy and prominent; rejecting is missing or harder."},
    "hidden_optout": {"priority": "P1", "title": "Hidden or low-contrast opt-out",
                      "what": "The opt-out or decline control is tiny or hard to see."},
    "trick_question": {"priority": "P1", "title": "Trick question",
                       "what": "Double negatives or opt-out wording on a checkbox."},
    "forced_account": {"priority": "P1", "title": "Forced account / unnecessary data",
                       "what": "Account creation required with no guest option, or unrelated personal data required."},
    "bait_and_switch": {"priority": "P1", "title": "Bait and switch",
                        "what": "Advertised item or price differs from what reaches the cart."},
    # P2
    "nagging": {"priority": "P2", "title": "Nagging",
                "what": "Repeated or stacked prompts interrupting the task."},
    "disguised_ad": {"priority": "P2", "title": "Disguised ad",
                     "what": "Advertising links or slots without a visible ad label."},
    "countdown_reset": {"priority": "P2", "title": "Countdown reset (re-scan)",
                        "what": "A countdown does not run down between two scans, or its deadline moves."},
}

OFFICIAL_NAME: dict[str, str | None] = {k: None for k in WORKING_LABELS}
"""Filled in Stage 3 from the official guideline text. None = not mapped yet."""
