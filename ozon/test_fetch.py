"""Offline tests for ozon/fetch.py: the exit screen settings, the deadlines and the identity slots.

    python -m pytest ozon/test_fetch.py -q
"""
import itertools
import json
import os
import sys
import threading
import time
from urllib.parse import quote

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import config  # noqa: E402
from ozon import fetch  # noqa: E402


class _Session:
    seen = []

    def __init__(self, impersonate=None):
        _Session.seen.append(impersonate)
        self.proxies = None

    def get(self, url, headers=None, timeout=None):
        class R:
            status_code, text = 200, '{"ok": true}'
        return R()

    def close(self):
        pass


def test_the_screen_and_the_replays_use_the_pinned_profile(monkeypatch):
    # curl_cffi 0.17's "chrome" (chrome152) got Ozon's hard block on every
    # screened port (2026-11-29); chrome150 got the clearable challenge
    assert fetch.IMPERSONATE == config.OZON_IMPERSONATE and fetch.IMPERSONATE != "chrome"
    from curl_cffi import requests as curl_requests
    monkeypatch.setattr(curl_requests, "Session", _Session)
    _Session.seen.clear()
    assert fetch._screen("http://user__cr.us:pw@proxy.example:10001") == "open"
    assert _Session.seen == [config.OZON_IMPERSONATE]


def test_the_exit_is_us_residential():
    # datacenter ports screened 3 of 15 as the clearable challenge, US residential 7 of 15 (2026-11-29)
    assert config.OZON_EXIT == "us" and config.OZON_EXIT_SCREEN >= 20


# ---- Ozon as measured (2026-12-01): the fake site of every test below ---------------------------

PAGE = json.dumps({"layout": [], "widgetStates": {}, "pageInfo": {"pageType": "pdp"}})
REFUSED = (403, "<html>blocked</html>")
TOKEN_LIFE = 300


class Site:
    """A token opens connections for TOKEN_LIFE seconds; one opened before that keeps serving; one whose
    first request is a product page is refused for good. `rules`: callables (conn, url) -> answer or None."""

    def __init__(self):
        self.now, self.mints, self.conns, self.rules, self.mint_gate = 0.0, [], [], [], None

    def connection(self, impersonate=None, use_thread_local_curl=True):
        assert use_thread_local_curl is False      # a handle per thread would be a new, cold connection
        conn = Conn(self)
        self.conns.append(conn)
        return conn

    def mint(self, replay_proxy=None):
        if self.mint_gate is not None:
            self.mint_gate.wait(10)
        self.mints.append(self.now)
        return {"ident": {"born": self.now}, "proxy": replay_proxy or f"http://u:p@gw:{len(self.mints)}",
                "cookie": f"t={self.now}"}

    @property
    def products(self):
        return [c for c in self.conns for url in c.urls if "product" in url]


class Conn:
    def __init__(self, site):
        self.site, self.urls, self.state, self.closed, self.proxies, self.busy = site, [], None, False, None, False

    def close(self):
        self.closed = True

    def get(self, url, headers=None, timeout=None):
        assert not self.closed and not self.busy   # one borrower at a time
        self.busy = True
        try:
            self.urls.append(url)
            for rule in self.site.rules:
                answer = rule(self, url)
                if answer is not None:
                    return answer
            if self.state is None:
                young = self.site.now - headers["born"] < TOKEN_LIFE
                self.state = "cold" if quote("/product/", safe="") in url or not young else "warm"
            return reply(*(REFUSED if self.state == "cold" else (200, PAGE)))
        finally:
            self.busy = False


def reply(status, text):
    class R:
        status_code = status
    R.text = text
    return R()


def is_product(url):
    return quote("/product/", safe="") in url


@pytest.fixture
def site(monkeypatch):
    fetch._reset_for_tests()
    s, real = Site(), time.monotonic
    from curl_cffi import requests as curl_requests
    monkeypatch.setattr(curl_requests, "Session", s.connection)
    monkeypatch.setattr(fetch, "_mint", s.mint)
    monkeypatch.setattr(fetch, "_headers", lambda entry, content_type=None: dict(born=entry["ident"]["born"]))
    monkeypatch.setattr(fetch.browser_client, "invalidate", lambda *a, **kw: None)
    monkeypatch.setattr(fetch.time, "monotonic", lambda: real() + s.now)
    monkeypatch.setattr(config, "OZON_IDENTITIES", 1)
    monkeypatch.setattr(config, "MAX_RETRIES", 3)
    monkeypatch.setattr(config, "RETRY_BACKOFF", 0)
    yield s
    s.rules.clear()
    fetch._reset_for_tests()


def settle():
    """Waits for the mint threads (a mint opens its spare connections on one)."""
    for _ in range(400):
        if not fetch._minting and not any(t.name == "ozon-mint" for t in threading.enumerate()):
            return
        time.sleep(0.01)
    raise AssertionError("a mint did not end")


# ---- warm connections ---------------------------------------------------------------------------

def test_a_product_is_never_the_first_request_of_a_connection(site):
    fetch.fetch_product("3215946988")
    settle()
    assert site.conns and all(not is_product(c.urls[0]) for c in site.conns)
    assert len(site.mints) == 1


def test_both_layout_pages_ride_one_connection(site, monkeypatch):
    real = fetch._once

    def once(*a, **kw):
        answer = real(*a, **kw)                                    # after a page another connection is given back
        other = fetch._open(fetch._slots[0])
        other.warm = True
        fetch._give_back(other)
        return answer
    monkeypatch.setattr(fetch, "_once", once)
    fetch.fetch_product("3215946988")
    assert len(set(map(id, site.products))) == 1 and len(site.products) == 2


def test_threads_share_the_kept_connections(site):
    fetch.fetch_product("1")
    settle()
    opened = len(site.conns)
    for _ in range(6):
        t = threading.Thread(target=fetch.fetch_product, args=("2",))
        t.start(), t.join()
    assert len(site.conns) == opened               # a new thread used to open a connection of its own


def test_concurrent_calls_never_share_a_connection(site):
    fetch.fetch_search("socks")
    site.rules.append(lambda conn, url: time.sleep(0.01))          # Conn.get asserts one borrower
    errors = []

    def call():
        try:
            fetch.fetch_product("3")
        except BaseException as e:
            errors.append(e)
    threads = [threading.Thread(target=call) for _ in range(24)]
    [t.start() for t in threads], [t.join() for t in threads]
    assert not errors and len(site.mints) == 1
    assert not fetch._lent and len(fetch._idle) == sum(not c.closed for c in site.conns)     # none leaked


# ---- the token's end ----------------------------------------------------------------------------

def test_kept_connections_serve_past_the_tokens_end_without_a_mint(site, monkeypatch):
    monkeypatch.setattr(fetch, "KEEP_CONNS", 0)
    fetch.fetch_product("1")
    settle()
    site.now = TOKEN_LIFE + 60
    for sku in "23456":
        fetch.fetch_product(sku)
    assert len(site.mints) == 1 and not any(c.state == "cold" for c in site.conns)


def test_few_kept_connections_on_an_old_token_start_a_mint_the_call_does_not_wait_for(site, monkeypatch):
    monkeypatch.setattr(fetch, "KEEP_CONNS", 50)
    fetch.fetch_product("1")
    settle()
    site.now, site.mint_gate = TOKEN_LIFE + 60, threading.Event()
    t0 = time.perf_counter()
    fetch.fetch_product("2")
    assert time.perf_counter() - t0 < 1 and fetch._minting
    site.mint_gate.set()
    settle()
    assert len(site.mints) == 2


def test_no_connection_is_opened_on_an_old_token(site):
    fetch.fetch_search("socks")
    settle()
    site.now = fetch.TOKEN_SECONDS + 1
    with fetch._cond:
        for conn in list(fetch._idle):
            conn.close()
        fetch._idle.clear()
    fetch.fetch_product("1")
    assert len(site.mints) == 2 and not any(c.state == "cold" for c in site.conns)


def test_a_long_run_of_calls_never_meets_the_tokens_end(site):
    """The stuck server: details failed for good 300 s after the mint while searches answered."""
    for step in range(60):
        site.now = step * 30.0                                     # half an hour of traffic
        fetch.fetch_search("socks")
        fetch.fetch_product("3215946988")
        settle()
    assert len(site.mints) <= 8


def test_a_refused_product_is_answered_by_another_connection(site):
    fetch.fetch_product("1")
    settle()
    bad = []

    def rule(conn, url):
        if is_product(url) and (not bad or bad[0] is conn):
            bad[:] = [conn]
            return reply(*REFUSED)
    site.rules.append(rule)
    fetch.fetch_product("2")
    assert bad[0].closed and len(site.mints) == 1


def test_searches_do_not_keep_a_token_that_products_are_refused_on(site):
    fetch.fetch_search("socks")
    settle()
    dead = site.mints[0]
    site.now = 1.0
    site.rules.append(lambda conn, url: reply(*REFUSED) if is_product(url)
                      and len(site.mints) == 1 else None)
    for _ in range(2):
        try:
            fetch.fetch_product("1")
        except fetch.OzonBlocked:
            pass
        fetch.fetch_search("socks")
        settle()
    fetch.fetch_product("1")
    assert len(site.mints) == 2 and dead == 0.0


def test_products_refused_on_every_identity_do_not_burn_the_mint_budget(site, monkeypatch):
    monkeypatch.setattr(fetch, "DROP_PAUSE", 10 ** 6)
    site.rules.append(lambda conn, url: reply(*REFUSED) if is_product(url) else None)
    fetch.fetch_search("socks")
    for _ in range(6):
        site.now += 35                                             # past REPLACE_PAUSE, the token young
        with pytest.raises(fetch.OzonBlocked):
            fetch.fetch_product("1")
        settle()
    assert len(site.mints) <= 2
    fetch.fetch_search("socks")


def test_a_token_refused_on_a_new_connection_is_dropped(site, monkeypatch):
    monkeypatch.setattr(fetch, "_pick_exit", lambda: "http://u:p@gw:other")
    monkeypatch.setattr(fetch, "MINT_PAUSE", 0)
    site.rules.append(lambda conn, url: reply(*REFUSED) if len(site.mints) == 1 else None)
    fetch.fetch_search("socks")
    assert len(site.mints) == 2


# ---- exits --------------------------------------------------------------------------------------

def timing_out(after=0.0):
    def rule(conn, url):
        raise TimeoutError("slow exit")
    return rule


def test_calls_with_a_second_left_do_not_kill_a_new_identity(site):
    """Seen 2026-12-01 17:58:59: an identity dropped 1 s after its mint, by the calls that had waited for it."""
    fetch.fetch_search("socks")
    settle()
    entry = fetch._slots[0]
    for _ in range(10):
        site.now += 2                                              # apart, so only their short timeouts spare it
        fetch._failed(entry, 1.2)
    assert fetch._slots[0] is entry


def test_a_warm_up_cut_short_by_the_deadline_does_not_count_against_the_exit(site):
    """A product call with 3 s left gives its warm-up 3 s: that timeout was counted as a full one."""
    fetch.fetch_search("socks")
    settle()
    entry = fetch._slots[0]
    site.rules.append(timing_out())
    product = fetch.entrypoint_url("/product/1/")
    conn = fetch._open(entry)
    with fetch.answer_within(fetch.COUNTED_TIMEOUT - 2), pytest.raises(fetch.OzonUpstreamError):
        fetch._send(conn, "GET", product, None, None, True)
    conn.close()
    assert entry["timeouts"] == []
    conn = fetch._open(entry)
    with pytest.raises(fetch.OzonUpstreamError):
        fetch._send(conn, "GET", product, None, None, True)        # a warm-up with its whole time does count
    conn.close()
    assert len(entry["timeouts"]) == 1


def test_one_slow_moment_under_load_does_not_kill_an_identity(site):
    fetch.fetch_search("socks")
    settle()
    entry = fetch._slots[0]
    for _ in range(8):
        fetch._failed(entry, 7)                                    # eight calls time out together
    assert fetch._slots[0] is entry


def test_a_dead_exit_is_dropped(site):
    fetch.fetch_search("socks")
    settle()
    entry = fetch._slots[0]
    for _ in range(fetch.DEAD_FAILURES):
        site.now += 2
        fetch._failed(entry, 7)
    assert 0 not in fetch._slots and not any(c.entry is entry for c in fetch._idle)


def test_an_answer_clears_the_exits_timeouts(site):
    fetch.fetch_search("socks")
    settle()
    entry = fetch._slots[0]
    for _ in range(6):
        site.now += 2
        fetch._failed(entry, 7)
        fetch.fetch_search("socks")
    assert fetch._slots[0] is entry


def test_a_slow_exit_is_retired_only_while_another_identity_is_ready(site, monkeypatch):
    monkeypatch.setattr(fetch, "SLOW_SECONDS", -1)                 # every answer is slow
    for _ in range(6):
        fetch.fetch_search("socks")
    settle()
    assert len(site.mints) == 1                                    # the only identity is kept


def test_the_connection_of_a_failed_request_is_closed(site):
    fetch.fetch_search("socks")
    settle()
    failed = []

    def rule(conn, url):
        if not failed:
            failed.append(conn)
            raise TimeoutError("reset")
    site.rules.append(rule)
    fetch.fetch_product("1")
    assert failed[0].closed and not fetch._lent


def test_a_call_out_of_time_leaves_the_kept_connections_open(site):
    """Its request is never sent, yet the connection was closed as a failed one, and as a kept connection's
    quick failure costs no attempt the call went on through every other kept one."""
    fetch.fetch_search("socks")
    settle()
    kept = len(fetch._idle)
    assert kept == fetch.SPARE_CONNS
    with fetch.answer_within(fetch.MIN_REQUEST_SECONDS - 1), pytest.raises(fetch.OzonUpstreamError, match="out of time"):
        fetch.fetch_search("socks")
    assert len(fetch._idle) == kept and not fetch._lent and not any(c.closed for c in site.conns)


# ---- mints --------------------------------------------------------------------------------------

def test_a_product_is_answered_in_time_while_the_mint_goes_on(site, monkeypatch):
    site.mint_gate = threading.Event()
    monkeypatch.setattr(fetch, "ANSWER_SECONDS_PRODUCT_COLD", 0.3)            # nothing is ready: the cold deadline
    t0 = time.perf_counter()
    for _ in range(2):                                             # the second call joins the same mint
        with pytest.raises(fetch.OzonUpstreamError):
            fetch.fetch_product("138893179")
    assert time.perf_counter() - t0 < 2
    site.mint_gate.set()
    settle()
    fetch.fetch_search("socks")
    assert len(site.mints) == 1


def test_a_ready_identity_answers_while_the_other_is_minted(site, monkeypatch):
    fetch.fetch_search("socks")
    settle()
    monkeypatch.setattr(config, "OZON_IDENTITIES", 2)
    site.mint_gate = threading.Event()
    t0 = time.perf_counter()
    fetch.fetch_search("socks")
    assert time.perf_counter() - t0 < 1
    site.mint_gate.set()


def test_a_failed_mint_is_not_started_again_at_once(site, monkeypatch):
    tries = []

    def down(*a):
        tries.append(1)
        raise fetch.OzonBoxDown("browser box unavailable")
    monkeypatch.setattr(fetch, "_mint", down)
    for _ in range(4):
        with pytest.raises(fetch.OzonBoxDown):
            fetch.fetch_search("socks")
    assert len(tries) == 1


def test_nothing_mints_without_a_call(site):
    fetch.fetch_search("socks")
    settle()
    site.now = 10 * TOKEN_LIFE
    time.sleep(0.05)
    assert len(site.mints) == 1


@pytest.fixture
def box(monkeypatch):
    """(ports the box was asked for, ports screened, refuse(port) to change)."""
    fetch._reset_for_tests()
    ports, screens, tried, refuse = itertools.count(1), [], [], []
    monkeypatch.setattr(config, "ozon_proxy", lambda: f"http://u:p@gw:{next(ports)}")
    monkeypatch.setattr(fetch, "_screen", lambda proxy: screens.append(proxy) or "challenge")
    monkeypatch.setattr(fetch.browser_client, "invalidate", lambda *a, **kw: None)

    def identity(site, proxy=None):
        tried.append(proxy)
        if refuse and refuse[0](proxy):
            raise fetch.BoxRefused("slider captcha on this exit")
        return {"cookies": [{"name": "abt_data", "value": "t"}], "user_agent": "UA"}
    monkeypatch.setattr(fetch.browser_client, "identity", identity)
    yield tried, screens, refuse
    fetch._reset_for_tests()


def test_a_port_the_box_refuses_is_replaced_without_a_new_screen(box):
    tried, screens, refuse = box
    refuse.append(lambda proxy: len(tried) < 3)
    entry = fetch._mint()
    assert len(screens) == fetch.SCREEN_WIDTH and len(set(tried)) == len(tried) >= 3
    assert entry["proxy"] in screens and entry["mint_proxy"] in tried[2:]


def test_a_mint_keeps_its_width_of_ports_on_the_box(box):
    tried, _, refuse = box
    at_once, most = [], []

    def refused(proxy):
        at_once.append(proxy)
        most.append(len(at_once))
        time.sleep(0.05)
        at_once.remove(proxy)
        return True
    refuse.append(refused)
    with pytest.raises(fetch.OzonBlocked):
        fetch._mint(replay_proxy="x")
    assert len(most) == fetch.MINT_ATTEMPTS
    assert max(most) == fetch.MINT_WIDTH


def test_a_port_that_minted_is_remembered_with_its_time(box):
    tried, _, refuse = box
    refuse.append(lambda proxy: time.sleep(0.02))
    fetch._mint(replay_proxy="x")
    time.sleep(0.05)
    assert sorted(g[0] for g in fetch._good_ports) == sorted(tried) and all(g[2] >= 0.02 for g in fetch._good_ports)


def test_a_mint_asks_the_box_at_most_mint_attempts_times(box):
    tried, _, refuse = box
    refuse.append(lambda proxy: True)
    with pytest.raises(fetch.OzonBlocked):
        fetch._mint()
    assert len(tried) == fetch.MINT_ATTEMPTS


def test_a_port_that_does_not_answer_gets_company(box, monkeypatch):
    """One hung port blocked a slot's mint: the pair it was in was waited for."""
    tried, _, refuse = box
    monkeypatch.setattr(fetch, "PORT_PATIENCE", 0.1)
    refuse.append(lambda proxy: time.sleep(1.5) or False if len(tried) <= 2 else False)
    t0 = time.perf_counter()
    fetch._mint(replay_proxy="x")
    assert time.perf_counter() - t0 < 1 and len(tried) == 3


def test_a_refused_port_is_replaced_at_once(box):
    tried, _, refuse = box
    refuse.append(lambda proxy: True if proxy == tried[0] else (time.sleep(0.6) if proxy == tried[1] else False))
    t0 = time.perf_counter()
    fetch._mint(replay_proxy="x")
    assert time.perf_counter() - t0 < 0.4                          # the second port is still running


def test_a_mint_ends_when_every_port_hangs(box, monkeypatch):
    tried, _, refuse = box
    monkeypatch.setattr(fetch, "PORT_PATIENCE", 0.02)
    monkeypatch.setattr(fetch, "MINT_SECONDS", 0.1)
    refuse.append(lambda proxy: time.sleep(1))
    t0 = time.perf_counter()
    with pytest.raises(fetch.OzonBlocked):
        fetch._mint(replay_proxy="x")
    assert time.perf_counter() - t0 < 0.8 and len(tried) == fetch.MINT_ATTEMPTS


def test_the_screen_and_the_ports_of_a_cold_mint_run_side_by_side(box, monkeypatch):
    tried, _, refuse = box
    monkeypatch.setattr(fetch, "_screen", lambda proxy: time.sleep(0.3) or "challenge")
    refuse.append(lambda proxy: time.sleep(0.3) or len(tried) < 2)
    t0 = time.perf_counter()
    entry = fetch._mint()
    assert time.perf_counter() - t0 < 0.75                         # one after another: 1.2
    assert 1 <= len(entry["exits"]) <= fetch.EXIT_TRIES and entry["proxy"] == entry["exits"][0]


def test_ports_that_minted_are_tried_first_the_quickest_first(box):
    tried, _, _ = box
    now = time.monotonic()
    fetch._good_ports[:] = [("quick", now, 8.0), ("middle", now, 11.0), ("slow", now, 16.0), ("old", now - 9e4, 1.0)]
    fetch._mint(replay_proxy="http://u:p@gw:kept")
    time.sleep(0.05)
    assert sorted(tried) == ["middle", "quick"]


def test_two_mints_never_try_one_port(box):
    """2026-12-01: both slots minted on one port at the same moment, 16 s for each instead of 8."""
    tried, _, refuse = box
    fetch._good_ports[:] = [("known", time.monotonic(), 8.0)]
    refuse.append(lambda proxy: time.sleep(0.1))
    threads = [threading.Thread(target=fetch._mint, args=("x",)) for _ in range(2)]
    [t.start() for t in threads], [t.join() for t in threads]
    time.sleep(0.15)
    assert tried.count("known") == 1 and not fetch._busy_ports


def test_a_known_port_that_is_refused_is_forgotten(box):
    tried, _, refuse = box
    fetch._good_ports[:] = [("known", time.monotonic(), 8.0)]
    refuse.append(lambda proxy: proxy == "known")
    fetch._mint(replay_proxy="x")
    time.sleep(0.05)                                               # the known port's thread may end last
    assert "known" in tried and "known" not in [g[0] for g in fetch._good_ports]


@pytest.mark.parametrize("error, raised", [(fetch.BoxUnavailable("down"), fetch.OzonBoxDown),
                                           (fetch.RemintBudgetExceeded("5 mints"), fetch.OzonBlocked)])
def test_a_box_that_is_down_or_a_spent_budget_ends_the_mint(box, monkeypatch, error, raised):
    calls = []

    def identity(site, proxy=None):
        calls.append(proxy)
        raise error
    monkeypatch.setattr(fetch.browser_client, "identity", identity)
    with pytest.raises(raised):
        fetch._mint(replay_proxy="x")
    time.sleep(0.05)
    assert len(calls) <= fetch.MINT_WIDTH                          # no second wave into it


def test_the_fastest_usable_exit_is_picked(box, monkeypatch):
    _, _, _ = box
    speed = {"1": (0.01, "block"), "2": (0.4, "challenge"), "3": (0.05, "challenge"), "4": (0.4, "error")}

    def screen(proxy):
        wait, verdict = speed[proxy.rsplit(":", 1)[-1]]
        time.sleep(wait)
        return verdict
    monkeypatch.setattr(fetch, "_screen", screen)
    t0 = time.perf_counter()
    assert fetch._pick_exit().endswith(":3") and time.perf_counter() - t0 < 0.3


def test_no_more_ports_are_screened_than_the_setting(box, monkeypatch):
    seen = []
    monkeypatch.setattr(fetch, "_screen", lambda proxy: seen.append(proxy) or "block")
    monkeypatch.setattr(config, "OZON_EXIT_SCREEN", 6)
    with pytest.raises(fetch.OzonBlocked):
        fetch._pick_exit()
    assert len(seen) == 6


# ---- recovery ------------------------------------------------------------------------------------

@pytest.fixture
def pair(site, monkeypatch):
    """Both slots minted, each on an exit of its own."""
    monkeypatch.setattr(config, "OZON_IDENTITIES", 2)
    monkeypatch.setattr(fetch, "_pick_exit", lambda: "http://u:p@gw:screened")
    for _ in range(2):
        fetch.fetch_search("socks")
        settle()
    assert len(fetch._slots) == 2 and len(site.mints) == 2
    return site


def exit_of(conn):
    return conn.proxies["https"]


def test_both_identities_are_kept_alive_and_used(pair):
    used = set()
    pair.rules.append(lambda conn, url: used.add(exit_of(conn)))
    for _ in range(4):
        fetch.fetch_product("1")
    assert len(used) == 2


@pytest.mark.parametrize("age", [0, TOKEN_LIFE + 60])
def test_a_dead_exit_is_survived_on_the_other_identity_without_a_mint(pair, age):
    pair.now = age
    dead = fetch._slots[0]["proxy"]

    def rule(conn, url):
        if exit_of(conn) == dead:
            raise ConnectionError("tunnel closed")
    pair.rules.append(rule)
    pair.mint_gate = threading.Event()                             # no mint can help
    for _ in range(4):
        fetch.fetch_product("1")
    pair.mint_gate.set()


def test_a_call_leaves_an_exit_it_timed_out_on(pair, monkeypatch):
    hung = fetch._slots[0]["proxy"]
    waits = []
    monkeypatch.setattr(fetch, "_rr", itertools.repeat(0))         # the turn alone would ask the hung one again

    def rule(conn, url):
        if exit_of(conn) == hung:
            waits.append(1)
            pair.now += 7
            raise TimeoutError("no answer")
    pair.rules.append(rule)
    for _ in range(3):
        waits.clear()
        fetch.fetch_product("1")
        assert len(waits) <= 1


def test_every_connection_cut_past_the_tokens_end_is_recovered_in_the_same_call(pair):
    pair.now = TOKEN_LIFE + 60
    cut = list(pair.conns)

    def rule(conn, url):
        if conn in cut:
            raise ConnectionError("tunnel closed")
    pair.rules.append(rule)
    fetch.fetch_product("1")
    settle()
    assert len(pair.mints) in (3, 4) and not fetch._lent


def test_a_new_identity_is_handed_out_only_after_its_exit_answered(site, monkeypatch):
    """4 calls of 4 ran out of time on a new identity whose exit did not answer."""
    monkeypatch.setattr(fetch, "_pick_exit", lambda: "http://u:p@gw:good")
    called = []

    def rule(conn, url):
        if exit_of(conn) != "http://u:p@gw:good":
            if url != fetch.SCREEN_URL:
                called.append(url)
            raise TimeoutError("hung exit")
    site.rules.append(rule)
    fetch.fetch_product("1")
    settle()
    assert not called and len(site.mints) == 1 and fetch._slots[0]["proxy"] == "http://u:p@gw:good"


def test_a_token_no_exit_serves_is_not_handed_out(site, monkeypatch):
    monkeypatch.setattr(fetch, "_pick_exit", lambda: "http://u:p@gw:other")
    site.rules.append(lambda conn, url: reply(*REFUSED))
    with pytest.raises(fetch.OzonBlocked):
        fetch.fetch_search("socks")
    assert not fetch._slots and not fetch._lent and len(site.conns) == fetch.EXIT_TRIES


def test_the_exits_of_a_new_token_are_raced(site, monkeypatch):
    """A slow exit tried alone cost a cold call 4 s of its 18 (7 of 8 calls failed, 2026-12-01)."""
    exits = [f"http://u:p@gw:{name}" for name in ("slow", "dead", "quick")]
    monkeypatch.setattr(fetch, "_mint", lambda *a: dict(site.mint(), proxy=exits[0], exits=list(exits)))

    def rule(conn, url):
        if exit_of(conn).endswith("slow"):
            time.sleep(0.6)
        if exit_of(conn).endswith("dead"):
            raise TimeoutError("dead")
    site.rules.append(rule)
    t0 = time.perf_counter()
    fetch.fetch_product("1")
    assert time.perf_counter() - t0 < 0.4 and fetch._slots[0]["proxy"].endswith("quick")
    settle()
    time.sleep(0.7)
    assert not fetch._lent and all(c.closed for c in site.conns if exit_of(c).endswith("slow"))


def test_a_young_identity_is_not_minted_again_for_a_timeout(site, monkeypatch):
    fetch.fetch_search("socks")
    settle()

    def rule(conn, url):
        raise ConnectionError("glitch")
    site.rules.append(rule)
    for _ in range(5):
        with pytest.raises(fetch.OzonUpstreamError):
            fetch.fetch_product("1")
    settle()
    assert len(site.mints) == 1


def test_a_young_token_new_connections_are_refused_on_is_dropped(site, monkeypatch):
    fetch.fetch_search("socks")
    settle()
    first, opened = fetch._slots[0], list(site.conns)
    with fetch._cond:
        for conn in list(fetch._idle):
            conn.close()
        fetch._idle.clear()
    site.rules.append(lambda conn, url: reply(*REFUSED) if conn not in opened and len(site.mints) == 1 else None)
    fetch.fetch_search("socks")
    assert len(site.mints) == 2 and fetch._slots[0] is not first and first["dropped"]


def test_nothing_more_is_sent_into_a_box_that_is_down_while_a_port_hangs(box, monkeypatch):
    tried = []

    def identity(site, proxy=None):
        tried.append(proxy)
        if len(tried) == 1:
            raise fetch.BoxUnavailable("down")
        time.sleep(0.3)
        raise fetch.BoxUnavailable("down")
    monkeypatch.setattr(fetch, "PORT_PATIENCE", 0.05)
    monkeypatch.setattr(fetch.browser_client, "identity", identity)
    with pytest.raises(fetch.OzonBoxDown):
        fetch._mint(replay_proxy="x")
    assert len(tried) == fetch.MINT_WIDTH



def test_a_product_call_waiting_for_a_mint_has_the_cold_deadline(site, monkeypatch):
    """Owner, 2026-12-02: 25 s when nothing is ready (a mint takes 8-14 s), 18 s otherwise."""
    seen = []
    real = fetch.answer_within

    def spy(seconds):
        seen.append(seconds)
        return real(seconds)
    monkeypatch.setattr(fetch, "answer_within", spy)
    fetch.fetch_product("1")                                       # nothing ready: the first call
    settle()
    fetch.fetch_product("2")
    assert seen[0] == fetch.ANSWER_SECONDS_PRODUCT_COLD == 25 and fetch.ANSWER_SECONDS_PRODUCT in seen[1:]


def test_kept_connections_past_the_tokens_end_count_as_ready(site):
    fetch.fetch_product("1")
    settle()
    site.now = TOKEN_LIFE + 60
    assert fetch._ready()
    with fetch._cond:
        for conn in list(fetch._idle):
            conn.close()
        fetch._idle.clear()
    assert not fetch._ready()
