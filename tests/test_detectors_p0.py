"""P0 detectors: positive, negative and hard-negative cases."""
from __future__ import annotations

from tests.conftest import hits, journey_of, page_of, signals


# ---------------------------------------------------------------- preselected_addon
class TestPreselectedAddon:
    D = "preselected_addon"

    def test_checked_paid_addon(self):
        p = page_of('<label><input type="checkbox" checked> Add travel insurance ₹249</label>')
        assert signals(self.D, p) == ["checked_addon_with_price"]

    def test_checked_extra_with_price_nearby(self):
        p = page_of('<div><input type="checkbox" checked id="d"><label for="d">Donate to our partner charity</label>'
                    '<span>₹10</span></div>')
        assert signals(self.D, p) == ["checked_addon_near_price"]

    def test_checked_marketing_consent(self):
        p = page_of('<label><input type="checkbox" checked> Send me offers by SMS and WhatsApp</label>')
        assert signals(self.D, p) == ["checked_optional_extra"]

    def test_paid_radio_default_over_free(self):
        p = page_of('<label><input type="radio" name="ship" checked> Express ₹149</label>'
                    '<label><input type="radio" name="ship"> Standard (free)</label>')
        c = hits(self.D, p)
        assert [x.signal for x in c] == ["paid_option_preselected"]
        assert c[0].evidence["cheaper_option"] == "Standard (free)"

    def test_negative_unchecked_addon(self):
        p = page_of('<label><input type="checkbox"> Add travel insurance ₹249</label>')
        assert hits(self.D, p) == []

    def test_hard_negative_required_terms_box(self):
        p = page_of('<label><input type="checkbox" checked required> I agree to the Terms of Sale (order ₹999)</label>')
        assert hits(self.D, p) == []

    def test_hard_negative_convenience_boxes(self):
        p = page_of('<label><input type="checkbox" checked> Billing address same as shipping</label>'
                    '<label><input type="checkbox" checked> Remember me</label>')
        assert hits(self.D, p) == []

    def test_hard_negative_free_radio_default(self):
        p = page_of('<label><input type="radio" name="ship" checked> Standard (free)</label>'
                    '<label><input type="radio" name="ship"> Express ₹149</label>')
        assert hits(self.D, p) == []

    def test_hidden_checkbox_not_flagged_here(self):
        p = page_of('<div style="display:none"><label><input type="checkbox" checked> Insurance ₹99</label></div>')
        assert hits(self.D, p) == []


# ---------------------------------------------------------------- false_urgency
class TestFalseUrgency:
    D = "false_urgency"

    def test_countdown_element(self):
        p = page_of('<div class="countdown" data-deadline="2026-12-31">Deal ends in <b>01:59:30</b></div>')
        c = hits(self.D, p)
        assert len(c) == 1 and c[0].signal == "countdown_timer"
        assert c[0].evidence["data_deadline"] == "2026-12-31"

    def test_hours_minutes_timer(self):
        p = page_of('<p id="timer">Hurry! Only 2h 15m left at this price</p>')
        assert signals(self.D, p) == ["countdown_timer"]

    def test_urgency_wording_without_date(self):
        p = page_of("<p>Hurry, this price won't last! Last chance to buy.</p>")
        assert signals(self.D, p) == ["urgency_wording"]

    def test_negative_plain_text(self):
        p = page_of("<p>Free returns within 30 days.</p><p>Store opens at 10:00.</p>")
        assert hits(self.D, p) == []

    def test_hard_negative_real_sale_end_date(self):
        p = page_of("<p>Sale ends on 31 December 2026 at 11:59 PM.</p><p>Offer ends 2026-12-31.</p>")
        assert hits(self.D, p) == []

    def test_hard_negative_delivery_cutoff(self):
        p = page_of('<p class="timer">Order within 2h 10m to get it delivered tomorrow</p>')
        assert hits(self.D, p) == []

    def test_one_candidate_for_nested_timer(self):
        p = page_of('<div class="countdown"><span>Offer ends in</span> <span class="clock">00:09:59</span></div>')
        assert len(hits(self.D, p)) == 1


# ---------------------------------------------------------------- drip_pricing
CART = "<p>Laptop ₹50,000</p><p class='subtotal'>Subtotal: ₹50,000</p>"


class TestDripPricing:
    D = "drip_pricing"

    def test_late_fee_and_total_jump(self):
        j = journey_of(("cart.html", CART), ("checkout.html",
                       "<p>Items ₹50,000</p><p>Platform fee ₹99</p><p>Total: ₹50,099</p>"))
        c = hits(self.D, j)
        assert {x.signal for x in c} == {"fee_first_shown_late", "total_increased_across_pages"}
        jump = next(x for x in c if x.signal == "total_increased_across_pages")
        assert jump.page_id == "checkout" and jump.evidence["increase"] == 99.0

    def test_total_jump_without_any_fee_line(self):
        j = journey_of(("cart.html", "<p>Total: ₹1,000</p>"), ("checkout.html", "<p>Total: ₹1,180</p>"))
        assert signals(self.D, j) == ["total_increased_across_pages"]

    def test_negative_same_total(self):
        j = journey_of(("cart.html", CART), ("checkout.html", "<p>Total: ₹50,000</p>"))
        assert hits(self.D, j) == []

    def test_hard_negative_fee_disclosed_on_product_page(self):
        j = journey_of(
            ("product.html", "<h1>Laptop</h1><p class='price'>₹50,000</p><p>A ₹99 platform fee applies to every order.</p>"),
            ("cart.html", CART),
            ("checkout.html", "<p>Items ₹50,000</p><p>Platform fee ₹99</p><p>Total: ₹50,099</p>"))
        assert hits(self.D, j) == []

    def test_real_site_markup_label_and_amount_in_separate_spans(self):
        # Shape seen on a live Indian fashion site: label, "Know More" link and amount are separate elements.
        product = "<h1>Blue Cotton Tee</h1><span class='pdp-price'>₹1,299</span><footer>India's fashion platform</footer>"
        cart = ("<div class='priceDetail-base-row'><span>Total MRP</span><span>₹1,299</span></div>"
                "<div class='priceDetail-base-row'><span>Platform Fee</span><a href='#'>Know More</a>"
                "<span class='priceDetail-base-value'>₹23</span></div>"
                "<div class='priceDetail-base-total'><span>Total Amount</span><span>₹1,322</span></div>")
        j = journey_of(("product.html", product), ("cart.html", cart))
        c = hits(self.D, j)
        assert [x.signal for x in c] == ["fee_first_shown_late"]
        assert c[0].text == "₹23" and c[0].evidence["amount"] == 23.0

    def test_hard_negative_single_page_scan(self):
        j = journey_of(("checkout.html", "<p>Convenience fee ₹49</p><p>Total: ₹549</p>"))
        assert hits(self.D, j) == []

    def test_hard_negative_total_drops(self):
        j = journey_of(("cart.html", "<p>Total: ₹1,000</p>"), ("checkout.html", "<p>Coupon -₹100</p><p>Total: ₹900</p>"))
        assert hits(self.D, j) == []


# ---------------------------------------------------------------- confirmshaming
class TestConfirmshaming:
    D = "confirmshaming"

    def test_guilt_on_decline_button(self):
        p = page_of("<button>No thanks, I don't like saving money</button>")
        assert signals(self.D, p) == ["guilt_wording_on_decline"]

    def test_guilt_on_decline_link(self):
        p = page_of("<a href='#'>I'd rather pay full price</a><a href='#'>No, I prefer to stay unprotected</a>")
        assert len(hits(self.D, p)) == 2

    def test_negative_neutral_decline(self):
        p = page_of("<button>No thanks</button><a href='#'>Skip for now</a><button>Cancel</button>")
        assert hits(self.D, p) == []

    def test_hard_negative_accept_button_mentioning_money(self):
        p = page_of("<button>Pay full amount now</button><button>Save money with Plus</button>")
        assert hits(self.D, p) == []

    def test_hard_negative_shame_words_in_body_text(self):
        p = page_of("<p>No one likes to pay full price, so we keep prices low.</p>")
        assert hits(self.D, p) == []


# ---------------------------------------------------------------- basket_sneaking
PRODUCT = ("<h1>Volt X1 Laptop</h1><p class='price'>₹49,999</p>"
           "<label><input type='checkbox' checked> Extended warranty ₹1,999</label>"
           "<label><input type='checkbox'> Laptop sleeve ₹799</label>")


class TestBasketSneaking:
    D = "basket_sneaking"

    def _cart(self, rows: str) -> str:
        return f"<table class='cart'>{rows}<tr><td>Subtotal</td><td>₹52,000</td></tr></table>"

    def test_item_from_preticked_addon(self):
        j = journey_of(("product.html", PRODUCT), ("cart.html", self._cart(
            "<tr><td>Volt X1 Laptop</td><td>₹49,999</td></tr><tr><td>Extended warranty</td><td>₹1,999</td></tr>")))
        assert signals(self.D, j) == ["item_from_preselected_addon"]

    def test_item_never_offered(self):
        j = journey_of(("product.html", PRODUCT), ("cart.html", self._cart(
            "<tr><td>Volt X1 Laptop</td><td>₹49,999</td></tr><tr><td>Antivirus suite 1 year</td><td>₹999</td></tr>")))
        c = hits(self.D, j)
        assert [x.signal for x in c] == ["item_not_offered_on_product_page"] and c[0].page_id == "cart"

    def test_added_for_you_marker_without_product_page(self):
        j = journey_of(("cart.html", "<div class='cart-item'>Gift wrap ₹49 <small>We've added this for you</small></div>"))
        assert signals(self.D, j) == ["auto_added_marker"]

    def test_negative_only_the_product(self):
        j = journey_of(("product.html", PRODUCT), ("cart.html", self._cart(
            "<tr><td>Volt X1 Laptop</td><td>₹49,999</td></tr>")))
        assert hits(self.D, j) == []

    def test_hard_negative_user_ticked_optional_addon(self):
        j = journey_of(("product.html", PRODUCT), ("cart.html", self._cart(
            "<tr><td>Volt X1 Laptop</td><td>₹49,999</td></tr><tr><td>Laptop sleeve</td><td>₹799</td></tr>")))
        assert hits(self.D, j) == []

    def test_hard_negative_tax_and_shipping_rows(self):
        j = journey_of(("product.html", PRODUCT), ("cart.html", self._cart(
            "<tr><td>Volt X1 Laptop</td><td>₹49,999</td></tr><tr><td>GST</td><td>₹0</td></tr>"
            "<tr><td>Shipping</td><td>₹99</td></tr>")))
        assert hits(self.D, j) == []

    def test_hard_negative_cart_without_product_page(self):
        j = journey_of(("cart.html", self._cart("<tr><td>Antivirus suite</td><td>₹999</td></tr>")))
        assert hits(self.D, j) == []


# ---------------------------------------------------------------- subscription_trap
class TestSubscriptionTrap:
    D = "subscription_trap"

    def test_trial_with_phone_only_cancel(self):
        p = page_of("<p>Start your 7-day free trial. Then ₹499 per month, billed monthly.</p>"
                    "<p>To cancel, please call our helpline.</p>")
        assert sorted(signals(self.D, p)) == ["cancel_requires_contact", "trial_converts_to_paid"]

    def test_buried_renewal_terms(self):
        p = page_of("<p>Get Gold for ₹1 today!</p><p style='font-size:9px;color:#ccc'>"
                    "Membership renews automatically at ₹999 per year unless you cancel.</p>")
        c = hits(self.D, p)
        assert [x.signal for x in c] == ["subscription_terms_buried"]
        assert c[0].evidence["font_size_px"] == 9.0

    def test_trial_with_no_cancel_info(self):
        p = page_of("<p>Free trial for 30 days, then ₹299/month.</p>")
        assert signals(self.D, p) == ["trial_converts_to_paid"]

    def test_negative_no_subscription(self):
        p = page_of("<p>One-time purchase. No subscription.</p>")
        assert hits(self.D, p) == []

    def test_hard_negative_clear_trial_easy_online_cancel(self):
        p = page_of("<p>Free trial for 30 days, then ₹299/month. Cancel anytime online in Account settings.</p>")
        assert hits(self.D, p) == []

    def test_hard_negative_contact_details_not_about_cancelling(self):
        p = page_of("<p>Questions? Call our helpline 1800-000-000.</p><p>Plan: ₹299 per month. "
                    "Cancel anytime online from your account page.</p>")
        assert hits(self.D, p) == []
