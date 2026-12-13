// Fills in blocked.html from its ?reason=...&url=...&title=...&detail=... query (set by background.js). A separate file
// because extension pages can't run inline scripts.
const params = new URLSearchParams(location.search);
if (params.get("reason") === "work_mode") {
  document.title = "Blocked by work mode";
  document.getElementById("title").textContent = "Blocked by work mode";
  document.getElementById("detail").textContent =
    "Work mode only allows sites on your allow list. If you need this one for work, add it to the " +
    "allow list while work mode is off.";
  document.getElementById("url").textContent = params.get("url") || "";
}
// the tracker's own words, when it sent any (e.g. "youtube": the morning YouTube time is used up)
if (params.get("title")) {
  document.title = params.get("title");
  document.getElementById("title").textContent = params.get("title");
  document.getElementById("detail").textContent = params.get("detail") || "";
}
