"""
v2.0 Oura (monitoring_system/Oura.py): login through the local redirect, using and renewing the tokens, what happens
when a renewal fails or can't be saved, pages, and the PC-only rule.

    python Tests/test_oura.py

Scratch data/ and secrets folders and a fake Oura: nothing real is touched, nothing goes online.
"""
import os
import shutil
import socket
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
from datetime import date
from urllib.parse import parse_qs, urlparse

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRATCH = os.path.join(tempfile.gettempdir(), "activity_tracker_port_tests", "oura")
shutil.rmtree(SCRATCH, ignore_errors=True)
for k in [k for k in os.environ if k.startswith("ACTIVITY_TRACKER_")]:
    del os.environ[k]
os.environ["ACTIVITY_TRACKER_DATA_DIR"] = os.path.join(SCRATCH, "data")
os.environ["ACTIVITY_TRACKER_SECRETS_DIR"] = os.path.join(SCRATCH, "secrets")
os.environ["ACTIVITY_TRACKER_DEVICE"] = "pc"
os.makedirs(os.environ["ACTIVITY_TRACKER_DATA_DIR"])
os.makedirs(os.environ["ACTIVITY_TRACKER_SECRETS_DIR"])
sys.path.insert(0, os.path.join(REPO, "monitoring_system"))

import Oura  # noqa: E402
from Config import OURA_APP_PATH, OURA_TOKENS_PATH  # noqa: E402
from Json_Files import read_json, write_json  # noqa: E402

results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(f"  [{'PASS' if ok else 'FAIL'}] {name}{(' -- ' + str(detail)) if detail and not ok else ''}")


def error(fn, *args, **kwargs):
    try:
        fn(*args, **kwargs)
    except Oura.OuraError as e:
        return e
    return None


class FakeOura:
    """Refresh tokens work once, like the real one's."""
    def __init__(self):
        self.n, self.refreshes, self.token_status, self.offline = 0, 0, 200, False
        self.valid, self.refresh = None, None

    def issue(self):
        self.n += 1
        self.valid, self.refresh = f"access{self.n}", f"refresh{self.n}"
        return 200, {"access_token": self.valid, "refresh_token": self.refresh, "expires_in": 30 * 86400}

    def request(self, url, form=None, token=None):
        if url == Oura.TOKEN_URL:
            if self.offline:
                raise Oura.OuraError("offline")
            if self.token_status != 200:
                return self.token_status, {}
            if form["grant_type"] == "refresh_token":
                self.refreshes += 1
                return self.issue() if form["refresh_token"] == self.refresh else (400, {})
            return self.issue() if form["code"] == "good" else (400, {})
        if token != self.valid:
            return 401, {}
        if "/workout" in url:
            return 401, {"detail": "Token is not authorized access workout scope."}
        if "next_token=p2" in url:
            return 200, {"data": [{"day": "2026-01-02"}], "next_token": None}
        return 200, {"data": [{"day": "2026-01-01"}], "next_token": "p2"}


fake = FakeOura()
Oura._request = fake.request
DAYS = (date(2026, 1, 1), date(2026, 1, 2))


def age_tokens(seconds_left):
    write_json(OURA_TOKENS_PATH, dict(read_json(OURA_TOKENS_PATH, {}), expires_at=time.time() + seconds_left))


with socket.socket() as s:
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]

print("login")
check("no app file: says so", "client_id" in str(error(Oura.personal_info)))
write_json(OURA_APP_PATH, {"client_id": "id", "client_secret": "example", "redirect_uri": f"http://localhost:{port}/callback"})
check("not logged in: needs login", error(Oura.personal_info).needs_login)


def browser(code=None, host="127.0.0.1", wrong_state_first=False, **extra):
    def visit(url):
        query = parse_qs(urlparse(url).query)

        def go():
            base = f"http://{host}:{port}/callback?"
            if wrong_state_first:
                try:
                    urllib.request.urlopen(base + "code=evil&state=wrong", timeout=10)
                except urllib.error.HTTPError:
                    pass
            answer = f"code={code}" if code else "error=access_denied"
            urllib.request.urlopen(base + f"{answer}&state={query['state'][0]}", timeout=10).read()
        threading.Thread(target=go, daemon=True).start()
    return visit


check("declined", "declined" in str(error(Oura.login, browser(), 15)))
check("nobody answers", "in time" in str(error(Oura.login, lambda url: None, 0)))
check("bad code: nothing saved", error(Oura.login, browser("bad"), 15) and not os.path.exists(OURA_TOKENS_PATH))
Oura.login(browser("good", wrong_state_first=True), 15)
check("logged in, a wrong state ignored", read_json(OURA_TOKENS_PATH, {}).get("access_token") == "access1")
Oura.login(browser("good", host="[::1]"), 15)
check("IPv6 localhost works too", read_json(OURA_TOKENS_PATH, {}).get("access_token") == "access2")

print("requests and renewing")
check("all pages", [d["day"] for d in Oura.daily_sleep(*DAYS)] == ["2026-01-01", "2026-01-02"])
check("a fresh token isn't renewed", fake.refreshes == 0)
age_tokens(Oura.REFRESH_BEFORE_SECONDS - 60)
Oura.daily_sleep(*DAYS)
check("renewed once when about to run out", fake.refreshes == 1, fake.refreshes)
check("the new refresh token is saved", read_json(OURA_TOKENS_PATH, {})["refresh_token"] == fake.refresh)
fake.valid = "revoked early"
Oura.daily_sleep(*DAYS)
check("rejected token: renewed and retried", fake.refreshes == 2, fake.refreshes)
e = error(Oura.get, "workout")
check("a scope the login doesn't have: needs login, the token isn't renewed for it", e.needs_login and fake.refreshes == 2)
age_tokens(60)
check("permissions: asked one by one", Oura.permissions() == {s: s != "workout" for s in Oura.SCOPE_ENDPOINTS}, Oura.permissions())
age_tokens(60)
fake.refreshes = 2
threads = [threading.Thread(target=Oura.daily_sleep, args=DAYS) for _ in range(5)]
[t.start() for t in threads]
[t.join() for t in threads]
check("5 at once: one renewal", fake.refreshes == 3, fake.refreshes)

print("failures")
age_tokens(60)
fake.offline = True
check("renewal offline, old token still good: used", len(Oura.daily_sleep(*DAYS)) == 2)
age_tokens(-60)
e = error(Oura.daily_sleep, *DAYS)
check("offline and expired: an error, not a login", e and not e.needs_login)
fake.offline = False
real_write, before = Oura.write_json, fake.refreshes


def no_write(path, data):
    raise PermissionError("example")


Oura.write_json = no_write
check("file can't be written: an error", error(Oura.daily_sleep, *DAYS))
check("... and the refresh token isn't used up", fake.refreshes == before)
Oura.write_json = real_write
check("works again afterwards", len(Oura.daily_sleep(*DAYS)) == 2)
age_tokens(-60)
fake.token_status = 500
check("Oura down: not a login", not error(Oura.daily_sleep, *DAYS).needs_login)
fake.token_status = 400
check("refresh token refused: needs login", error(Oura.daily_sleep, *DAYS).needs_login)
Oura.IS_LAPTOP = True
check("laptop: refused", "only runs on the PC" in str(error(Oura.daily_sleep, *DAYS)))

print()
print(f"{sum(results)} of {len(results)} passed")
sys.exit(0 if all(results) else 1)
