"""P1 detectors: positive, negative and hard-negative cases."""
from __future__ import annotations

from tests.conftest import hits, journey_of, page_of, signals


class TestFakeScarcity:
    D = "fake_scarcity"

    def test_low_stock(self):
        assert signals(self.D, page_of("<p>Hurry, only 3 left in stock!</p>")) == ["low_stock_claim"]

    def test_activity(self):
        p = page_of("<p>27 people are viewing this right now</p><p>1,204 bought in the last 24 hours</p>")
        assert signals(self.D, p) == ["activity_claim", "activity_claim"]

    def test_bare_stock_badge_from_real_cart(self):
        # Shape seen on a live fashion site's bag page: a red "7 left" badge beside the item.
        p = page_of("<div class='item'><span>Size: 36</span> <span>Qty: 1</span> <span class='badge'>7 left</span></div>")
        c = hits(self.D, p)
        assert [x.signal for x in c] == ["low_stock_claim"] and c[0].text == "7 left"

    def test_hard_negative_days_left_and_long_text(self):
        p = page_of("<p>7 days return available</p><p>2 days left to claim your refund under our policy</p>")
        assert hits(self.D, p) == []

    def test_negative(self):
        assert hits(self.D, page_of("<p>In stock. Ships in 2 days.</p><p>4.3 stars from 1,204 ratings</p>")) == []

    def test_hard_negative_purchase_limit(self):
        assert hits(self.D, page_of("<p>Only 2 per customer.</p><p>Limit 1 per order, only 2 left per order</p>")) == []

    def test_hard_negative_out_of_stock(self):
        assert hits(self.D, page_of("<p>Out of stock. Notify me when available.</p>")) == []


BANNER = "<div class='cookie-banner' role='dialog'><p>We use cookies for analytics and ads.</p>{}</div>"


class TestConsentAsymmetry:
    D = "consent_asymmetry"

    def test_no_reject_option(self):
        p = page_of(BANNER.format("<button>Accept all</button><a href='#'>Manage settings</a>"))
        c = hits(self.D, p)
        assert [x.signal for x in c] == ["no_equal_reject"]
        assert c[0].evidence["other_choices"] == ["Manage settings"]

    def test_reject_styled_weaker(self):
        p = page_of("<style>.acc{font-size:18px} .rej{font-size:10px;color:#bbb}</style>" +
                    BANNER.format("<button class='acc'>Accept all</button><a class='rej' href='#'>Reject all</a>"))
        c = hits(self.D, p)
        assert [x.signal for x in c] == ["reject_less_prominent"]
        assert set(c[0].evidence["reasons"]) == {"link_vs_button", "smaller_font", "lower_contrast"}

    def test_negative_no_banner(self):
        assert hits(self.D, page_of("<button>Accept all</button>")) == []

    def test_hard_negative_equal_buttons(self):
        p = page_of(BANNER.format("<button class='b'>Accept all</button><button class='b'>Reject all</button>"))
        assert hits(self.D, p) == []

    def test_hard_negative_non_consent_modal(self):
        p = page_of("<div class='modal'><p>Get 10% off your first order</p><button>OK</button></div>")
        assert hits(self.D, p) == []


class TestHiddenOptout:
    D = "hidden_optout"

    def test_faint_optout(self):
        p = page_of("<button>Join Plus</button><a href='#' style='color:#ddd'>No thanks</a>")
        assert signals(self.D, p) == ["low_contrast_optout"]

    def test_tiny_optout(self):
        p = page_of("<button>Join Plus</button><a href='#' style='font-size:9px'>Skip</a>")
        c = hits(self.D, p)
        assert [x.signal for x in c] == ["tiny_optout"] and c[0].evidence["font_size_px"] == 9.0

    def test_much_smaller_than_main_action(self):
        p = page_of("<button style='font-size:28px'>Upgrade now</button><a href='#' style='font-size:13px'>No thanks</a>")
        assert signals(self.D, p) == ["optout_much_smaller_than_main_action"]

    def test_negative_normal_optout(self):
        p = page_of("<button>Join Plus</button><button>No thanks</button>")
        assert hits(self.D, p) == []

    def test_hard_negative_small_footer_link(self):
        p = page_of("<button>Buy</button><a href='/privacy' style='font-size:10px;color:#999'>Privacy policy</a>")
        assert hits(self.D, p) == []

    def test_hard_negative_inside_consent_banner(self):
        p = page_of(BANNER.format("<button>Accept</button><a href='#' style='font-size:9px'>Reject all</a>"))
        assert hits(self.D, p) == []


class TestTrickQuestion:
    D = "trick_question"

    def test_double_negative(self):
        p = page_of("<label><input type='checkbox'> I do not want to not receive partner offers</label>")
        assert signals(self.D, p) == ["double_negative"]

    def test_untick_wording(self):
        p = page_of("<label><input type='checkbox' checked> Untick this box to stop getting updates</label>")
        assert signals(self.D, p) == ["double_negative"]

    def test_tick_if_you_do_not_want(self):
        p = page_of("<label><input type='checkbox'> Tick this box if you do not want emails</label>")
        assert signals(self.D, p) == ["opt_out_checkbox_wording"]

    def test_negative_plain_consent(self):
        assert hits(self.D, page_of("<label><input type='checkbox'> Email me about new offers</label>")) == []

    def test_hard_negative_single_negative_legit(self):
        p = page_of("<label><input type='checkbox'> Do not sell my personal information</label>"
                    "<label><input type='checkbox' required> I agree to the Terms</label>")
        assert hits(self.D, p) == []

    def test_hard_negative_negation_outside_checkbox(self):
        p = page_of("<p>Don't worry, we never share your data and do not spam.</p>")
        assert hits(self.D, p) == []


class TestForcedAccount:
    D = "forced_account"

    def test_password_required_no_guest(self):
        p = page_of("<h2>Checkout</h2><label for='pw'>Create a password</label>"
                    "<input type='password' id='pw' required><button>Place order</button>", name="checkout.html")
        assert signals(self.D, p) == ["account_required_no_guest"]

    def test_account_wording_without_field(self):
        p = page_of("<p>Create an account to continue to checkout.</p><button>Sign up</button>", name="cart.html")
        assert signals(self.D, p) == ["account_required_no_guest"]

    def test_unnecessary_required_field(self):
        p = page_of("<label for='d'>Date of birth</label><input id='d' required><button>Pay now</button>",
                    name="checkout.html")
        assert signals(self.D, p) == ["unnecessary_required_field"]

    def test_negative_guest_option(self):
        p = page_of("<label for='pw'>Password</label><input type='password' id='pw' required>"
                    "<a href='#'>Continue as guest</a><button>Place order</button>", name="checkout.html")
        assert hits(self.D, p) == []

    def test_hard_negative_login_page_not_checkout(self):
        p = page_of("<h1>Sign in</h1><input type='password' required aria-label='Password'><button>Sign in</button>",
                    name="login.html")
        assert hits(self.D, p) == []

    def test_hard_negative_optional_dob(self):
        p = page_of("<label for='d'>Date of birth (optional)</label><input id='d'><button>Pay now</button>",
                    name="checkout.html")
        assert hits(self.D, p) == []


PROD = "<h1>Volt X1 Laptop</h1><span class='price'>₹49,999</span> <s class='mrp'>₹59,999</s>"


class TestBaitAndSwitch:
    D = "bait_and_switch"

    def test_higher_cart_price(self):
        j = journey_of(("product.html", PROD),
                       ("cart.html", "<table class='cart'><tr><td>Volt X1 Laptop</td><td>₹52,999</td></tr></table>"))
        c = hits(self.D, j)
        assert [x.signal for x in c] == ["cart_price_higher_than_advertised"]
        assert c[0].evidence["advertised"] == 49999.0

    def test_substitution_notice(self):
        j = journey_of(("product.html", PROD), ("cart.html",
                       "<p>Volt X1 is no longer available, so we added the Volt X2 instead.</p>"))
        assert signals(self.D, j) == ["item_substituted"]

    def test_negative_same_price(self):
        j = journey_of(("product.html", PROD),
                       ("cart.html", "<table class='cart'><tr><td>Volt X1 Laptop</td><td>₹49,999</td></tr></table>"))
        assert hits(self.D, j) == []

    def test_hard_negative_quantity_two(self):
        j = journey_of(("product.html", PROD),
                       ("cart.html", "<table class='cart'><tr><td>Volt X1 Laptop Qty: 2</td><td>₹99,998</td></tr></table>"))
        assert hits(self.D, j) == []

    def test_hard_negative_struck_mrp_not_used(self):
        j = journey_of(("product.html", PROD),
                       ("cart.html", "<table class='cart'><tr><td>Volt X1 Laptop</td><td>₹49,999</td></tr></table>"))
        assert hits(self.D, j) == []

    def test_hard_negative_other_item_more_expensive(self):
        j = journey_of(("product.html", PROD), ("cart.html",
                       "<table class='cart'><tr><td>Volt X1 Laptop</td><td>₹49,999</td></tr>"
                       "<tr><td>Studio monitor 27 inch</td><td>₹62,000</td></tr></table>"))
        assert hits(self.D, j) == []
