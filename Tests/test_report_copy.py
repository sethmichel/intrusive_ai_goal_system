"""
v1.8: the friend's report is sent to the user too (monitoring_system/Violations.py send_due_report): the exact same
text, labeled as a copy, right after the friend gets it, Claude's addition too when it went out, nothing when the friend's send failed,
and a failed copy never holds the report up. Also a missing Discord id: a clear reason, a warning before 9 AM, and
Claude isn't asked to write anything.

    python Tests/test_report_copy.py

Scratch data/ and secrets folders, sync off; Discord, Pushover and Claude are all faked.
"""
import json
import os
import shutil
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRATCH = os.path.join(tempfile.gettempdir(), "activity_tracker_port_tests", "report_copy")
shutil.rmtree(SCRATCH, ignore_errors=True)
for k in [k for k in os.environ if k.startswith("ACTIVITY_TRACKER_")]:
    del os.environ[k]
os.environ["ACTIVITY_TRACKER_DATA_DIR"] = os.path.join(SCRATCH, "data")
os.environ["ACTIVITY_TRACKER_SECRETS_DIR"] = os.path.join(SCRATCH, "secrets")
os.makedirs(os.environ["ACTIVITY_TRACKER_DATA_DIR"])
os.makedirs(os.environ["ACTIVITY_TRACKER_SECRETS_DIR"])
sys.path.insert(0, os.path.join(REPO, "monitoring_system"))

from datetime import datetime  # noqa: E402

import AI_Addition  # noqa: E402
import Violations  # noqa: E402
from Json_Files import write_json  # noqa: E402

results = []


def check(name, ok, detail=""):
    results.append(ok)
    print(f"  [{'PASS' if ok else 'FAIL'}] {name}{(' -- ' + str(detail)) if detail and not ok else ''}")


def fake(ok=True, why=""):
    sent = []
    return sent, lambda text: (sent.append(text), (ok, why))[1]


pushes = []
push = lambda text, *a: pushes.append(text)  # noqa: E731
write_json(Violations.PATH, {"tracking_start": "2026-12-01", "violations": []})


def violation(n, day):
    Violations.record(Violations.APP_CLOSED, f"test-{n}", f"Example violation {n}", datetime(2026, 12, day, 20, 0),
                      now=datetime(2026, 12, day, 20, 0), notify=False)


print("the copy is the same message")
violation(1, 6)
friend, send = fake()
mine, copy = fake()
ok = Violations.send_due_report(datetime(2026, 12, 7, 9, 1), send=send, push=push, send_copy=copy)
check("the report went to the friend", ok and len(friend) == 1, friend)
check("the report has its new title", friend[0].startswith("Report from the malware, Monday, December 7:"), friend)
check("the same text went to the user, labeled as a copy",
      mine == [f"{Violations.REPORT_COPY_LABEL}\n\n{friend[0]}"], (mine, friend))
check("the friend's has no label", Violations.REPORT_COPY_LABEL not in friend[0], friend)
report = Violations.merged_state()["reports"]["2026-12-07"]
check("the report record says the copy went", report.get("copy_to_user_sent") is True, report)

print("with Claude's addition")
violation(2, 7)
AI_Addition.take_approved = lambda slot: ("Example addition", {"ai_text": "x", "decision": "yes"})
friend, send = fake()
mine, copy = fake()
Violations.send_due_report(datetime(2026, 12, 8, 9, 1), send=send, push=push, send_copy=copy)
check("the friend got the report and the addition", friend[1:] == ["Example addition"], friend)
check("so did the user, in the same order, both labeled",
      mine == [f"{Violations.REPORT_COPY_LABEL}\n\n{friend[0]}",
               f"{Violations.ADDITION_COPY_LABEL}\n\n{friend[1]}"], (mine, friend))

print("an addition that didn't go out isn't copied")
violation(3, 8)
calls = []


def send_report_only(text):
    calls.append(text)
    return (True, "") if len(calls) == 1 else (False, "HTTP 500")


mine, copy = fake()
Violations.send_due_report(datetime(2026, 12, 9, 9, 1), send=send_report_only, push=push, send_copy=copy)
check("only the report was copied", mine == [f"{Violations.REPORT_COPY_LABEL}\n\n{calls[0]}"], (mine, calls))
AI_Addition.take_approved = lambda slot: (None, None)

print("the friend's send failed: no copy")
violation(4, 9)
friend, send = fake(False, "offline")
mine, copy = fake()
ok = Violations.send_due_report(datetime(2026, 12, 10, 9, 1), send=send, push=push, send_copy=copy)
check("not sent, and nothing copied", not ok and mine == [], mine)

print("a failed copy doesn't matter to the report")
friend, send = fake()
mine, copy = fake(False, "HTTP 403")
ok = Violations.send_due_report(datetime(2026, 12, 10, 9, 40), send=send, push=push,  # after the retry wait
                                send_copy=copy)
report = Violations.merged_state()["reports"]["2026-12-10"]
check("the report counts as sent", bool(ok and report.get("sent_at")), report)
check("the record says the copy didn't go", report.get("copy_to_user_sent") is False, report)


def broken(text):
    raise RuntimeError("example")


violation(5, 10)
friend, send = fake()
ok = Violations.send_due_report(datetime(2026, 12, 11, 9, 1), send=send, push=push, send_copy=broken)
check("a copy that raises doesn't cost the report", ok)

print("tests that fake only the friend's send get no copy")
violation(6, 11)
friend, send = fake()
check("no send_copy given: no real Discord call", Violations.send_due_report(
    datetime(2026, 12, 12, 9, 1), send=send, push=push) and
    Violations.merged_state()["reports"]["2026-12-12"].get("copy_to_user_sent") is False)

print("a missing Discord id")
import Accountability  # noqa: E402
import Discord_Notifier  # noqa: E402
from Config import DISCORD_INFO_PATH  # noqa: E402

requests = []


def fake_request(token, method, path, payload=None):
    requests.append((path, payload))
    return {"id": "999"}


Discord_Notifier._request = fake_request


def info(**values):
    with open(DISCORD_INFO_PATH, "w", encoding="utf-8") as f:
        json.dump(values, f)


check("no file: says so", "missing" in Discord_Notifier.friend_problem())
info(bot_token="x", user_snowflake_id="222", friend_snowflake_id="")
ok, why = Discord_Notifier.send_message("Example")
check("no friend id: not sent, the reason names it", not ok and "friend_snowflake_id" in why and not requests, why)
check("messages to the user don't need the friend's id", Discord_Notifier.send_to_user("Example")[0])
sent = requests[-1][1]
check("a message to the user @-mentions them first, and pings no one else",
      sent["content"] == "<@222> Example" and sent["allowed_mentions"] == {"users": ["222"]}, sent)
Discord_Notifier.send_to_user("x" * 2500)
pieces = [p for path, p in requests[-2:]]
check("a long message to the user: every piece mentions them and fits Discord's limit",
      all(p["content"].startswith("<@222> ") and len(p["content"]) <= Discord_Notifier.MAX_MESSAGE_LENGTH
          for p in pieces) and sum(p["content"].count("x") for p in pieces) == 2500, [len(p["content"]) for p in pieces])
posted = Discord_Notifier.post_to_user("999", "An answer", reply_to="5")
sent = requests[-1][1]
check("an answer gives back its message's id (so a Reply to it can be told apart)", posted == ["999"], posted)
check("an answer to the user mentions them too",
      sent["content"] == "<@222> An answer" and sent["message_reference"]["message_id"] == "5", sent)
before = len(requests)
posted = Discord_Notifier.post_to_user("999", "y" * 2500, reply_to="5")
pieces = [p for path, p in requests[before:]]
check("a long answer is split, not cut: every piece mentions you, fits, and only the first is the Discord reply",
      len(posted) == 2 and len(pieces) == 2 and sum(p["content"].count("y") for p in pieces) == 2500
      and all(p["content"].startswith("<@222> ") and len(p["content"]) <= Discord_Notifier.MAX_MESSAGE_LENGTH
              for p in pieces)
      and "message_reference" in pieces[0] and "message_reference" not in pieces[1], [len(p["content"]) for p in pieces])
before = len(requests)
info(bot_token="x", user_snowflake_id="222", friend_snowflake_id="111")
Discord_Notifier.send_message("Example report")
friend_posts = [p for path, p in requests[before:] if path.endswith("/messages")]
check("the friend's message mentions no one", friend_posts and all("<@" not in p["content"] and
                                                                  "allowed_mentions" not in p for p in friend_posts),
      friend_posts)
info(bot_token="x", user_snowflake_id="222", friend_snowflake_id="")
info(bot_token="x", user_snowflake_id="222", friend_snowflake_id="abc")
check("a friend id that isn't a number is a problem", "isn't a number" in Discord_Notifier.friend_problem())

info(bot_token="x", user_snowflake_id="222")
written = []
AI_Addition.write_addition = lambda text: (written.append(text), "Example joke")[1]
at = datetime(2026, 12, 13, 8, 51)
tick = lambda now: AI_Addition.tick(now, lambda: "Example report", lambda slot: False)  # noqa: E731
tick(at)
check("no friend id: Claude isn't asked", written == [] and "2026-12-13" not in AI_Addition._load())
info(bot_token="x", friend_snowflake_id="111")
tick(at)
check("no user id: Claude isn't asked", written == [])
info(bot_token="x", user_snowflake_id="222", friend_snowflake_id="111")
tick(at.replace(minute=55))
check("the ids filled in before 9: asked after all",
      len(written) == 1 and AI_Addition._load()["2026-12-13"]["message_id"] == "999")


class FakeUi:
    def __init__(self):
        self.shown = []

    def show_message(self, *args):
        self.shown.append(args)

    def call(self, fn, *args):
        fn(*args)


ui, warned = FakeUi(), []
Accountability.notify = lambda text, *a: warned.append(text)
acc = Accountability.Accountability(ui, None)
info(bot_token="x", user_snowflake_id="222")
acc._report_problem_check(at)
check("nothing to report: no warning", warned == [])
violation(7, 12)
acc._report_problem_check(at.replace(minute=30))
check("not warned long before the report", warned == [])
acc._report_problem_check(at)
acc._report_problem_check(at.replace(minute=52))
check("warned once, on the phone and the PC", len(warned) == 1 and len(ui.shown) == 1, (warned, ui.shown))
info(bot_token="x", user_snowflake_id="222", friend_snowflake_id="111")
acc = Accountability.Accountability(ui, None)
acc._report_problem_check(at)
check("no warning with the id there", len(warned) == 1)

print()
print(f"{sum(results)} of {len(results)} passed")
