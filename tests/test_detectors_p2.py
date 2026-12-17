"""P2 detectors: positive, negative and hard-negative cases."""
from __future__ import annotations

import pytest

from detectors import run_detectors
from detectors.countdown_reset import remaining_seconds
from scanner.ingest import IngestError, ingest_rescan, rescan_url
from tests.conftest import hits, page_of, signals
from tests.test_ingest import FakeResponse, FakeSession, public_resolver

PROMO = "<div class='modal'><p>Get 10% off: subscribe to our newsletter</p><button>Maybe later</button></div>"
APP = "<div class='popup'><p>Install our app for faster checkout</p><button>Not now</button></div>"
COOKIE = "<div class='cookie-banner'><p>We use cookies.</p><button>Accept</button><button>Reject</button></div>"


class TestNagging:
    D = "nagging"

    def test_multiple_prompts(self):
        c = hits(self.D, page_of(PROMO + APP))
        assert [x.signal for x in c] == ["multiple_prompts"] and c[0].evidence["prompt_count"] == 2

    def test_repeated_prompt(self):
        assert signals(self.D, page_of(PROMO + "<p>content</p>" + PROMO)) == ["repeated_prompt"]

    def test_negative_single_prompt(self):
        assert hits(self.D, page_of(PROMO)) == []

    def test_hard_negative_cookie_banner_plus_one_prompt(self):
        assert hits(self.D, page_of(COOKIE + PROMO)) == []

    def test_hard_negative_nested_banner_counts_once(self):
        html = "<div class='modal'><div class='banner'><p>Subscribe for deals</p></div><button>Maybe later</button></div>"
        assert hits(self.D, page_of(html)) == []


class TestDisguisedAd:
    D = "disguised_ad"

    def test_ad_network_link_unlabelled(self):
        p = page_of("<div><a href='https://adclick.g.doubleclick.net/aclk?x=1'>Best laptop deals today</a></div>")
        assert signals(self.D, p) == ["unlabelled_ad"]

    def test_fake_download_button(self):
        p = page_of("<a class='btn' rel='sponsored' href='https://partner.example/?utm_medium=cpc'>Download now</a>")
        assert signals(self.D, p) == ["ad_styled_as_control"]

    def test_negative_normal_link(self):
        assert hits(self.D, page_of("<a href='/laptops'>All laptops</a>")) == []

    def test_hard_negative_labelled_sponsored(self):
        p = page_of("<div><span>Sponsored</span> <a href='https://adclick.g.doubleclick.net/aclk'>Laptop deals</a></div>")
        assert hits(self.D, p) == []

    def test_hard_negative_sponsor_label_found_on_real_page(self):
        # Found while scanning a live page: sponsor links shown under a visible "Sponsor" label.
        p = page_of("<section><h2>Supported by</h2><div><a class='sponsors__sponsor' "
                    "href='https://x.example/?utm_medium=paid-community'>Error logging</a> Visionary sponsor</div></section>"
                    "<a href='https://y.example/?utm_medium=cpc'>Deals</a>")
        assert [c.text for c in hits(self.D, p)] == ["Deals"]

    def test_hard_negative_words_containing_ad(self):
        p = page_of("<a class='address-link header' href='/address'>Add address</a>")
        assert hits(self.D, p) == []


@pytest.mark.parametrize("text,secs", [
    ("Ends in 01:02:03", 3723), ("2h 15m left", 8100), ("Only 45 mins left", 2700),
    ("Offer ends 31 Dec", None), ("Price ₹1,299", None),
])
def test_remaining_seconds(text, secs):
    assert remaining_seconds(text) == secs


TIMER = '<div class="countdown" data-deadline="{d}">Offer ends in {t}</div>'


class TestCountdownReset:
    D = "countdown_reset"

    def test_timer_reset(self):
        j = ingest_rescan(TIMER.format(d="x", t="00:10:00"), TIMER.format(d="x", t="00:10:00"), 120, name="p.html")
        c = hits(self.D, j)
        assert [x.signal for x in c] == ["countdown_did_not_run_down"]
        assert c[0].evidence["expected_seconds"] == 480.0

    def test_deadline_moved(self):
        j = ingest_rescan(TIMER.format(d="2026-12-17T10:00", t="00:10:00"),
                          TIMER.format(d="2026-12-17T11:00", t="00:08:00"), 120, name="p.html")
        assert signals(self.D, j) == ["deadline_moved"]

    def test_negative_timer_runs_down(self):
        j = ingest_rescan(TIMER.format(d="x", t="00:10:00"), TIMER.format(d="x", t="00:08:01"), 120, name="p.html")
        assert hits(self.D, j) == []

    def test_hard_negative_small_jitter(self):
        j = ingest_rescan(TIMER.format(d="x", t="00:10:00"), TIMER.format(d="x", t="00:09:58"), 4, name="p.html")
        assert hits(self.D, j) == []

    def test_hard_negative_no_rescan(self):
        assert hits(self.D, page_of(TIMER.format(d="x", t="00:10:00"))) == []

    def test_rescan_needs_positive_gap(self):
        with pytest.raises(IngestError):
            ingest_rescan("<p>a</p>", "<p>a</p>", 0)

    def test_rescan_copy_not_double_counted_by_page_detectors(self):
        j = ingest_rescan(TIMER.format(d="x", t="00:10:00"), TIMER.format(d="x", t="00:10:00"), 120, name="p.html")
        result = run_detectors(j)
        urgency = [c for c in result.candidates if c.detector == "false_urgency"]
        assert [c.page_id for c in urgency] == ["p"]

    def test_rescan_url_with_fake_clock(self):
        body = TIMER.format(d="x", t="00:10:00").encode()
        sess = FakeSession({"https://shop.example/deal": FakeResponse(200, body)})
        ticks = iter([0.0, 90.0])
        slept = []
        j = rescan_url("https://shop.example/deal", wait_seconds=90, session=sess, resolver=public_resolver,
                       sleep=slept.append, clock=lambda: next(ticks), respect_robots=False, fetch_css=False)
        assert slept == [90] and j.pages[1].seconds_after == 90.0
        assert signals(self.D, j) == ["countdown_did_not_run_down"]
