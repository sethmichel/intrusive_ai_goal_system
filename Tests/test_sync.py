"""
Two-machine sync tests (monitoring_system/Sync.py and everything that reads/writes synced files).

    python Tests/test_sync.py

Each "machine" runs in its own Python process (Device.py and Sync.py decide once, at import) with
ACTIVITY_TRACKER_DEVICE=pc|laptop, its own scratch data/ and secrets folders, and a shared scratch sync folder
(ACTIVITY_TRACKER_SYNC_DIR) standing in for the Google Drive folder. Nothing touches the real data, secrets,
Drive folder, Claude, Discord or Pushover: the scratch secrets have no keys (pushes are silently off), Discord
sends and Claude checks are replaced by fakes, and no tracker is started.
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import textwrap

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
MONITORING = os.path.join(REPO, "monitoring_system")
SCRATCH = os.path.join(tempfile.gettempdir(), "activity_tracker_port_tests", "sync")

PRELUDE = textwrap.dedent("""
    import json, os, sys
    from datetime import date, datetime, time as dtime, timedelta
    sys.path.insert(0, {monitoring!r})
    def out(**kw):
        print("RESULT " + json.dumps(kw, default=str))
    class Verdict:
        def __init__(self, approved, reason="looks right"):
            self.approved, self.reason = approved, reason
            self.fields = {{"confidence": 90}}
    def make_photo(path, taken):
        from PIL import Image
        image = Image.new("RGB", (64, 48), (120, 110, 100))
        exif = Image.Exif()
        stamp = taken.strftime("%Y:%m:%d %H:%M:%S")
        exif[306] = stamp
        exif.get_ifd(0x8769)[36867] = stamp
        image.save(path, "JPEG", exif=exif.tobytes())
""").format(monitoring=MONITORING)

results = []


def check(name, ok, detail=""):
    results.append(ok)
    print(f"  [{'PASS' if ok else 'FAIL'}] {name}{(' -- ' + str(detail)) if detail and not ok else ''}")


class World:
    """A fresh scratch setup: a sync folder and two machines."""

    def __init__(self, name, sync=True):
        self.base = os.path.join(SCRATCH, name)
        shutil.rmtree(self.base, ignore_errors=True)
        self.sync = os.path.join(self.base, "drive", "activity_tracker_sync")
        if sync:
            os.makedirs(self.sync)
        for device in ("pc", "laptop"):
            os.makedirs(self.data(device))
            os.makedirs(self.secrets(device))
            # long-term goal 1, hand-written part (placeholders only)
            with open(os.path.join(self.secrets(device), "activity_tracker_goals_SECRETS.json"), "w") as f:
                json.dump({"long_term_goal_1": {"name": "Example goal", "created_at": "2026-11-01T08:00:00",
                                                "completed": False, "ai_prompt_goal_proof": ["Example prompt"]}}, f)

    def data(self, device):
        return os.path.join(self.base, device, "data")

    def secrets(self, device):
        return os.path.join(self.base, device, "secrets")

    def run(self, device, code, sync=True, env=None):
        environment = {k: v for k, v in os.environ.items() if not k.startswith("ACTIVITY_TRACKER_")}
        environment.update(ACTIVITY_TRACKER_DEVICE=device, ACTIVITY_TRACKER_DATA_DIR=self.data(device),
                           ACTIVITY_TRACKER_SECRETS_DIR=self.secrets(device))
        if sync:
            environment["ACTIVITY_TRACKER_SYNC_DIR"] = self.sync
        environment.update(env or {})
        done = subprocess.run([sys.executable, "-c", PRELUDE + textwrap.dedent(code)], env=environment,
                              capture_output=True, text=True, cwd=MONITORING, timeout=120)
        lines = [l for l in done.stdout.splitlines() if l.startswith("RESULT ")]
        if done.returncode != 0 or not lines:
            raise RuntimeError(f"{device} snippet failed:\n{done.stdout}\n{done.stderr}")
        return json.loads(lines[-1][len("RESULT "):])


def test_sync_off():
    print("sync off = the old single-machine behavior")
    w = World("off", sync=False)
    r = w.run("pc", """
        import Sync, Work_Goals, Violations, Work_Mode
        now = datetime(2026, 12, 6, 10, 0)
        Work_Goals.set_goal(now.date(), 3, now)
        Work_Mode._append_csv(Work_Mode.TIME_LOG_PATH, Work_Mode.TIME_COLUMNS,
                              [["2026-12-06", "2026-12-06T09:00:00", "2026-12-06T10:00:00", 3600.0, "s"]])
        Violations.record(Violations.WORK, "k1", "text 1", now, now=now)
        sent = []
        ok = Violations.send_due_report(datetime(2026, 12, 7, 9, 1), send=lambda t: (sent.append(t), (True, ""))[1],
                                        push=lambda *a: None)
        out(enabled=Sync.enabled(), goals_local=Work_Goals.GOALS_PATH.startswith(os.environ["ACTIVITY_TRACKER_DATA_DIR"]),
            goal=Work_Goals.load_goals().get(now.date()), worked=Work_Mode.worked_seconds_by_day().get(now.date()),
            ok=ok, sent=len(sent), status=Violations.recent()[0]["status"])
    """, sync=False)
    check("sync is off without a sync folder", r["enabled"] is False)
    check("files stay in data/", r["goals_local"])
    check("goal, work time, report work as before", r["goal"] == 10800 and r["worked"] == 3600.0 and r["ok"]
          and r["sent"] == 1 and r["status"] == "sent", r)
    r = w.run("pc", "import Sync\nout(enabled=Sync.enabled(), why=Sync.WHY)",
              env={"ACTIVITY_TRACKER_SYNC_DIR": os.path.join(w.base, "missing")})
    check("a sync folder that doesn't exist = sync off", r["enabled"] is False, r)


def test_locations_file():
    print("the file-locations file")
    w = World("locations", sync=False)
    my_drive = os.path.join(w.base, "My Drive")
    os.makedirs(os.path.join(my_drive, "activity_tracker_sync"))
    path = os.path.join(w.secrets("laptop"), "file_locations.json")
    code = "import Sync\nout(root=Sync.ROOT, enabled=Sync.enabled())"
    no_data_dir = {"ACTIVITY_TRACKER_DATA_DIR": ""}  # import only: nothing is written

    for value, label in ((my_drive, "the My Drive folder"),
                         (os.path.join(my_drive, "activity_tracker_sync"), "the sync folder itself")):
        with open(path, "w") as f:
            json.dump({"activity_tracker_sync_file_laptop": value, "activity_tracker_sync_file_pc": "C:/nowhere",
                       "some_future_key": 1}, f)
        r = w.run("laptop", code, sync=False, env=no_data_dir)
        check(f"a location pointing at {label} finds the sync folder",
              r["enabled"] and os.path.normcase(r["root"]) == os.path.normcase(os.path.join(my_drive, "activity_tracker_sync")), r)
    r = w.run("pc", code, sync=False, env=no_data_dir)
    check("the PC uses its own key (its folder doesn't exist here: sync off)", r["enabled"] is False, r)
    with open(path, "w") as f:
        f.write('{"activity_tracker_sync_file_laptop": "C:\\Users\\x\\My Drive"')  # broken JSON
    r = w.run("laptop", code, sync=False, env=no_data_dir)
    check("a malformed file = sync off, no crash", r["enabled"] is False, r)
    with open(path, "w") as f:
        json.dump({"activity_tracker_sync_file_laptop": my_drive}, f)
    r = w.run("laptop", code, sync=False)
    check("a test data folder without ACTIVITY_TRACKER_SYNC_DIR never syncs", r["enabled"] is False, r)


def test_migration():
    print("one-time migration")
    w = World("migration")
    pc_data = w.data("pc")
    os.makedirs(os.path.join(pc_data, "work_mode"))
    os.makedirs(os.path.join(pc_data, "accountability"))
    with open(os.path.join(pc_data, "work_mode", "work_mode_time.csv"), "w") as f:
        f.write("date,start,end,seconds,session\n2026-12-01,2026-12-01T09:00:00,2026-12-01T10:00:00,3600.0,s\n")
    with open(os.path.join(pc_data, "work_mode", "work_goals.json"), "w") as f:
        json.dump({"2026-12-01": {"seconds": 10800, "set_at": "2026-11-30T20:00:00"}}, f)
    with open(os.path.join(pc_data, "accountability", "violations.json"), "w") as f:
        json.dump({"tracking_start": "2026-11-20", "violations": [{"key": "old", "status": "sent", "text": "x"}]}, f)
    goals = os.path.join(w.secrets("pc"), "activity_tracker_goals_SECRETS.json")
    with open(goals) as f:
        raw = json.load(f)
    raw["long_term_goal_1"]["current_subgoal"] = {"number": 1, "name": "Example subgoal", "start_date": "2026-12-01",
                                                  "due_date": "2026-12-03", "set_at": "2026-12-01T09:00:00"}
    with open(goals, "w") as f:
        json.dump(raw, f)
    (os.makedirs(os.path.join(w.data("laptop"), "accountability")))
    with open(os.path.join(w.data("laptop"), "accountability", "violations.json"), "w") as f:
        json.dump({"tracking_start": "2026-01-01", "violations": [{"key": "laptop-test", "status": "waiting"}]}, f)

    code = """
        import Sync, Work_Goals, Work_Mode, Violations, Long_Term_Goals
        first = Sync.migrate()
        again = Sync.migrate()
        goal = Long_Term_Goals.load_goal()
        out(first=first, again=again, worked=Work_Mode.worked_seconds_by_day().get(date(2026, 12, 1)),
            goal=Work_Goals.load_goals().get(date(2026, 12, 1)), start=str(Violations.tracking_start()),
            keys=[v["key"] for v in Violations.recent()],
            current=goal["current"]["number"] if goal and goal["current"] else None,
            own=sorted(os.listdir(Sync.OWN_DIR)))
    """
    r = w.run("pc", code)
    check("the PC copies its data in once", r["first"] and not r["again"], r)
    check("the copied data is what's read now", r["worked"] == 3600.0 and r["goal"] == 10800
          and r["start"] == "2026-11-20" and r["keys"] == ["old"] and r["current"] == 1, r)
    check("subgoals are in the PC's sync folder", {"goals_SECRETS.json", "migration.json"} <= set(r["own"]), r["own"])
    check("the originals are still there", os.path.exists(os.path.join(pc_data, "work_mode", "work_goals.json")))
    with open(os.path.join(w.sync, "pc", "work_goals.json"), "w") as f:
        json.dump({"2026-12-01": {"seconds": 14400, "set_at": "2026-11-30T21:00:00"}}, f)
    r = w.run("pc", code)
    check("a second start never overwrites the sync folder", r["goal"] == 14400 and not r["first"], r)
    r = w.run("laptop", code)
    check("the laptop's test data isn't put in the shared pool", r["first"] and "laptop-test" not in r["keys"]
          and r["own"] == ["migration.json"], r)
    check("...and the laptop now sees the PC's data", r["worked"] == 3600.0 and r["start"] == "2026-11-20", r)


def test_work_time():
    print("work time: both machines added up, overlap counted once")
    w = World("work_time")
    rows = """
        import Sync, Work_Mode
        Sync.migrate()
        def add(start, end):
            s, e = datetime.fromisoformat(start), datetime.fromisoformat(end)
            Work_Mode._append_csv(Work_Mode.TIME_LOG_PATH, Work_Mode.TIME_COLUMNS,
                [[d.isoformat(), a.isoformat(timespec="seconds"), b.isoformat(timespec="seconds"),
                  round((b - a).total_seconds(), 1), "s"] for d, a, b in Work_Mode.split_at_midnight(s, e)])
    """
    w.run("pc", rows + """
        add("2026-12-01T09:00:00", "2026-12-01T11:00:00")
        add("2026-12-01T23:30:00", "2026-12-02T00:30:00")
        add("2026-12-03T08:00:00", "2026-12-03T09:00:00")
        out()
    """)
    w.run("laptop", rows + """
        add("2026-12-01T10:00:00", "2026-12-01T12:00:00")
        add("2026-12-01T23:00:00", "2026-12-02T01:00:00")
        add("2026-12-03T10:00:00", "2026-12-03T10:30:00")
        out()
    """)
    code = """
        import Sync, Work_Mode
        t = Work_Mode.worked_seconds_by_day()
        live = Work_Mode.worked_seconds_by_day(live=(datetime(2026, 12, 3, 9, 0), datetime(2026, 12, 3, 10, 15)))
        out(d1=t.get(date(2026, 12, 1)), d2=t.get(date(2026, 12, 2)), d3=t.get(date(2026, 12, 3)),
            live=live.get(date(2026, 12, 3)))
    """
    for device in ("pc", "laptop"):
        r = w.run(device, code)
        check(f"{device}: overlapping work on one day counts once (9-12 = 3h + 23:00-24:00)",
              r["d1"] == 3 * 3600 + 3600, r)
        check(f"{device}: across midnight, the next day's part counts once (0:00-1:00)", r["d2"] == 3600, r)
        check(f"{device}: no overlap = a plain sum", r["d3"] == 5400, r)
    r = w.run("pc", code)
    check("a running stretch overlapping the other machine counts once (8:00-10:30 = 2.5h)",
          r["live"] == 2.5 * 3600, r)
    with open(os.path.join(w.sync, "laptop", "work_mode_time.csv"), "a") as f:
        f.write("2026-12-03,2026-12-03T11:00:00,2026-12-03T1")  # half-downloaded last row
    r = w.run("pc", code)
    check("a half-downloaded row from the other machine is skipped", r["d3"] == 5400, r)


def test_goals_rules():
    print("daily goal, free pass: rules checked on both machines' data")
    w = World("goals")
    w.run("pc", """
        import Sync, Work_Goals
        Sync.migrate()
        Work_Goals.set_goal(date(2026, 12, 6), 4, datetime(2026, 12, 6, 9, 0))
        Work_Goals.set_goal(date(2026, 12, 7), 4, datetime(2026, 12, 6, 20, 0))
        Work_Goals.use_free_pass(datetime(2026, 12, 6, 9, 5))
        out()
    """)
    r = w.run("laptop", """
        import Sync, Work_Goals
        Sync.migrate()
        errors = {}
        for name, fn in (("today_goal", lambda: Work_Goals.set_goal(date(2026, 12, 6), 6, datetime(2026, 12, 6, 10))),
                         ("pass", lambda: Work_Goals.use_free_pass(datetime(2026, 12, 6, 11)))):
            try:
                fn(); errors[name] = None
            except ValueError as e:
                errors[name] = str(e)
        Work_Goals.set_goal(date(2026, 12, 7), 5, datetime(2026, 12, 6, 21, 0))
        out(errors=errors)
    """)
    check("the laptop can't set a different goal for a day the PC already set", r["errors"]["today_goal"] is not None, r)
    check("the laptop can't use a second free pass", r["errors"]["pass"] is not None, r)
    r = w.run("pc", """
        import Work_Goals
        goals = Work_Goals.load_goals()
        out(today=goals.get(date(2026, 12, 6)), tomorrow=goals.get(date(2026, 12, 7)),
            passes=sorted(map(str, Work_Goals.free_pass_days())))
    """)
    check("today's goal: the first one set stays", r["today"] == 4 * 3600, r)
    check("tomorrow's goal: the latest change counts (laptop 5h after PC 4h)", r["tomorrow"] == 5 * 3600, r)
    check("the PC's free pass", r["passes"] == ["2026-12-06"], r)
    # both used one while offline, 3 days apart: the earliest counts
    with open(os.path.join(w.sync, "laptop", "free_passes.json"), "w") as f:
        json.dump({"used": [{"day": "2026-12-09", "used_at": "2026-12-09T09:00:00"}]}, f)
    r = w.run("pc", "import Work_Goals\nout(passes=sorted(map(str, Work_Goals.free_pass_days())))")
    check("two passes too close together: the later one is ignored", r["passes"] == ["2026-12-06"], r)


def test_photo_checks():
    print("photo checks: made on one machine, proven on the other")
    w = World("photo_checks")
    prompt = "Pass the photo only when it clearly shows an example place, inside or outside. " * 6
    r = w.run("laptop", f"""
        import Sync, Photo_Checks
        Sync.migrate()
        folder = os.environ["ACTIVITY_TRACKER_DATA_DIR"]
        good, bad = os.path.join(folder, "good.jpg"), os.path.join(folder, "bad.jpg")
        make_photo(good, datetime(2026, 12, 9, 9))
        make_photo(bad, datetime(2026, 12, 9, 10))
        cid = Photo_Checks.create_check("Example place", {{"unit": "day", "every": 1, "times": 1}}, False, {prompt!r},
                                        good, bad, datetime(2026, 12, 10, 8))
        photo = os.path.join(folder, "p.jpg")
        make_photo(photo, datetime(2026, 12, 10, 9, 50))
        status, _ = Photo_Checks.submit_photo(cid, photo, datetime(2026, 12, 10, 10), check_fn=lambda *a: Verdict(True))
        # the next day's photo waits for Claude: only the laptop may retry it
        from Claude_Vision import VisionError
        def offline(*a): raise VisionError("offline", temporary=True)
        make_photo(photo, datetime(2026, 12, 11, 9, 50))
        later, _ = Photo_Checks.submit_photo(cid, photo, datetime(2026, 12, 11, 10), check_fn=offline)
        out(cid=cid, status=status, later=later, samples=sorted(os.listdir(Photo_Checks.SAMPLES_DIR)))
    """)
    check("the laptop's check is made, its photo approved, the next one pending",
          r["status"] == "approved" and r["later"] == "pending" and len(r["samples"]) == 2, r)
    cid = r["cid"]
    r = w.run("pc", f"""
        import Sync, Photo_Checks, Violations
        from Json_Files import write_json
        Sync.migrate()
        write_json(Violations.PATH, {{"tracking_start": "2026-12-01", "violations": []}})
        check = Photo_Checks.find_check({cid!r})
        calls = []
        Photo_Checks.judge(datetime(2026, 12, 13, 0, 10))
        retried = Photo_Checks.retry_pending(datetime(2026, 12, 13, 9), check_fn=lambda *a: calls.append(a) or Verdict(True))
        sample = Photo_Checks.sample_path(check["good_sample"])
        out(found=check is not None and check["label"] == "#1", sample=os.path.isfile(sample),
            keys=sorted(v["key"] for v in Violations.recent()), retried=len(calls))
    """)
    check("the PC sees the laptop's check and its example photos", r["found"] and r["sample"], r)
    check("the PC records only 12/12 (12/10 approved, 12/11 waiting for Claude on the laptop)",
          r["keys"] == [f"photo-check-{cid}-2026-12-12-2026-12-12"], r)
    check("the PC never retries the laptop's pending photo", r["retried"] == 0, r)


def test_subgoals():
    print("long-term goal 1: set on one machine, proven on the other")
    w = World("subgoals")
    w.run("pc", """
        import Sync, Long_Term_Goals
        Sync.migrate()
        Long_Term_Goals.set_subgoal("Example subgoal 1", date(2026, 12, 8), datetime(2026, 12, 6, 9))
        out()
    """)
    r = w.run("laptop", """
        import Sync, Long_Term_Goals
        Sync.migrate()
        goal = Long_Term_Goals.load_goal()
        try:
            Long_Term_Goals.set_subgoal("Example subgoal X", date(2026, 12, 8), datetime(2026, 12, 6, 10)); refused = False
        except ValueError:
            refused = True
        proof = os.path.join(os.environ["ACTIVITY_TRACKER_DATA_DIR"], "proof.png")
        open(proof, "wb").write(b"image")
        ok, _ = Long_Term_Goals.submit_proof(proof, datetime(2026, 12, 7, 15), check=lambda *a: Verdict(True))
        out(current=goal["current"]["name"], number=goal["current"]["number"], refused=refused, ok=ok,
            proofs=os.listdir(Long_Term_Goals.PROOFS_DIR))
    """)
    check("the laptop sees the PC's subgoal", r["current"] == "Example subgoal 1" and r["number"] == 1, r)
    check("the laptop can't set a second current subgoal", r["refused"], r)
    check("proof on the laptop is accepted and its image copied to the sync folder", r["ok"] and len(r["proofs"]) == 1, r)
    r = w.run("pc", """
        import Long_Term_Goals
        goal = Long_Term_Goals.load_goal()
        done = goal["done"]
        Long_Term_Goals.set_subgoal("Example subgoal 2", date(2026, 12, 9), datetime(2026, 12, 7, 16))
        after = Long_Term_Goals.load_goal()
        out(done=[s["number"] for s in done], current=goal["current"], proof=os.path.exists(Long_Term_Goals.proof_image_path(done[0])),
            next=after["current"]["number"], done_after=[s["number"] for s in after["done"]])
    """)
    check("the PC sees subgoal 1 done (the laptop's copy beats its own not-done copy)",
          r["done"] == [1] and r["current"] is None, r)
    check("the PC can open the proof image from the laptop's folder", r["proof"], r)
    check("the next subgoal set on the PC is number 2", r["next"] == 2 and r["done_after"] == [1], r)
    r = w.run("pc", """
        import Long_Term_Goals
        proof = os.path.join(os.environ["ACTIVITY_TRACKER_DATA_DIR"], "proof.png")
        open(proof, "wb").write(b"image")
        rejected, _ = Long_Term_Goals.submit_proof(proof, datetime(2026, 12, 8, 9), check=lambda *a: Verdict(False))
        still = Long_Term_Goals.load_goal()["current"]
        ok, message = Long_Term_Goals.submit_proof(proof, datetime(2026, 12, 8, 10), check=lambda *a: Verdict(True))
        out(rejected=rejected, still=still and still["number"], ok=ok, message=message)
    """)
    check("an image Claude rejects doesn't finish the subgoal", not r["rejected"] and r["still"] == 2, r)
    check("one it accepts does", r["ok"] and "Subgoal 2 is done" in r["message"], r)
    r = w.run("laptop", """
        import Long_Term_Goals
        goal = Long_Term_Goals.load_goal()
        last = goal["done"][-1]
        out(current=goal["current"], done=[s["number"] for s in goal["done"]],
            image=os.path.exists(Long_Term_Goals.proof_image_path(last)), at=last["completed_at"].isoformat(),
            next=Long_Term_Goals.next_subgoal_deadline(goal).isoformat())
    """)
    check("the laptop sees the subgoal done on the PC, and its image", r["current"] is None and r["done"] == [1, 2]
          and r["image"], r)
    check("that starts the 24 hours for the next one", r["at"] == "2026-12-08T10:00:00"
          and r["next"] == "2026-12-09T10:00:00", r)


def test_violations_and_report():
    print("violations: one pool, one report")
    w = World("violations")
    w.run("pc", """
        import Sync, Violations
        from Json_Files import write_json
        Sync.migrate()
        write_json(Violations.PATH, {"tracking_start": "2026-11-25", "violations": []})
        Violations.record(Violations.APP_CLOSED, "pc-1", "the PC thing", datetime(2026, 12, 5, 14), now=datetime(2026, 12, 5, 14))
        Violations.record(Violations.WORK, "shared", "a shared thing", datetime(2026, 12, 5, 15), now=datetime(2026, 12, 5, 15))
        out()
    """)
    r = w.run("laptop", """
        import Sync, Violations
        from Json_Files import write_json
        Sync.migrate()
        write_json(Violations.PATH, {"tracking_start": "2026-11-28", "violations": []})
        dup = Violations.record(Violations.WORK, "shared", "a shared thing", datetime(2026, 12, 5, 15))
        new = Violations.record(Violations.UPDATE_WINDOW, "laptop-1", "the laptop thing", datetime(2026, 12, 5, 16))
        out(dup=dup, new=new, waiting=sorted(v["key"] for v in Violations.waiting()), start=str(Violations.tracking_start()))
    """)
    check("a key the PC already has isn't recorded again on the laptop", r["dup"] is False and r["new"] is True, r)
    check("both machines' violations wait for one report", r["waiting"] == ["laptop-1", "pc-1", "shared"], r)
    check("tracking_start is the earlier one", r["start"] == "2026-11-25", r)
    r = w.run("pc", """
        import Violations
        sent = []
        ok = Violations.send_due_report(datetime(2026, 12, 6, 9, 0, 30), send=lambda t: (sent.append(t), (True, ""))[1],
                                        push=lambda *a: None)
        out(ok=ok, n=len(sent), text=sent[0] if sent else "")
    """)
    check("the PC sends one report with all three", r["ok"] and r["n"] == 1 and all(
        t in r["text"] for t in ("the PC thing", "a shared thing", "the laptop thing")), r)
    r = w.run("laptop", """
        import Violations
        sent = []
        ok = Violations.send_due_report(datetime(2026, 12, 6, 9, 20), send=lambda t: (sent.append(t), (True, ""))[1],
                                        push=lambda *a: None)
        out(ok=ok, n=len(sent), statuses=sorted({v["status"] for v in Violations.recent()}),
            last=Violations.last_report()[1]["sent_at"] is not None)
    """)
    check("the laptop sees everything sent and doesn't send again", not r["ok"] and r["n"] == 0
          and r["statuses"] == ["sent"] and r["last"], r)


def test_lead_and_wait():
    print("lead machine and startup wait")
    w = World("lead")
    for device in ("pc", "laptop"):
        w.run(device, "import Sync\nSync.migrate()\nout()")
    r = w.run("laptop", """
        import Sync
        from Json_Files import write_json
        now = datetime(2026, 12, 6, 9, 0)
        alone = Sync.is_lead(now)
        write_json(Sync.path_for("pc", Sync.STATUS), {"last_alive": (now - timedelta(minutes=3)).isoformat()})
        Sync._peer_cache.clear()
        pc_fresh = Sync.is_lead(now)
        stale = Sync.is_lead(now + timedelta(minutes=20))
        Sync.mark_started(now)
        out(alone=alone, pc_fresh=pc_fresh, stale=stale, wait1=Sync.settled(now + timedelta(minutes=1)),
            wait6=Sync.settled(now + timedelta(minutes=6)), judge=Sync.can_judge(now + timedelta(minutes=20, seconds=1)))
    """)
    check("the laptop leads while it's alone or the PC isn't alive", r["alone"] and r["stale"], r)
    check("the laptop doesn't lead while the PC's status is fresh", r["pc_fresh"] is False, r)
    check("startup wait: not yet after 1 min, done after 6 min", r["wait1"] is False and r["wait6"] is True, r)
    check("after the wait, with the PC gone quiet, the laptop judges", r["judge"] is True, r)
    r = w.run("pc", """
        import Sync
        from Json_Files import write_json
        now = datetime(2026, 12, 6, 9, 0)
        write_json(Sync.path_for("laptop", Sync.STATUS), {"last_alive": now.isoformat()})
        out(lead=Sync.is_lead(now))
    """)
    check("the PC always leads", r["lead"], r)
    w2 = World("lead_alone")
    r = w2.run("laptop", """
        import Sync
        Sync.migrate()
        Sync.mark_started(datetime(2026, 12, 6, 9))
        out(lead=Sync.is_lead(datetime(2026, 12, 6, 9)), settled=Sync.settled(datetime(2026, 12, 6, 9)))
    """)
    check("a machine alone always leads and doesn't wait", r["lead"] and r["settled"], r)


def test_report_waits_for_drive():
    print("the report waits for Google Drive, and Drive gets a minute after it")
    w = World("report_drive")
    for device in ("pc", "laptop"):
        w.run(device, "import Sync\nSync.migrate()\nout()")
    code = """
        import Accountability, Report_Wake, Sync, Violations
        class UI:
            def __init__(self): self.calls = []
            def __getattr__(self, name): return name
            def call(self, method, *args): self.calls.append([method, *args])
        ui = UI()
        a = Accountability.Accountability(ui, None)
        sent, ok, running = [], [True], [False]
        Violations.Discord_Notifier.send_message = lambda t: (ui.calls.append(["SEND"]), sent.append(t), (ok[0], ""))[2]
        Violations.send_long_push = lambda *x: None
        Violations._send_copy_to_user = lambda t: (True, "")
        Sync.drive_running = lambda: running[0]
        day = datetime.now().replace(hour=0, minute=0, second=0, microsecond=0)
        t = lambda h, m=0, s=0: day + timedelta(hours=h, minutes=m, seconds=s)
        Violations.record(Violations.WORK, "k1", "text 1", t(0), now=t(0, 5), notify=False)
        def step(when):
            a._send_report(when, Sync.drive_ready(when))
            return len(sent)
        Sync.mark_started(t(9))
        steps = [step(t(9, 10))]
        running[0] = True
        steps += [step(t(9, 11)), step(t(9, 11, 59))]
        running[0] = False
        steps.append(step(t(9, 12)))
        running[0] = True
        steps.append(step(t(9, 13)))
        Sync.mark_started(t(9, 13, 30))
        steps.append(step(t(9, 14, 10)))
        ok[0] = False
        failed = step(t(9, 15, 10)); failed_calls = ui.calls[:]; ui.calls.clear()
        held_after_failure = Violations.syncing_report(datetime.now())
        ok[0] = True
        steps2 = step(t(9, 50)); calls = ui.calls[:]
        real = datetime.now()
        holds = [Report_Wake.tick(real + timedelta(seconds=s), set_state=lambda x: False) if s == 5 else
                 Violations.syncing_report(real + timedelta(seconds=s)) for s in (5, 55, 65)]
        out(steps=steps, failed=failed, failed_calls=failed_calls, held_after_failure=held_after_failure,
            total=steps2, calls=calls, holds=holds)
    """
    r = w.run("laptop", code)
    check("not sent while Drive is off, up under a minute, restarted, or just after a wake", r["steps"] == [0] * 6, r)
    check("sent once Drive has been up for a minute", r["failed"] == 1, r)
    check("a failed send closes the popup and doesn't hold the computer awake",
          r["failed_calls"] == [["show_report_sending"], ["SEND"], ["close_report_sending"]]
          and not r["held_after_failure"], r)
    check("the popup is up before the send and told to stay a minute after it", r["total"] == 2
          and r["calls"] == [["show_report_sending"], ["SEND"], ["report_sent", 60]], r)
    check("the computer is held awake for that minute, then let go", r["holds"] == [True, True, False], r)
    r = w.run("pc", """
        import Sync
        out(ready=Sync.drive_ready(datetime.now()))
    """, sync=False)
    check("sync off: Drive isn't needed", r["ready"], r)


def test_last_check():
    print("the last check before sending")
    w = World("last_check")
    setup = """
        import Sync, Work_Goals, Work_Mode, Violations
        from Json_Files import write_json
        Sync.migrate()
        def add(start, end):
            s, e = datetime.fromisoformat(start), datetime.fromisoformat(end)
            Work_Mode._append_csv(Work_Mode.TIME_LOG_PATH, Work_Mode.TIME_COLUMNS,
                [[s.date().isoformat(), start, end, (e - s).total_seconds(), "s"]])
    """
    w.run("pc", setup + """
        write_json(Violations.PATH, {"tracking_start": "2026-12-04", "violations": []})
        Work_Goals.set_goal(date(2026, 12, 4), 3, datetime(2026, 12, 3, 20))
        Work_Goals.set_goal(date(2026, 12, 5), 3, datetime(2026, 12, 4, 20))
        add("2026-12-04T09:00:00", "2026-12-04T11:00:00")
        add("2026-12-05T09:00:00", "2026-12-05T10:00:00")
        Work_Goals.judge(datetime(2026, 12, 6, 1, 0))
        out(keys=sorted(v["key"] for v in Violations.waiting()))
    """)
    w.run("laptop", setup + """
        add("2026-12-04T13:00:00", "2026-12-04T14:30:00")   # 12/4 now 3.5h: met
        add("2026-12-05T13:00:00", "2026-12-05T13:30:00")   # 12/5 now 1.5h: still missed
        out()
    """)
    r = w.run("pc", """
        import Violations
        sent, pushed = [], []
        ok = Violations.send_due_report(datetime(2026, 12, 6, 9, 1), send=lambda t: (sent.append(t), (True, ""))[1],
                                        push=lambda t, *a: pushed.append(t))
        statuses = {v["key"]: v["status"] for v in Violations.recent()}
        sent_again = Violations.send_due_report(datetime(2026, 12, 7, 9, 1), send=lambda t: (sent.append(t), (True, ""))[1],
                                                push=lambda t, *a: None)
        out(ok=ok, text=sent[0] if sent else "", pushed=pushed, statuses=statuses, sent_again=sent_again)
    """)
    check("12/4's missed goal is withdrawn (the laptop's time arrived late)",
          r["statuses"].get("work-goal-2026-12-04") == "withdrawn" and "12/4" not in r["text"], r)
    check("12/5's goal still missed goes out, with the updated time", "1h 30m of 3h 00m" in r["text"], r["text"])
    check("the phone gets a note about the withdrawn one", any("Taken out" in p and "12/4" in p for p in r["pushed"]), r)
    check("a withdrawn violation never comes back", r["sent_again"] is False
          and r["statuses"].get("work-goal-2026-12-04") == "withdrawn", r)


def test_synced_late():
    print('"synced late"')
    w = World("synced_late")
    for device in ("pc", "laptop"):
        w.run(device, "import Sync\nSync.migrate()\nout()")
    code = """
        import Sync, Sync_Checks, Violations
        from Json_Files import write_json
        def laptop_days(*days):
            write_json(Sync.path_for("laptop", Sync.STATUS), {"last_alive": "2026-12-10T12:00:00",
                       "days": {d: {"first": d + "T08:00:00", "last": d + "T20:00:00"} for d in days}})
            Sync._peer_cache.clear()
        def at(text, connected=True):
            Sync_Checks.check(datetime.fromisoformat(text), connected=connected, warn=lambda t: None)
        def late():
            return sorted(v["key"] for v in Violations.recent() if v["section"] == Violations.SYNC_LATE)
    """
    r = w.run("pc", code + """
        laptop_days("2026-12-01")
        at("2026-12-01T21:00:00")          # on time
        laptop_days("2026-12-01", "2026-12-02")
        at("2026-12-02T21:00:00")          # on time
        on_time = late()
        at("2026-12-05T01:00:00")          # 12/3's data isn't here 25h after 12/3 ended... and it ran on 12/3:
        laptop_days("2026-12-01", "2026-12-02", "2026-12-03", "2026-12-04")
        at("2026-12-05T10:00:00")          # ...here it is: late (12/4's isn't: within 24h)
        out(on_time=on_time, late=late(), text=[v["text"] for v in Violations.recent()])
    """)
    check("data that arrives in time isn't reported", r["on_time"] == [], r)
    check("data that arrived over a day late is reported once", r["late"] == ["sync_late:laptop:2026-12-03"]
          and "didn't sync for 1 day" in r["text"][0], r)
    w = World("synced_late_off")
    for device in ("pc", "laptop"):
        w.run(device, "import Sync\nSync.migrate()\nout()")
    r = w.run("pc", code + """
        laptop_days("2026-12-01")
        at("2026-12-01T21:00:00")
        # the PC is off from 12/1 night to 12/6; the laptop's days arrive while it's off
        laptop_days("2026-12-01", "2026-12-02", "2026-12-03", "2026-12-04")
        at("2026-12-06T10:00:00")
        first = late()
        # then the PC runs offline (no internet) for days: those checks aren't "connected", so when the laptop's
        # days show up it can't blame the laptop for its own gap
        at("2026-12-08T09:00:00", connected=False)
        at("2026-12-09T09:00:00", connected=False)
        laptop_days("2026-12-01", "2026-12-02", "2026-12-03", "2026-12-04", "2026-12-05", "2026-12-06")
        at("2026-12-09T10:00:00")
        out(first=first, after=late())
    """)
    check("the observer was off: nothing is reported", r["first"] == [], r)
    check("the observer was offline: nothing is reported", r["after"] == [], r)
    w = World("synced_late_many")
    for device in ("pc", "laptop"):
        w.run(device, "import Sync\nSync.migrate()\nout()")
    r = w.run("pc", code + """
        laptop_days("2026-12-01")
        at("2026-12-01T21:00:00")
        for day in range(2, 7):
            at(f"2026-12-0{day}T12:00:00")
        laptop_days("2026-12-01", "2026-12-02", "2026-12-03", "2026-12-04", "2026-12-05")
        at("2026-12-07T12:00:00")
        out(late=late(), text=[v["text"] for v in Violations.recent()])
    """)
    check("several late days = one violation with the count", r["late"] == ["sync_late:laptop:2026-12-02"]
          and "didn't sync for 3 days" in r["text"][0], r)


def test_went_silent():
    print('"went silent"')
    w = World("silent")
    for device in ("pc", "laptop"):
        w.run(device, "import Sync\nSync.migrate()\nout()")
    r = w.run("pc", """
        import Sync, Sync_Checks, Violations
        from Json_Files import write_json
        T0 = datetime(2026, 12, 1, 18, 0)
        def alive(t):
            write_json(Sync.path_for("laptop", Sync.STATUS), {"last_alive": t.isoformat(), "days": {}})
            Sync._peer_cache.clear()
        def at(t, connected=True):
            got = []
            Sync_Checks.check(t, connected=connected, warn=got.append)
            return got
        alive(T0)
        log = {}
        log["4.9d"] = at(T0 + timedelta(days=4.9))
        log["5d offline"] = at(T0 + timedelta(days=5, minutes=1), connected=False)
        log["5d"] = at(T0 + timedelta(days=5, minutes=2))
        log["5.5d"] = at(T0 + timedelta(days=5.5))
        log["6d"] = at(T0 + timedelta(days=6, minutes=1))
        log["6.5d"] = at(T0 + timedelta(days=6.5))
        log["7d"] = at(T0 + timedelta(days=7, minutes=1))
        log["8d"] = at(T0 + timedelta(days=8))
        silent = sorted(v["key"] for v in Violations.recent() if v["section"] == Violations.WENT_SILENT)
        T1 = T0 + timedelta(days=8, hours=1)
        alive(T1)
        log["back"] = at(T1 + timedelta(hours=1))
        log["5d again"] = at(T1 + timedelta(days=5, minutes=1))
        out(log=log, silent=silent, text=[v["text"] for v in Violations.recent()])
    """)
    log = r["log"]
    check("no warning before 5 days, and none while offline", log["4.9d"] == [] and log["5d offline"] == [], log)
    check("a warning at 5 days, with the deadline", len(log["5d"]) == 1 and "5 days" in log["5d"][0]
          and "Tue 12/8 at 6:00 PM" in log["5d"][0], log["5d"])
    check("a warning at 6 days", len(log["6d"]) == 1 and "6 days" in log["6d"][0], log)
    check("warnings don't repeat", log["5.5d"] == [] and log["6.5d"] == [] and log["7d"] == [] and log["8d"] == [], log)
    check("the violation at 7 days, once", r["silent"] == ["went_silent:laptop:2026-12-01T18:00:00"], r)
    check("checking in again resets it (warned again in the next silent stretch)",
          log["back"] == [] and len(log["5d again"]) == 1, log)
    w = World("silent_alone")
    r = w.run("pc", """
        import Sync, Sync_Checks
        Sync.migrate()
        out(got=Sync_Checks.check(datetime(2026, 12, 20), connected=True, warn=lambda t: None))
    """)
    check("no other machine: no warnings", r["got"] == [], r)


def test_bad_peer_files():
    print("unreadable / half-written files from the other machine")
    w = World("bad_files")
    for device in ("pc", "laptop"):
        w.run(device, "import Sync\nSync.migrate()\nout()")
    w.run("laptop", """
        import Violations
        Violations.record(Violations.WORK, "laptop-1", "x", datetime(2026, 12, 5), now=datetime(2026, 12, 5))
        out()
    """)
    r = w.run("pc", """
        import Sync, Violations, Work_Goals, Photo_Checks, Long_Term_Goals, Work_Mode
        first = [v["key"] for v in Violations.recent()]
        for name in (Sync.VIOLATIONS, Sync.STATUS, Sync.WORK_GOALS, Sync.FREE_PASSES, Sync.PHOTO_CHECKS,
                     Sync.PHOTO_CHECK_SUBMISSIONS, Sync.GOALS):
            with open(Sync.path_for("laptop", name), "w") as f:
                f.write('{"violations": [{"key": "lap')   # half-downloaded
        with open(Sync.path_for("laptop", Sync.TIME_LOG), "wb") as f:
            f.write(b"\\xff\\xfe garbage")
        kept = [v["key"] for v in Violations.recent()]
        Work_Goals.load_plans(); Work_Goals.free_pass_days(); Photo_Checks.submissions(); Photo_Checks.load_checks()
        Long_Term_Goals.load_goal()
        Work_Mode.worked_seconds_by_day(); Sync.is_lead(datetime.now())
        out(first=first, kept=kept)
    """)
    check("a half-written file keeps the last good version (in the same run)", r["first"] == r["kept"] == ["laptop-1"], r)
    r = w.run("pc", """
        import Sync, Violations, Work_Goals, Photo_Checks, Long_Term_Goals, Work_Mode
        out(checks=len(Photo_Checks.load_checks()), keys=[v["key"] for v in Violations.recent()], goal=Long_Term_Goals.load_goal() is not None,
            worked=Work_Mode.worked_seconds_by_day(), lead=Sync.is_lead(datetime.now()))
    """)
    check("a fresh start with broken files: treated as empty, nothing crashes", r["keys"] == [] and r["goal"]
          and r["lead"], r)


def main():
    shutil.rmtree(SCRATCH, ignore_errors=True)
    tests = [test_sync_off, test_locations_file, test_migration, test_work_time, test_goals_rules, test_photo_checks,
             test_subgoals, test_violations_and_report, test_lead_and_wait, test_report_waits_for_drive, test_last_check, test_synced_late,
             test_went_silent, test_bad_peer_files]
    only = sys.argv[1:]
    for test in tests:
        if only and test.__name__ not in only:
            continue
        try:
            test()
        except Exception as e:
            check(f"{test.__name__} ran", False, e)
    failed = results.count(False)
    print(f"\n{len(results) - failed} passed, {failed} failed")
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
