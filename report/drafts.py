"""Fair-wording suggestions and a complaint draft. Templates only; no legal claims."""
from __future__ import annotations

from typing import Any

DISCLAIMER = "Not legal advice. FairClick flags possible dark patterns that need review by a person."

FAIR_WORDING: dict[str, tuple[str, str]] = {
    "preselected_addon": ("Leave this box unticked: \"Add {item}\" (optional).",
                          "Optional extras should be chosen by the shopper, not ticked in advance."),
    "false_urgency": ("Offer ends on [fixed date and time].",
                      "A fixed, stated deadline lets shoppers judge the offer without pressure."),
    "drip_pricing": ("Price includes all fees: [total]. Fees: [list each fee].",
                     "Show every fee from the first price the shopper sees."),
    "confirmshaming": ("No thanks", "A neutral decline treats both choices with respect."),
    "basket_sneaking": ("[Item] (optional) - Add to cart",
                        "Only items the shopper picks should be in the cart."),
    "subscription_trap": ("Free for 30 days, then [price] per [period]. Cancel online anytime in Account settings.",
                          "State renewal terms clearly at normal size and offer cancellation as easy as sign-up."),
    "fake_scarcity": ("[Show stock levels only when they are accurate and current.]",
                      "Stock and activity claims should be true and verifiable."),
    "consent_asymmetry": ("Accept all | Reject all | Manage choices (same size and style)",
                          "Refusing should be as easy and visible as accepting."),
    "hidden_optout": ("No thanks (same size and contrast as the main button)",
                      "Opt-outs should be easy to see and read."),
    "trick_question": ("Email me offers (tick to opt in)", "Use one plain, positive statement per checkbox."),
    "forced_account": ("Continue as guest", "Offer guest checkout and ask only for data needed for the order."),
    "bait_and_switch": ("[Item] at the advertised price [price], or a clear notice before adding a different item.",
                        "The cart should match what was advertised."),
    "nagging": ("[Show one prompt, once; remember the shopper's answer.]",
                "Repeated prompts interrupt the task."),
    "disguised_ad": ("Sponsored · [link text]", "Label ads clearly so they are not mistaken for content."),
    "countdown_reset": ("Offer ends on [fixed date and time].", "A timer should count down to a real deadline."),
}


def fair_wording(finding: dict[str, Any]) -> dict[str, str]:
    """Suggested neutral wording for one finding."""
    text, why = FAIR_WORDING.get(finding.get("pattern", ""), ("[Use clear, neutral wording.]", "Be clear."))
    item = finding.get("page_quote", "this item")[:60]
    return {"candidate_id": finding.get("candidate_id", ""), "pattern": finding.get("pattern", ""),
            "current_text": finding.get("page_quote", ""), "suggested_text": text.replace("{item}", item),
            "why": why, "note": "Suggestion only. " + DISCLAIMER}


def complaint_draft(report: dict[str, Any]) -> str:
    """A polite draft message to the business's customer-care or grievance contact."""
    items = report.get("findings", []) + report.get("unexplained", [])
    lines = [
        "Subject: Request to review possible unfair design on your website",
        "",
        "Dear Grievance Officer / Customer Care team,",
        "",
        f"While using {report.get('source') or 'your website'}, I noticed the following parts of the pages that "
        "may be possible dark patterns. I would be grateful if you could review them.",
        "",
    ]
    for n, f in enumerate(items, start=1):
        lines.append(f"{n}. {f.get('display_name', f.get('pattern'))} (page: {f.get('page_id')}): "
                     f"\"{f.get('page_quote', '')}\"")
    if not items:
        lines.append("(No findings were flagged in this scan.)")
    lines += [
        "",
        "Could you please explain these parts of the page, and correct anything that may mislead customers?",
        "Order or account reference (if any): [your reference]",
        "",
        "Regards,",
        "[Your name]",
        "",
        "Prepared with FairClick AI. These are possible issues that need review, not a legal finding. "
        + DISCLAIMER,
    ]
    return "\n".join(lines)
