import json
import os
import secrets
import socket
import sys
import time
import urllib.error
import urllib.request
import webbrowser
from http.server import BaseHTTPRequestHandler, HTTPServer
from urllib.parse import parse_qs, urlencode, urlparse

from App_Log import log
from Config import IS_LAPTOP, NETWORK_TIMEOUT_SECONDS, OURA_APP_PATH, OURA_TOKENS_PATH
from Json_Files import locked, read_json, write_json

'''
the user's Oura ring data, through Oura's API (v2, OAuth2). v2.0; Oura_Data.py imports and stores it.

SECRET: everything that comes from Oura, on the level of API keys (CLAUDE.md, "Secrets"). Never put a real value, or a
fact read from the data, in code, comments, docs, tests, logs, commit messages or chat. Counts and field names are fine.

  daily_sleep(start, end)  a list of Oura's daily sleep summaries ("day", "score", ...)
  personal_info()          one dict
  get(path, params)        any other endpoint's JSON, get_all() for one that returns a list in pages
  permissions()            {scope: whether the login really covers it}, by asking
  login()                  the one-time approval in the browser (python Oura.py --login)

Two files in the Secrets folder: the app's own details (Config.OURA_APP_PATH: client_id, client_secret,
redirect_uri; written by the user) and the tokens login() got (Config.OURA_TOKENS_PATH; written only here).

The access token lasts about 30 days and is renewed by itself from REFRESH_BEFORE_SECONDS before it runs out, with
the refresh token. A refresh token works ONCE: each renewal returns the next one, which has to be saved or the user
has to log in again. So a renewal happens under the file's lock (the tracker and GUI can't both use the same one),
only after a test save worked, and only on the PC: the laptop would use up the PC's token. Never copy the tokens file
to another machine.

Errors raise OuraError with a message for the user; needs_login says that only login() fixes it (also when the saved
login doesn't cover an endpoint's scope), offline that Oura couldn't be reached at all. Nothing here logs or
prints a token, the client details, an address with a code in it, or the data itself.

    python Oura.py --login    approve in the browser and save the tokens, then say what they cover
    python Oura.py --test     say what the login covers
    python Oura.py --renew    renew the tokens now
'''

AUTHORIZE_URL = "https://cloud.ouraring.com/oauth/authorize"
TOKEN_URL = "https://api.ouraring.com/oauth/token"
API_URL = "https://api.ouraring.com/v2/usercollection/"
# scope -> an endpoint that needs it. A new scope needs a new login(), and the approval page only offers what the app
# may ask for (its settings on Oura's developer page)
SCOPE_ENDPOINTS = {"personal": "personal_info", "daily": "daily_sleep", "workout": "workout", "heartrate": "heartrate",
                   "spo2": "daily_spo2", "heart_health": "vO2_max"}
SCOPES = " ".join(SCOPE_ENDPOINTS)
USER_AGENT = "ActivityTracker/2.0"  # Oura can refuse a request without one
REFRESH_BEFORE_SECONDS = 3 * 24 * 3600
LOGIN_WAIT_SECONDS = 540
MAX_PAGES = 50


class OuraError(Exception):
    def __init__(self, message, needs_login=False, offline=False):
        super().__init__(message)
        self.needs_login, self.offline = needs_login, offline


def _request(url, form=None, token=None):
    """(HTTP status, JSON object; {} if an error came without one). Raises OuraError only when there's no usable
    answer at all."""
    headers = {"User-Agent": USER_AGENT}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    data = urlencode(form).encode() if form else None
    try:
        with urllib.request.urlopen(urllib.request.Request(url, data, headers),
                                    timeout=NETWORK_TIMEOUT_SECONDS) as response:
            status, body = response.status, json.load(response)
    except urllib.error.HTTPError as e:
        try:
            body = json.load(e)
        except (OSError, ValueError):
            body = {}
        return e.code, body if isinstance(body, dict) else {}
    except (OSError, ValueError) as e:
        raise OuraError(f"Couldn't reach Oura ({type(e).__name__}).", offline=True) from None
    if not isinstance(body, dict):
        raise OuraError("Oura sent an answer that can't be read.")
    return status, body


def _app():
    if IS_LAPTOP:
        raise OuraError("Oura only runs on the PC.")
    app = read_json(OURA_APP_PATH, {})
    missing = [k for k in ("client_id", "client_secret", "redirect_uri") if not app.get(k)]
    if missing:
        raise OuraError(f"The Oura secrets file is missing: {', '.join(missing)}.")
    return app


def _save_tokens(answer):
    tokens = {"access_token": answer["access_token"], "refresh_token": answer["refresh_token"],
              "expires_at": time.time() + float(answer.get("expires_in") or 0)}
    write_json(OURA_TOKENS_PATH, tokens)
    return tokens


def _token_request(app, **form):
    status, answer = _request(TOKEN_URL, dict(form, client_id=app["client_id"], client_secret=app["client_secret"]))
    if status in (400, 401):
        raise OuraError("Oura didn't accept the login. Log in to Oura again.", needs_login=True)
    if status != 200 or not answer.get("access_token") or not answer.get("refresh_token"):
        raise OuraError(f"Oura didn't return new tokens (HTTP {status}).")
    return answer


def _access_token(rejected=None):
    """A working access token, renewed first if it's about to run out or is the one Oura just `rejected`."""
    app = _app()
    with locked(OURA_TOKENS_PATH):
        tokens = read_json(OURA_TOKENS_PATH, {})
        access, refresh = tokens.get("access_token"), tokens.get("refresh_token")
        if not access or not refresh:
            raise OuraError("Not logged in to Oura.", needs_login=True)
        expires_at = tokens.get("expires_at") or 0
        if access != rejected and time.time() < expires_at - REFRESH_BEFORE_SECONDS:
            return access
        try:
            write_json(OURA_TOKENS_PATH, tokens)  # a test save: don't use up the refresh token if the next can't be kept
            answer = _token_request(app, grant_type="refresh_token", refresh_token=refresh)
        except (OSError, OuraError) as e:
            if access != rejected and time.time() < expires_at:
                log(f"WARNING: Oura's token couldn't be renewed yet ({type(e).__name__}); the old one still works.")
                return access
            if isinstance(e, OuraError):
                raise
            raise OuraError("The Oura tokens file can't be written.") from None
        tokens = _save_tokens(answer)
        log("Oura: tokens renewed.")
        return tokens["access_token"]


def renew():
    """Renew the tokens now, whatever their age."""
    _access_token(rejected=read_json(OURA_TOKENS_PATH, {}).get("access_token"))


def get(path, params=None):
    url = API_URL + path + ("?" + urlencode(params) if params else "")
    token = _access_token()
    status, answer = _request(url, token=token)
    if status == 401 and "scope" in str(answer.get("detail")):  # renewing the token wouldn't add one
        raise OuraError(f"The Oura login doesn't cover {path}. Log in to Oura again and allow everything.",
                        needs_login=True)
    if status == 401:
        status, answer = _request(url, token=_access_token(rejected=token))
    if status == 401:
        raise OuraError("Oura didn't accept the login. Log in to Oura again.", needs_login=True)
    if status == 403:
        raise OuraError("Oura refused the request (HTTP 403). Is the Oura membership still active?")
    if status != 200:
        raise OuraError(f"Oura refused the request (HTTP {status}).")
    return answer


def get_all(path, params):
    """Every item of an endpoint that answers {"data": [...], "next_token": ...}."""
    items, params = [], dict(params)
    for _ in range(MAX_PAGES):
        answer = get(path, params)
        items += answer.get("data") or []
        if not answer.get("next_token"):
            return items
        params["next_token"] = answer["next_token"]
    raise OuraError("Oura returned too many pages.")


def permissions():
    """{scope: True / False}: what the login covers, found out by asking (Oura's answer to a login doesn't reliably say)."""
    token, result = _access_token(), {}
    for scope, path in SCOPE_ENDPOINTS.items():
        status, answer = _request(API_URL + path, token=token)
        if status != 200 and not (status == 401 and "scope" in str(answer.get("detail"))):
            raise OuraError(f"Oura refused the request (HTTP {status}).")
        result[scope] = status == 200
    return result


def personal_info():
    return get("personal_info")


def daily_sleep(start, end):
    """start and end are dates, both included. A day that hasn't synced from the ring yet is just not there."""
    return get_all("daily_sleep", {"start_date": start.isoformat(), "end_date": end.isoformat()})


class _LoginServer(HTTPServer):
    """Both localhosts (IPv4 and IPv6: browsers pick either), this computer only."""
    address_family = socket.AF_INET6
    allow_reuse_address = False

    def server_bind(self):
        self.socket.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_V6ONLY, 0)
        super().server_bind()

    def verify_request(self, request, client_address):
        return client_address[0] in ("::1", "::ffff:127.0.0.1")


def login(open_browser=webbrowser.open, wait_seconds=LOGIN_WAIT_SECONDS):
    """Open Oura's approval page, wait for the user to allow it, and save the tokens."""
    app = _app()
    redirect = urlparse(app["redirect_uri"])
    if redirect.scheme != "http" or redirect.hostname not in ("localhost", "127.0.0.1") or not redirect.port:
        raise OuraError("The Oura redirect_uri has to be http://localhost:<port>/...")
    state, answer = secrets.token_urlsafe(24), {}

    class Handler(BaseHTTPRequestHandler):
        timeout = 10  # a browser's idle extra connection mustn't hold up the real one

        def do_GET(self):
            url = urlparse(self.path)
            query = {k: v[0] for k, v in parse_qs(url.query).items()}
            ours = (url.path or "/") == (redirect.path or "/") and query.get("state") == state
            if ours:
                answer.update(query)
            text = ("Oura answered. You can close this tab." if ours else "Not found").encode()
            self.send_response(200 if ours else 404)
            self.send_header("Content-Type", "text/plain")
            self.send_header("Content-Length", str(len(text)))
            self.end_headers()
            self.wfile.write(text)

        def log_message(self, *args):  # the address has the login code in it
            pass

    try:
        server = _LoginServer(("::", redirect.port), Handler)
    except OSError:
        raise OuraError(f"Port {redirect.port} is in use, so Oura's answer can't be received.") from None
    with server:
        server.timeout = 1
        open_browser(AUTHORIZE_URL + "?" + urlencode({
            "response_type": "code", "client_id": app["client_id"], "redirect_uri": app["redirect_uri"],
            "scope": SCOPES, "state": state}))
        deadline = time.monotonic() + wait_seconds
        while not answer and time.monotonic() < deadline:
            server.handle_request()
    if not answer:
        raise OuraError("Nobody approved it on Oura's page in time.", needs_login=True)
    if not answer.get("code"):
        raise OuraError("The approval was declined on Oura's page.", needs_login=True)
    with locked(OURA_TOKENS_PATH):
        _save_tokens(_token_request(app, grant_type="authorization_code", code=answer["code"],
                                    redirect_uri=app["redirect_uri"]))
    log("Oura: logged in.")


def _print_permissions():
    allowed = permissions()
    print("Oura works. Allowed: " + ", ".join(s for s, ok in allowed.items() if ok))
    missing = [s for s, ok in allowed.items() if not ok]
    if missing:
        print(f"Not allowed: {', '.join(missing)}. Either it was switched off on the approval page, or it wasn't offered "
              f"there: then switch it on in the app's settings on Oura's developer page first. Then --login again.")


def main(args):
    try:
        if args == ["--login"]:
            print("Opening Oura's approval page in the browser...", flush=True)
            login()
            _print_permissions()
        elif args == ["--renew"]:
            renew()
        elif args == ["--test"]:
            _print_permissions()
        else:
            print(f"usage: python {os.path.basename(__file__)} --login | --test | --renew")
            return 2
    except OuraError as e:
        print(f"Oura: {e}")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
