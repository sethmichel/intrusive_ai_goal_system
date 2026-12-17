"""
The work mode allow list's matching (monitoring_system/Work_Allow_List.py), mainly v1.8's Reddit communities: one
subreddit allowed (feed, posts, any reddit.com subdomain), the rest of Reddit still blocked, written as a community
name, r/<name>, its URL, or a Websites entry with the path. Plus the older rules next to it (a site's subdomains,
a path prefix, YouTube videos and playlists).

    python Tests/test_allow_list.py

Nothing is read from or written to disk: the list is built in memory.
"""
import os
import sys

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
for k in [k for k in os.environ if k.startswith("ACTIVITY_TRACKER_")]:
    del os.environ[k]
sys.path.insert(0, os.path.join(REPO, "monitoring_system"))

from Work_Allow_List import AllowList, reddit_community  # noqa: E402

results = []


def check(name, ok, detail=""):
    results.append(ok)
    print(f"  [{'PASS' if ok else 'FAIL'}] {name}{(' -- ' + str(detail)) if detail and not ok else ''}")


print("naming a community")
for entry, want in (("examplesub", "examplesub"), ("r/ExampleSub", "examplesub"), ("/r/examplesub/", "examplesub"),
                    ("https://www.reddit.com/r/ExampleSub/", "examplesub"),
                    ("https://old.reddit.com/r/examplesub/comments/abc123/a_post/", "examplesub"),
                    ("reddit.com/r/example_sub2", "example_sub2"),
                    ("reddit.com/user/someone", None), ("r/", None), ("", None), ("bad name!", None)):
    check(f"{entry!r} -> {want}", reddit_community(entry) == want, reddit_community(entry))

print("Reddit Communities")
allow = AllowList({"Reddit Communities": {"ExampleSub": "for work", "https://www.reddit.com/r/othersub/": ""}})
for url, want in (
        ("https://www.reddit.com/r/examplesub/", True),
        ("https://www.reddit.com/r/ExampleSub/comments/1ye5dbw/a_post_title/", True),
        ("https://old.reddit.com/r/examplesub/comments/1ye5dbw/", True),
        ("https://reddit.com/r/examplesub/wiki/index", True),
        ("https://www.reddit.com/r/othersub/top/?t=week", True),
        ("https://www.reddit.com/r/examplesubmore/", False),
        ("https://www.reddit.com/r/somethingelse/comments/abc/", False),
        ("https://www.reddit.com/", False),
        ("https://www.reddit.com/r/popular/", False),
        ("https://www.reddit.com/user/someone/", False),
        ("https://example.com/r/examplesub/", False)):
    check(f"{'allowed' if want else 'blocked'}: {url}", allow.allows_url(url) == want)
check("a list instead of an object works too", AllowList({"Reddit Communities": ["examplesub"]}).allows_url(
    "https://www.reddit.com/r/examplesub/comments/x/"))
check("an empty section allows no Reddit", not AllowList({"Reddit Communities": {}}).allows_url(
    "https://www.reddit.com/r/examplesub/"))
check("a Websites path entry does the same", AllowList({"Websites": {"https://www.reddit.com/r/ExampleSub/": ""}})
      .allows_url("https://www.reddit.com/r/examplesub/comments/x/y/"))

print("the older rules")
allow = AllowList({"Websites": {"example.com": "", "example.org/docs": ""},
                   "YouTube Videos": {"exampleVid01": ""}, "YouTube Playlists": {"PLexampleList": ""}})
check("a site and its subdomains", allow.allows_url("https://docs.example.com/x"))
check("a path prefix", allow.allows_url("https://example.org/docs/page") and
      not allow.allows_url("https://example.org/blog"))
check("an allowed video", allow.allows_url("https://www.youtube.com/watch?v=exampleVid01&t=22s"))
check("a video from an allowed playlist", allow.allows_url(
    "https://www.youtube.com/watch?v=other&list=PLexampleList&index=6"))
check("another video", not allow.allows_url("https://www.youtube.com/watch?v=other"))

print()
print(f"{sum(results)} of {len(results)} passed")
