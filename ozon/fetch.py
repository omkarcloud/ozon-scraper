"""Ozon transport: curl_cffi with an "Antibot" pass token minted on the
Windows browser box (recipes/ozon.py), replayed on the SAME sticky exit.

Ozon's own antibot answers every path, the /api/ JSON gateway included, with
one of three bodies chosen by the exit IP's reputation (parsers.antibot_kind):
a JavaScript proof-of-work challenge that a real Chrome clears in ~6 s, a
slider captcha (not solvable here) or a hard "нет соединения" block. A bare
curl never gets data. The identity minted after the challenge (cookie jar +
UA; `abt_data` is the token) makes plain curl_cffi pass every surface this
scraper uses — proven from the pod 2026-10-24: product + its second layout
page, search, category, brand, seller page, seller info modal, reviews,
questions, suggestions and the catalog page, 33/33 and 110/110 replays on
one identity (config's "--- ozon ---" block has the tables).

Exit choice: only an exit that shows the challenge variant can mint, so
_pick_exit() screens fresh sticky ports with one ~9 KB curl GET of the
mint's seed before the box ever launches a browser (datacenter proxy pool
2026-10-24: 2 of 16 ports in the variant census, the first or second port
in every live mint). The box then mints through ports of the same tier (see
"A sticky port" below).

Identity model (stress test 2026-12-01): config.OZON_IDENTITIES slots, each one
token on its own replay exit, process-wide. A token opens NEW connections for
300 s from its mint (two traced: last 288 s, first refusal 308 s; a server lost
one at 298 s; refused then on its own exit and three new ones). A connection
opened before that keeps serving. So connections are shared by every thread and
kept (_borrow / _give_back, one borrower at a time), a mint opens SPARE_CONNS of
them, and a new token is minted only when a call needs a connection nobody can
open, or few are left (KEEP_CONNS). A port the box minted on is tried first
(_good_ports: one port minted 7 of 7 times over 7 minutes, random ports 11 of 27;
they age, 1 of 2 tried still minted after 22 minutes and 0 of 2 after 53).

A mint: the box has MINT_WIDTH ports to try at a time, a refused or silent one is
replaced at once, and up to EXIT_TRIES replay exits are screened while it works;
the token is raced on them and handed to calls once one answered. Both slots are
kept alive, so an exit that dies takes half of the connections, and a call that
timed out on one identity goes to the other. A call with no identity ready waits
for the mint: 8-14 s when a port gives a token at once, more when ports refuse, so
a product call that starts so has ANSWER_SECONDS_PRODUCT_COLD instead of 18 s
(details: notes/config/ozon.md).

Time (2026-11-30): every call has a deadline (answer_within): a product page
ANSWER_SECONDS_PRODUCT, everything else ANSWER_SECONDS. Until then nothing
bounded them - details and a category passed 80 s, and behind a browser box
that did not answer one mint alone could hold a call 3 x 120 s. An identity is
minted on a thread of its own, one per slot: the call that found the slot
empty waits for it until its deadline and answers 502, and the mint goes on for
the next call. A mint that failed is not started again for MINT_PAUSE seconds;
the calls in between get its error at once.

Product pages need a warm connection (pod, 2026-12-01). A connection whose
FIRST request is a product page gets the antibot challenge, and stays refused
whatever it asks next; one that was answered anything else first (search,
reviews, the 2-byte summaryV2) is served products. Same identity, header or
cookie jar made no difference. So a connection opened for a product asks
summaryV2 first, and a call's second layout page rides the connection that
served the first (_pinned).

A refusal closes its connection. The token is dropped when a new connection's
warm-up is refused, or PRODUCT_REFUSALS products in a row are, at most one per
DROP_PAUSE for products (Ozon refusing every product must not burn the mint
budget). The rule this replaces kept an identity that had served ANY page in the
last 10 minutes: searches renewed it, and details failed for as long as they came
(0 of 18 while search answered 4 of 4, 2026-12-01). A timeout counts against an
exit only when the request was given COUNTED_TIMEOUT: calls with a second left
had killed identities that had just been minted.

A sticky port is NOT one exit for the pod and the box on this tier (us
residential, 2026-12-01: the two addresses differed on every identity
compared), and a token minted on the box's exit replays from the pod's. So the
screen proves the pod's exit only, and the box's ports are chosen apart from it.

Every request also sends adult_user_birthdate (an 18+ birth date): Ozon
answers age-restricted products with a userAdultModal instead of the page
until that cookie exists (2026-10-24: socks 1574782712 needed it).

Failure taxonomy (scraper_errors, mapped to HTTP by route_glue):
  OzonUpstreamError  transport failure / 5xx / non-JSON body   — retryable
  OzonBoxDown        browser box down / busy                   — fails at once
  OzonBlocked        antibot challenge / captcha / block        — retryable after a re-mint
  OzonBadRequest     upstream 400                               — never retried
  OzonNotFound       unknown product / category / brand / seller — never retried
"""
import contextlib
import itertools
import json
import fastjson
import os
import queue
import sys
import threading
import time
from urllib.parse import quote, urlencode

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import browser_client
import config
import egress
from browser_client import BoxRefused, BoxUnavailable, RemintBudgetExceeded
from scraper_errors import BadRequest, Blocked, NotFound, UpstreamError
from ozon import parsers
from ozon.refs import SITE

BOX_SITE = "ozon"                        # recipes/ozon.py
# Pinned, not curl_cffi's moving "chrome": since curl_cffi 0.17 that is
# chrome152, and Ozon's antibot answered it with the hard block on every port
# it screened (pod, 2026-11-29: datacenter 5 block + 1 error of 6) while
# chrome150 got the clearable challenge (3 of 6 on the same tier). Searches,
# categories and reviews replay on the minted identity with it. "chrome"
# passed every surface from the pod on 2026-10-24.
IMPERSONATE = config.OZON_IMPERSONATE
ENTRYPOINT = f"{SITE}/api/entrypoint-api.bx/page/json/v2?url="
FILTER_ACTION = f"{SITE}/api/composer-api.bx/_action/getCatalogFilterValues"
SCREEN_URL = f"{SITE}/api/composer-api.bx/_action/summaryV2"    # the recipe's seed
ADULT_COOKIE = "adult_user_birthdate=1990-01-01"
PAGE_TIMEOUT = 12                        # product / listing JSON is 150-330 KB, ~30 KB on the wire
PRODUCT_TIMEOUT = 7                      # a product page: leaves its 18 s call time for a second connection
SCREEN_TIMEOUT = 4                       # a healthy exit answers the screen in < 2 s; dead and slow ports time out
SCREEN_WIDTH = 4                         # ports screened at a time; one after another a cold mint waited 4-9 s for one
MINT_ATTEMPTS = 4                        # ports the box tries per mint (its budget: browser_client.REMINT_PER_MINUTE)
MINT_WIDTH = 2                           # of them at a time when no port is known to mint
WARM_TIMEOUT = 5
TOKEN_SECONDS = 270                      # a token opens new connections this long after its mint (300 measured)
SPARE_CONNS = 3                          # warm connections a mint opens, kept past the token's end
KEEP_CONNS = 2                           # a slot with fewer and no young token is minted again, in the background
EXIT_TRIES = 3                           # exits screened during a mint, and tries to find one that serves its token
PORT_PATIENCE = 12                       # a port the box has not answered on for this long gets company (a mint: 8-14 s)
MINT_SECONDS = 60                        # a mint with nothing left to try ends then, whatever still hangs on the box
FREE_ATTEMPTS = 8                        # quick failures of kept connections a call may meet besides its attempts
REPLACE_PAUSE = 30                       # an identity younger than this is not minted again for a timeout
FAST_FAILURE = 2                         # a failure quicker than this is retried once on the same identity
CONN_IDLE_SECONDS = 1500                 # a connection unused this long is closed
GOOD_PORT_SECONDS = 1800                 # a port the box minted on is tried first this long
COUNTED_TIMEOUT = 5                      # a timeout shorter than this says nothing about the exit
DEAD_FAILURES = 3                        # counted failures in a row on one exit, DEAD_SPAN seconds apart: drop it
DEAD_SPAN = 3
SLOW_SECONDS = 6                         # an answer slower than this; two in a row retire the exit's connections
SLOW_ANSWERS = 2                         # while another identity is ready (9-17 s against 1.5 s, pod 2026-12-01)
PRODUCT_REFUSALS = 2
DROP_PAUSE = 60
ANSWER_SECONDS = 60                      # a call's deadline (module docstring)
ANSWER_SECONDS_PRODUCT = 18              # product details: answered within 20 s, parsing and cache included
ANSWER_SECONDS_PRODUCT_COLD = 25         # ...and within 25 s when the call found nothing ready and waits for a mint
                                         # (owner, 2026-12-02: at 18 s, 4 of 10 cold starts answered 8 calls of 8;
                                         # allowed 45 s in a test, 7 of 8 did, the slowest in 19.6 s)
MIN_REQUEST_SECONDS = 2                  # no request or retry is started with less than this left
MINT_PAUSE = 15                          # seconds between a failed mint of a slot and the next
PDP_PAGE2 = "layout_container=pdpPage2column&layout_page_index=2"


class OzonUpstreamError(UpstreamError):
    """Transport failure / 5xx / unexpected body — retryable."""


class OzonBoxDown(OzonUpstreamError):
    """The browser box is down, draining or full: fail the request at once."""


class OzonBlocked(OzonUpstreamError, Blocked):
    """Antibot challenge / captcha / hard block — retryable after a fresh identity."""


class _OutOfTime(OzonUpstreamError):
    """The call's deadline left no time for a request: none was sent on the connection."""


class OzonBadRequest(BadRequest):
    """Upstream 400 — never retried."""


class OzonNotFound(NotFound):
    """Product / category / brand / seller does not exist — never retried."""


# ---- identity slots ----------------------------------------------------------------
_cond = threading.Condition(threading.RLock())     # guards everything below; notified when a connection or mint lands
_slots = {}              # index -> entry {"ident", "proxy", "cookie", "gen", "slot", "born"}
_slot_gen = {}
_idle = []               # kept connections nobody uses (_Conn), the newest last
_lent = set()            # connections in use
_minting = {}            # index -> the mint's start
_mint_failed = {}        # index -> (when, error) of the last failed mint
_good_ports = []         # (proxy, when, seconds): ports the box minted on and how long it took
_busy_ports = set()      # ports a mint is trying: two mints on one port are slow for both (16 s against 8)
_dropped_for_products = [float("-inf")]
_rr = itertools.count()
_local = threading.local()


@contextlib.contextmanager
def answer_within(seconds):
    """The calls made inside, by this thread, end in `seconds` at most; an outer, earlier deadline stays."""
    before = getattr(_local, "deadline", None)
    ours = time.monotonic() + seconds
    _local.deadline = ours if before is None else min(before, ours)
    try:
        yield
    finally:
        _local.deadline = before


def _left():
    """Seconds left to this thread's deadline (ANSWER_SECONDS when none is set)."""
    deadline = getattr(_local, "deadline", None)
    return ANSWER_SECONDS if deadline is None else deadline - time.monotonic()


def _slot_count():
    return max(1, int(getattr(config, "OZON_IDENTITIES", 1) or 1))


def _screen(proxy):
    """'challenge' | 'captcha' | 'block' | 'open' | 'error' for one exit: one
    GET of the mint's seed (the antibot answers it like any page)."""
    from curl_cffi import requests as curl_requests
    sess = curl_requests.Session(impersonate=IMPERSONATE)
    if proxy:
        sess.proxies = {"http": proxy, "https": proxy}
    try:
        resp = sess.get(SCREEN_URL, headers={"accept-language": egress.accept_language(proxy),
                                             "accept": "application/json"},
                        timeout=SCREEN_TIMEOUT)
    except Exception as e:
        print(f"ozon: exit screen failed ({type(e).__name__}: {str(e)[:80]})")
        return "error"
    finally:
        try:
            sess.close()
        except Exception:
            pass
    kind = parsers.antibot_kind(resp.status_code, resp.text)
    if kind:
        return kind
    return "open" if resp.status_code == 200 else "error"


def _usable_exits():
    """Fresh sticky exits whose antibot variant is the clearable challenge (or that are not challenged at
    all), as they answer: SCREEN_WIDTH ports are screened at a time, the fastest come first."""
    seen, found, left = [], 0, max(1, int(getattr(config, "OZON_EXIT_SCREEN", 12)))
    while left > 0:
        ports = [config.ozon_proxy() for _ in range(min(SCREEN_WIDTH, left))]
        for i, verdict, error in _side_by_side([lambda p=p: _screen(p) for p in ports]):
            if error is not None:
                raise error
            if verdict in ("challenge", "open"):
                found += 1
                yield ports[i]
            seen.append(verdict)
        left -= len(ports)
    if not found:
        raise OzonBlocked(f"no exit with the clearable challenge in {len(seen)} screened ports ({', '.join(seen)})")


def _pick_exit():
    return next(_usable_exits())


def _side_by_side(jobs):
    """Runs the callables on threads of their own and yields (index, value, error) as each one ends."""
    done = queue.Queue()

    def run(i, job):
        try:
            done.put((i, job(), None))
        except BaseException as e:
            done.put((i, None, e))
    for i, job in enumerate(jobs):
        threading.Thread(target=run, args=(i, job), daemon=True, name="ozon-mint-part").start()
    for _ in jobs:
        yield done.get()


def _mint_on(proxy):
    """The token of one port of the box; the port is remembered when it gave one, forgotten when it refused."""
    port = proxy.rsplit(":", 1)[-1] if proxy else "own IP"
    print(f"ozon: minting the antibot identity on the browser box (exit port {port})...")
    started = time.monotonic()
    browser_client.invalidate(BOX_SITE, proxy=proxy)              # a known port's old token is cached there
    try:
        ident = browser_client.identity(BOX_SITE, proxy=proxy)
        jar = {c["name"]: c["value"] for c in ident.get("cookies") or []}
        if "abt_data" not in jar or not ident.get("user_agent"):
            browser_client.invalidate(BOX_SITE, proxy=proxy)
            raise BoxRefused("the box answered without an abt_data cookie / user agent")
    except BoxRefused as e:
        print(f"ozon: exit port {port} refused: {e}")
        with _cond:
            _good_ports[:] = [g for g in _good_ports if g[0] != proxy]
        raise
    print(f"ozon: identity minted (exit {ident.get('exit_ip')}, ua={ident['user_agent'][:40]}...)")
    with _cond:
        now = time.monotonic()
        _good_ports[:] = [g for g in _good_ports if g[0] != proxy] + [(proxy, now, now - started)]
    cookie = "; ".join([f"{k}={v}" for k, v in jar.items()] + [ADULT_COOKIE])
    return {"ident": ident, "mint_proxy": proxy, "cookie": cookie, "born": time.monotonic()}


def _claim(proxy):
    with _cond:
        _busy_ports.add(proxy)

    def job():
        try:
            return _mint_on(proxy)
        finally:
            with _cond:
                _busy_ports.discard(proxy)
    return job


def _mint_on_box():
    """The box has MINT_WIDTH ports to try at a time, MINT_ATTEMPTS in all, and the first token wins: those it
    has minted on (the quickest first, none another mint is on), then new ones (a random port mints 4 in 10).
    A port that refused, or that has not answered for PORT_PATIENCE seconds, is replaced at once."""
    with _cond:
        now = time.monotonic()
        _good_ports[:] = [g for g in _good_ports if now - g[1] < GOOD_PORT_SECONDS]
        known = [g[0] for g in sorted(_good_ports, key=lambda g: g[2]) if g[0] not in _busy_ports]
    ports = known[:MINT_WIDTH] + [None] * MINT_ATTEMPTS
    ports, done, running, last = ports[:MINT_ATTEMPTS], queue.Queue(), 0, None

    def start(port):
        job = _claim(port or config.ozon_proxy())

        def run():
            try:
                done.put((job(), None))
            except BaseException as e:
                done.put((None, e))
        threading.Thread(target=run, daemon=True, name="ozon-mint-part").start()

    def fill():
        started = 0
        while ports and started < MINT_WIDTH:
            start(ports.pop(0))
            started += 1
        return started
    running = fill()
    while running:
        try:
            token, error = done.get(timeout=PORT_PATIENCE)
        except queue.Empty:
            if not ports and time.monotonic() - now > MINT_SECONDS:
                break
            if ports:
                start(ports.pop(0))
                running += 1
            continue
        running -= 1
        if token is not None:
            return token
        if not isinstance(last, (BoxUnavailable, RemintBudgetExceeded)):
            last = error
        if not isinstance(error, (BoxRefused, BoxUnavailable, RemintBudgetExceeded)):
            raise error
        if isinstance(error, (BoxUnavailable, RemintBudgetExceeded)):
            ports.clear()                     # the box down or the budget spent: nothing more is sent into it
        elif ports:
            start(ports.pop(0))
            running += 1
    if isinstance(last, BoxUnavailable):
        raise OzonBoxDown(f"browser box unavailable for the identity mint: {last}")
    if isinstance(last, RemintBudgetExceeded):
        raise OzonBlocked(f"identity re-mint budget exhausted: {last}")
    raise OzonBlocked(f"identity mint failed after {MINT_ATTEMPTS} attempts (last: {last})")


def _mint(replay_proxy=None):
    """One identity: a token from the box and the exits the pod may replay it on (a healthy one that is kept,
    else screened ones), found side by side: neither needs the other, and the token takes the longer."""
    exits, failed, found, over = [replay_proxy] if replay_proxy else [], [], threading.Event(), threading.Event()

    def screen():
        try:
            for proxy in _usable_exits():
                exits.append(proxy)
                found.set()
                if over.is_set() or len(exits) >= EXIT_TRIES:
                    break
        except BaseException as e:
            failed.append(e)
        found.set()
    if not exits:
        threading.Thread(target=screen, daemon=True, name="ozon-mint-part").start()
    try:
        token = _mint_on_box()
    finally:
        over.set()
    if not exits:
        found.wait(SCREEN_TIMEOUT * 6)
    if not exits:
        raise failed[0] if failed else OzonBlocked("no exit was found in time")
    return dict(token, proxy=exits[0], exits=list(exits))


def _young(entry):
    return entry is not None and time.monotonic() - entry["born"] < TOKEN_SECONDS


def _first_connection(entry):
    """A warm connection of a new token: no call waits on an exit nobody has tried (4 calls of 4 ran out of
    time on one, 2026-12-01). The exits found are tried side by side and the first to answer is kept (one
    after another, a slow one cost a cold call 4 s of its 18); none of them, and a new one is screened."""
    last = None
    for attempt in range(EXIT_TRIES):
        exits = entry.pop("exits", None) or [_pick_exit() if attempt else entry["proxy"]]
        conns = [_open(dict(entry, proxy=proxy)) for proxy in exits]
        winner = None
        for i, warm, error in _side_by_side([lambda c=c: _warm(c) for c in conns]):
            if warm:
                winner = conns[i]
                break
            last = "refused" if error is None else f"{type(error).__name__}: {str(error)[:80]}"
            conns[i].close()
        if winner is not None:
            entry["proxy"], winner.entry = winner.entry["proxy"], entry
            for conn in conns:
                if conn is not winner:
                    conn.abandoned = True     # its thread may still be in libcurl: closed when that returns
                    with _cond:
                        _lent.discard(conn)
                    if conn.warm:             # it returned before it was told
                        conn.close()
            return winner
    raise OzonBlocked(f"the new token was not served on {EXIT_TRIES} tries (last: {last})")


def _mint_slot(index, replay_proxy):
    """The mint of one slot, on its own thread (_start_mint), and its spare connections."""
    try:
        entry = _mint(replay_proxy) if replay_proxy else _mint()
        entry.update(slot=index, timeouts=[], slow=0, refused=0)
        entry.setdefault("born", time.monotonic())
        conn = _first_connection(entry)
    except BaseException as e:
        with _cond:
            _minting.pop(index, None)
            _mint_failed[index] = (time.monotonic(), e)
            _cond.notify_all()
        return
    with _cond:
        _slot_gen[index] = _slot_gen.get(index, 0) + 1
        entry["gen"] = _slot_gen[index]
        _slots[index] = entry
        _mint_failed.pop(index, None)
        _minting.pop(index, None)
        _give_back(conn)
    for _ in range(SPARE_CONNS - 1):
        try:
            conn = _open(entry)
            if not _warm(conn):
                conn.close()
                return
        except Exception:
            conn.close()
            return
        _give_back(conn)


def _start_mint(index):
    """Starts the slot's mint when none is under way (call with _cond held). False: its last one just failed."""
    if index in _minting:
        return True
    when, _ = _mint_failed.get(index, (float("-inf"), None))
    if time.monotonic() - when < MINT_PAUSE:
        return False
    _minting[index] = time.monotonic()
    old = _slots.get(index)
    keep = old["proxy"] if old is not None and not old["timeouts"] and not old["slow"] and not old["refused"] else None
    threading.Thread(target=_mint_slot, args=(index, keep), daemon=True, name="ozon-mint").start()
    return True


def _drop(entry):
    """The identity's token or exit is bad: no new connections on it, its kept ones closed."""
    with _cond:
        if _slots.get(entry["slot"]) is entry:
            del _slots[entry["slot"]]
            browser_client.invalidate(BOX_SITE, proxy=entry.get("mint_proxy") or entry["proxy"])
        gone = [c for c in _idle if c.entry is entry]
        _idle[:] = [c for c in _idle if c.entry is not entry]
        entry["dropped"] = True
    for conn in gone:
        conn.close()


# ---- connections ---------------------------------------------------------------------

class _Conn:
    """One connection to an identity's exit, used by one thread at a time."""

    def __init__(self, entry):
        from curl_cffi import requests as curl_requests
        # one libcurl handle for every thread that borrows it: a thread-local one would be a new, cold connection
        self.sess = curl_requests.Session(impersonate=IMPERSONATE, use_thread_local_curl=False)
        if entry["proxy"]:
            self.sess.proxies = {"http": entry["proxy"], "https": entry["proxy"]}
        self.entry = entry
        self.warm = False
        self.abandoned = False
        self.used = time.monotonic()

    def close(self):
        with _cond:
            _lent.discard(self)
            _cond.notify_all()
        try:
            self.sess.close()
        except Exception:
            pass


def _open(entry):
    conn = _Conn(entry)
    with _cond:
        _lent.add(conn)
    return conn


def _warm(conn):
    """True once the connection was answered something that is not a product page (module docstring)."""
    if conn.warm:
        return True
    try:
        resp = conn.sess.get(SCREEN_URL, headers=_headers(conn.entry), timeout=max(1, min(WARM_TIMEOUT, _left())))
    finally:
        if conn.abandoned:
            conn.close()
    conn.warm = resp.status_code == 200 and not parsers.antibot_kind(resp.status_code, resp.text or "")
    return conn.warm


def _give_back(conn):
    """A connection that answered goes back to the shared pool."""
    with _cond:
        _lent.discard(conn)
        if not conn.warm or conn.entry.get("dropped"):
            keep = False
        else:
            keep, conn.used = True, time.monotonic()
            _idle.append(conn)
        _cond.notify_all()
    if not keep:
        conn.close()


def _needs_mint(index):
    """A slot without a young token and with fewer than KEEP_CONNS connections (call with _cond held). Both
    slots are kept alive: an exit that dies takes half of the connections, and a retry has the other half."""
    entry = _slots.get(index)
    if _young(entry):
        return False
    return sum(c.entry["slot"] == index for c in _idle) + sum(c.entry["slot"] == index for c in _lent) < KEEP_CONNS


def _to_replace(entry):
    """An identity this call timed out on: its slot is minted again, unless it just was (a refusal never
    mints here: _refused decides, or Ozon refusing every product would mint on every call)."""
    return (id(entry) in (getattr(_local, "timed_out", None) or ())
            and time.monotonic() - entry["born"] > REPLACE_PAUSE)


def _take(avoid, start, count):
    """(kept connection, None) or (None, young entry) of an identity not in `avoid`, the slots in turn (call
    with _cond held)."""
    for i in range(count):
        slot = (start + i) % count
        for conn in reversed(_idle):
            if conn.entry["slot"] == slot and id(conn.entry) not in avoid:
                _idle.remove(conn)
                _lent.add(conn)
                return conn, None
        entry = _slots.get(slot)
        if _young(entry) and id(entry) not in avoid:
            return None, entry
    return None, None


def _borrow():
    """A kept connection or a new one on a young token, else whichever comes first: one given back or a mint.
    Identities that failed this call (_local.avoid) come last. Mints start here, and only here: no call, no mint."""
    held = getattr(_local, "held", None)
    if held is not None and held[0] is not None:
        conn, held[0] = held[0], None
        if not conn.entry.get("dropped"):
            return conn
        conn.close()
    count, avoid = _slot_count(), getattr(_local, "avoid", None) or ()
    start = next(_rr)
    while True:
        with _cond:
            now = time.monotonic()
            stale = [c for c in _idle if now - c.used > CONN_IDLE_SECONDS]
            _idle[:] = [c for c in _idle if c not in stale]
            for i in range(count):
                if _needs_mint(i):
                    _start_mint(i)
            conn, entry = _take(avoid, start, count)
            if conn is None and entry is None:
                for i in range(count):
                    if not _young(_slots.get(i)) or _to_replace(_slots[i]):
                        _start_mint(i)
                if avoid and (not _minting or _left() < PRODUCT_TIMEOUT):
                    conn, entry = _take((), start, count)           # nothing better is coming in time
            if conn is None and entry is None:
                if not _minting and not _lent:
                    raise next(iter(_mint_failed.values()))[1]
                if _left() <= MIN_REQUEST_SECONDS:
                    raise OzonUpstreamError("the identity is still being minted on the browser box")
                _cond.wait(max(0.05, min(1.0, _left() - MIN_REQUEST_SECONDS)))
        for c in stale:
            c.close()
        if conn is not None:
            return conn
        if entry is not None:
            return _open(entry)


@contextlib.contextmanager
def _pinned():
    """The calls made inside, by this thread, stay on the connection that answered the first of them."""
    before = getattr(_local, "held", None)
    _local.held = [None]
    try:
        yield
    finally:
        conn = _local.held[0]
        _local.held = before
        if conn is not None:
            _give_back(conn)


def _headers(entry, content_type=None):
    # The replay announces what the minting browser announced (UA, client
    # hints, Accept-Language of its exit): one identity, one language. The
    # browser on a US datacenter exit says en-US, so the replay does too
    # (owner decision 2026-10-29; before, the replay said ru-RU on the same
    # cookies).
    out = browser_client.headers_for(entry["ident"], accept="application/json", referer=f"{SITE}/")
    out["cookie"] = entry["cookie"]
    if content_type:
        out["content-type"] = content_type
    return out


def _once(method, url, body=None, what=None, product=False):
    """One request on a shared connection -> (status, text). `product`: a product page, on a warm connection."""
    conn = _borrow()
    entry, started, kept = conn.entry, time.monotonic(), conn.warm
    try:
        status, text = _send(conn, method, url, body, what, product)
    except _OutOfTime:
        # Nothing was asked of the connection, so it is as good as it was. Closed like a failed one, a kept
        # connection made the failure free (below), and a call out of time closed every kept one in turn.
        _give_back(conn)
        raise
    except BaseException as e:
        conn.close()
        fast = time.monotonic() - started < FAST_FAILURE
        _avoid(entry, fast=fast)
        e.free = kept and fast                # a kept connection that was cut meanwhile
        raise
    kind = parsers.antibot_kind(status, text)
    if kind or status in (403, 429):
        conn.close()                          # a refused connection stays refused
        _avoid(entry, fast=True, refused=True)
        _refused(entry, conn, product, f"antibot {kind} (HTTP {status}) for {what or url[:120]}" if kind
                 else f"HTTP {status} for {what or url[:120]}")
    if status >= 500:
        conn.close()
        raise OzonUpstreamError(f"HTTP {status} for {what or url[:120]}")
    conn.warm = True
    if product:
        entry["refused"] = 0
    held = getattr(_local, "held", None)
    if held is not None:
        held[0] = conn
    else:
        _give_back(conn)
    return status, text


def _refused(entry, conn, product, message):
    """An antibot refusal, its connection already closed: is the token to be dropped?"""
    if not conn.warm:                         # a new connection's first answer: the token (or its exit) is dead
        _drop(entry)
    elif product:
        with _cond:
            entry["refused"] += 1
            drop = (entry["refused"] >= PRODUCT_REFUSALS
                    and time.monotonic() - _dropped_for_products[0] > DROP_PAUSE)
            if drop:
                _dropped_for_products[0] = time.monotonic()
        if drop:
            _drop(entry)
    raise OzonBlocked(message)


def _avoid(entry, fast, refused=False):
    """The rest of this call prefers another identity: at once after a timeout, after a second quick failure."""
    avoid, failed = getattr(_local, "avoid", None), getattr(_local, "failed", None)
    if avoid is None:
        return
    if not fast or id(entry) in failed:
        avoid.add(id(entry))
        if not refused:
            _local.timed_out.add(id(entry))
    failed.add(id(entry))


def _other_ready(entry):
    return any(e is not entry and _young(e) for e in list(_slots.values())) or \
        any(c.entry is not entry for c in list(_idle))


def _send(conn, method, url, body, what, product):
    # `given`: what the request that fails was given (_failed). Until a warm-up returns that is the warm-up,
    # which a call with little time left cuts short (_warm): such a timeout says nothing about the exit.
    entry, started, given = conn.entry, time.monotonic(), min(WARM_TIMEOUT, _left())
    try:
        if product and not _warm(conn):
            return 403, '{"incidentId": "warm-up refused"}'
        given = min(PRODUCT_TIMEOUT if product else PAGE_TIMEOUT, _left())
        if given < MIN_REQUEST_SECONDS:
            raise _OutOfTime(f"out of time for {what or url[:120]}")
        if method == "POST":
            resp = conn.sess.post(url, data=json.dumps(body), headers=_headers(entry, "application/json"),
                                  timeout=given)
        else:
            resp = conn.sess.get(url, headers=_headers(entry), timeout=given)
    except OzonUpstreamError:
        raise
    except Exception as e:
        _failed(entry, given)
        raise OzonUpstreamError(f"request failed: {type(e).__name__}: {str(e)[:160]}")
    with _cond:
        entry["timeouts"] = []
        entry["slow"] = entry["slow"] + 1 if time.monotonic() - started > SLOW_SECONDS else 0
        retire = entry["slow"] >= SLOW_ANSWERS and _other_ready(entry)
    if retire:
        _drop(entry)                          # the answer is used; the next calls ride the faster exit
    return resp.status_code, resp.text or ""


def _failed(entry, given):
    """A request that got no answer: DEAD_FAILURES of them in a row, over DEAD_SPAN seconds, and the exit is dead."""
    now = time.monotonic()
    with _cond:
        if given < COUNTED_TIMEOUT:
            return
        entry["timeouts"] = (entry["timeouts"] + [now])[-DEAD_FAILURES:]
        dead = len(entry["timeouts"]) >= DEAD_FAILURES and now - entry["timeouts"][0] >= DEAD_SPAN
    if dead:
        _drop(entry)


def _retrying(fn):
    """config.MAX_RETRIES attempts, each on another connection (the failed one is closed), and only while the
    call's deadline leaves time for it. NotFound / BadRequest surface at once."""
    with answer_within(ANSWER_SECONDS):
        return _attempts(fn)


def _attempts(fn):
    last = None
    _local.avoid, _local.failed, _local.timed_out = set(), set(), set()
    attempt, free = 0, FREE_ATTEMPTS
    while attempt < config.MAX_RETRIES:
        try:
            return fn()
        except OzonBoxDown:
            raise
        except OzonUpstreamError as e:
            last = e
            if free and getattr(e, "free", False):
                free -= 1                     # costs no attempt: with every one cut, the call must reach the mint
                continue
            attempt += 1
            if attempt < config.MAX_RETRIES:
                pause = 0 if isinstance(e, OzonBlocked) else min(1.0, config.RETRY_BACKOFF * attempt)
                if _left() < pause + MIN_REQUEST_SECONDS:
                    break
                time.sleep(pause)
    raise last


def entrypoint_url(path):
    """The page JSON URL for a site path; the path is encoded whole, as the
    web app does (its own ?/&/; must reach Ozon intact)."""
    return ENTRYPOINT + quote(path, safe="")


def fetch_page(path, what=None, product=False):
    """GET one site page's JSON -> the page dict. A 404 with a page body is
    returned (callers read the not-found widgets); 400 is a BadRequest."""
    def go():
        status, text = _once("GET", entrypoint_url(path), what=what, product=product)
        page = parsers.load_page(text)
        if page is None:
            if status == 404:
                raise OzonNotFound(f"{what or path} not found")
            if status == 400:
                raise OzonBadRequest(text[:200])
            raise OzonUpstreamError(f"HTTP {status}, non-JSON body for {what or path}: {text[:120]!r}")
        if parsers.is_adult_gate(page):
            raise OzonUpstreamError(f"age gate on {what or path} despite the birth-date cookie")
        return page
    return _retrying(go)


# ---- URL builders -----------------------------------------------------------------

def _price_param(min_price, max_price):
    if min_price is None and max_price is None:
        return None
    lo = 0 if min_price is None else min_price
    hi = 1_000_000_000 if max_price is None else max_price
    return f"{float(lo):.3f};{float(hi):.3f}"     # filtersDesktop currency_price keys: "129.000;20000.000"


def listing_path(base, page=1, sort=None, min_price=None, max_price=None, text=None, extra=None):
    """A listing path with Ozon's own query params (sorting / currency_price
    / page / text), in the web app's order."""
    params = list(extra or [])
    if text:
        params.append(("text", text))
    if sort and sort != "score":
        params.append(("sorting", sort))
    price = _price_param(min_price, max_price)
    if price:
        params.append(("currency_price", price))
    if page and page > 1:
        params.append(("page", page))
    return base + ("?" + urlencode(params, safe=";") if params else "")


# ---- surfaces ----------------------------------------------------------------------

def fetch_product(sku):
    """(page1, page2) for one SKU. oos_search=false keeps an out-of-stock
    product on its own page (without it Ozon swaps in a search page). The
    second layout page carries the full characteristics and description;
    when it fails the record is built from page 1 alone (page2 None)."""
    with answer_within(ANSWER_SECONDS_PRODUCT if _ready() else ANSWER_SECONDS_PRODUCT_COLD), _pinned():
        return _fetch_product(sku)


def _ready():
    """A connection or a young token exists: the call will not wait for the box."""
    return bool(_idle or _lent or any(_young(e) for e in list(_slots.values())))


def _fetch_product(sku):
    page1 = fetch_page(f"/product/{sku}/?oos_search=false", what=f"product {sku}", product=True)
    if parsers.product_not_found(page1):
        raise OzonNotFound(f"product {sku} not found")
    if parsers.page_type(page1) != "pdp":
        raise OzonUpstreamError(f"product {sku}: unexpected page type {parsers.page_type(page1)!r}")
    try:
        page2 = fetch_page(f"/product/{sku}/?oos_search=false&{PDP_PAGE2}", what=f"product {sku} (details)",
                           product=True)
    except OzonBoxDown:
        raise
    except (OzonUpstreamError, OzonBadRequest, OzonNotFound) as e:
        print(f"ozon: product {sku} second layout page failed, serving page 1 only: {e}")
        page2 = None
    return page1, page2


def fetch_search(query, page=1, sort=None, min_price=None, max_price=None, category=None):
    base = category or "/search/"
    extra = [] if category else [("from_global", "true")]
    return fetch_page(listing_path(base, page, sort, min_price, max_price, text=query, extra=extra),
                      what=f"search {query!r}")


def fetch_category(category, page=1, sort=None, min_price=None, max_price=None):
    return fetch_page(listing_path(category, page, sort, min_price, max_price), what=f"category {category}")


def fetch_brand(brand_id, page=1, sort=None):
    return fetch_page(listing_path(f"/brand/{brand_id}/", page, sort), what=f"brand {brand_id}")


def fetch_seller_page(seller):
    return fetch_page(f"/seller/{seller}/", what=f"seller {seller}")


def fetch_seller_products(seller, page=1, sort=None, query=None):
    return fetch_page(listing_path(f"/seller/{seller}/products/", page, sort, text=query), what=f"seller {seller}")


def fetch_seller_modal(seller_id):
    return fetch_page(f"/modal/shop-in-shop-info?seller_id={seller_id}", what=f"seller {seller_id}")


def fetch_reviews(sku, page=1, sort=None):
    params = []
    if page and page > 1:
        params.append(("page", page))
    if sort:
        params.append(("sort", sort))
    path = f"/product/{sku}/reviews/" + ("?" + urlencode(params) if params else "")
    return fetch_page(path, what=f"product {sku} reviews")


def fetch_questions(sku, sort=None, cursor=None):
    """The first questions page, or the page a previous page's `next`
    cursor path points at (sort travels in the base page's URL)."""
    if cursor:
        return fetch_page(cursor, what=f"product {sku} questions")
    path = f"/product/{sku}/questions/" + (f"?qsort={sort}" if sort else "")
    return fetch_page(path, what=f"product {sku} questions")


def fetch_suggestions(query):
    return fetch_page(f"/searchSuggestions/search/?{urlencode({'text': query, 'from_global': 'true'})}",
                      what=f"suggestions {query!r}")


def fetch_catalog():
    """/category/ — the catalog page; its catalogMenu lists the roots."""
    return fetch_page("/category/", what="catalog")


def fetch_category_children(category):
    """The category filter's "show all" composer action: ancestors (level 0)
    + every child category (level 1). Accepts /category/<id>/ and slugged
    paths; an unknown category answers HTTP 400 (rpc Internal)."""
    body = {"baseLink": category.split("?")[0], "isOpened": "true", "key": "category", "pageType": "category"}

    def go():
        status, text = _once("POST", FILTER_ACTION, body=body, what=f"category {category}")
        if status == 400:
            raise OzonNotFound(f"category {category} not found")
        try:
            payload = fastjson.loads(text)
        except ValueError:
            raise OzonUpstreamError(f"HTTP {status}, non-JSON category children for {category}: {text[:120]!r}")
        if status != 200 or not isinstance(payload, dict):
            raise OzonUpstreamError(f"HTTP {status} for category children of {category}")
        return payload
    return _retrying(go)


def _reset_for_tests():
    with _cond:
        for conn in _idle + list(_lent):
            conn.close()
        for store in (_slots, _slot_gen, _idle, _lent, _minting, _mint_failed, _good_ports, _busy_ports):
            store.clear()
        _dropped_for_products[0] = float("-inf")
    _local.held = None
