"""Monthly follower update, using Bright Data's profile scrapers.

  python update.py            fetch new counts, then rebuild data/data.js
  python update.py --dry-run  show what would be fetched (no requests, no key)
  python update.py --build    only rebuild data/data.js, e.g. after editing a CSV or players.json

Needs the BRIGHTDATA_API_KEY environment variable for a real update.
Standard library only.
"""
import argparse
import csv
import datetime as dt
import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parent
PLAYERS = ROOT / "players.json"
HISTORY = ROOT / "data" / "history.csv"
DATA_JS = ROOT / "data" / "data.js"
FIELDS = ["date", "player", "platform", "followers", "source"]
SOURCE = "api"
MAX_CHANGE = 0.4  # per month since the last count; bigger moves usually mean a wrong account
MAX_LOOKUPS = 1000  # safety stop, far below the 5,000 free records a month
POLL_SECONDS = 15
MAX_WAIT_SECONDS = 30 * 60

API = "https://api.brightdata.com/datasets/v3"
# platform: (Bright Data dataset, profile address)
PLATFORMS = {
    "instagram": ("gd_l1vikfch901nx3by4", "https://www.instagram.com/{}"),
    "x": ("gd_lwxmeb2u1cniijd7t4", "https://x.com/{}"),
    "tiktok": ("gd_l1villgoiiidt09ci", "https://www.tiktok.com/@{}"),
}


def clean_key(text):
    """Remove quotes and a leading "Bearer"; stop with advice if it still can't be a key. Never prints it."""
    key = text.strip().strip("\"'“”‘’").strip()
    if key.lower().startswith("bearer "):
        key = key[7:].strip()
    if not key:
        sys.exit("Set the BRIGHTDATA_API_KEY environment variable first (see README.md).")
    if "*" in key or "•" in key or "..." in key or "…" in key:
        sys.exit("That is the hidden version of the key. Bright Data shows the full key only once, "
                 "so make a new one and copy it then.")
    if not all(c.isascii() and (c.isalnum() or c in "-_.") for c in key):
        sys.exit(f"The key contains a space or symbol that can't be part of it ({len(key)} characters were entered). "
                 "Copy only the key itself and set it again.")
    return key


def call(path, key, params, body=None):
    """Return (HTTP status, decoded JSON)."""
    request = urllib.request.Request(
        f"{API}/{path}?{urllib.parse.urlencode(params)}",
        data=None if body is None else json.dumps(body).encode(),
        headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json",
                 "User-Agent": "follower-chart/1.0"})
    for attempt in range(3):
        try:
            with urllib.request.urlopen(request, timeout=120) as response:
                return response.status, json.load(response)
        except urllib.error.HTTPError as error:
            if error.code == 409 and body is None:  # results not ready yet
                return 409, None
            # Starting a collection is never repeated, so nothing is paid for twice.
            if body is not None or error.code < 500 or attempt == 2:
                detail = error.read(300).decode("utf-8", "replace").strip()
                raise RuntimeError(f"HTTP {error.code} {detail}") from None
        except (urllib.error.URLError, TimeoutError):
            if body is not None or attempt == 2:
                raise
        time.sleep(POLL_SECONDS)


def collect(platform, handles, key):
    """Ask for all of one platform's profiles in a single job and wait for the results."""
    dataset, address = PLATFORMS[platform]
    _, started = call("trigger", key,
                      {"dataset_id": dataset, "include_errors": "true", "format": "json", "limit_per_input": 1},
                      [{"url": address.format(h)} for h in handles])
    snapshot = started["snapshot_id"]
    deadline = time.monotonic() + MAX_WAIT_SECONDS
    while time.monotonic() < deadline:
        _, progress = call(f"progress/{snapshot}", key, {})
        if progress["status"] in ("failed", "canceled"):
            raise RuntimeError(f"collection {progress['status']}: {progress.get('error_message', 'no reason given')}")
        if progress["status"] == "ready":
            status, records = call(f"snapshot/{snapshot}", key, {"format": "json"})
            if status == 200 and isinstance(records, list):
                return records
        time.sleep(POLL_SECONDS)
    raise RuntimeError(f"collection {snapshot} was not ready after {MAX_WAIT_SECONDS // 60} minutes")


def handle_in(url):
    path = urllib.parse.urlparse(str(url or "")).path.strip("/")
    return path.split("/")[0].lstrip("@").lower()


def read_records(records, handles):
    """Match records to handles. Returns ({handle: count}, {handle: problem})."""
    wanted = {h.lower(): h for h in handles}
    counts, problems = {}, {}
    for record in records:
        asked = record.get("input")
        candidates = [handle_in(asked.get("url")) if isinstance(asked, dict) else "",
                      handle_in(record.get("url")), str(record.get("account") or "").lower()]
        handle = next((wanted[c] for c in candidates if c in wanted), None)
        if handle is None:
            continue
        count = record.get("followers")
        if isinstance(count, (int, float)) and not isinstance(count, bool) and count > 0:
            counts[handle] = int(count)
        else:
            problems[handle] = record.get("error") or record.get("error_code") or f"no follower count ({count!r})"
    for handle in handles:
        if handle not in counts:
            problems.setdefault(handle, "missing from the results")
    return counts, {h: p for h, p in problems.items() if h not in counts}


def read_history():
    with HISTORY.open(encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


def write_atomic(path, text):
    temp = path.with_suffix(path.suffix + ".tmp")
    temp.write_text(text, encoding="utf-8", newline="\n")
    os.replace(temp, path)


def write_history(rows):
    rows.sort(key=lambda r: (r["date"], r["player"], r["platform"]))
    lines = [",".join(FIELDS)] + [",".join(str(r[f]) for f in FIELDS) for r in rows]
    write_atomic(HISTORY, "\n".join(lines) + "\n")


def build(players, rows):
    known = {p["id"] for p in players}
    clean = []
    for number, r in enumerate(rows, 2):
        dt.date.fromisoformat(r["date"])
        if r["platform"] not in PLATFORMS:
            sys.exit(f"history.csv line {number}: unknown platform {r['platform']!r}")
        if r["player"] in known:
            clean.append([r["date"], r["player"], r["platform"], int(r["followers"]), r["source"]])
    payload = {"players": [{**{k: p[k] for k in ("id", "name", "tour", "country")}, "active": p.get("active", True),
                            "born": p.get("born")}
                           for p in players],
               "history": clean}
    write_atomic(DATA_JS, "window.FOLLOWER_DATA = " + json.dumps(payload, ensure_ascii=False) + ";\n")


def merge(rows, results, today):
    """Add results to rows. Returns (rows, accepted, warnings). Re-running on one day replaces that day."""
    latest = {}
    for r in sorted(rows, key=lambda r: r["date"]):
        if r["source"] == SOURCE and r["date"] < today:
            latest[r["player"], r["platform"]] = r
    accepted, warnings = {}, []
    for (player, platform), count in results.items():
        old = latest.get((player, platform))
        if old:
            days = (dt.date.fromisoformat(today) - dt.date.fromisoformat(old["date"])).days
            before = int(old["followers"])
            if abs(count - before) / before > MAX_CHANGE * max(1, days / 30):
                warnings.append(f"{player} {platform}: {before:,} -> {count:,} looks wrong, skipped")
                continue
        accepted[player, platform] = count
    kept = [r for r in rows if not (r["source"] == SOURCE and r["date"] == today
                                    and (r["player"], r["platform"]) in accepted)]
    kept += [dict(date=today, player=p, platform=s, followers=n, source=SOURCE) for (p, s), n in accepted.items()]
    return kept, len(accepted), warnings


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--build", action="store_true")
    args = parser.parse_args()
    players = json.loads(PLAYERS.read_text(encoding="utf-8"))
    rows = read_history()
    if args.build:
        build(players, rows)
        print(f"Rebuilt {DATA_JS.relative_to(ROOT)}")
        return

    owners = {s: {p["handles"][s]: p["id"] for p in players if p["handles"].get(s)} for s in PLATFORMS}
    total = sum(map(len, owners.values()))
    if args.dry_run:
        for platform, accounts in owners.items():
            for handle in accounts:
                print("  " + PLATFORMS[platform][1].format(handle))
        print(f"{total} lookups for {len(players)} players")
        return
    if total > MAX_LOOKUPS:
        sys.exit(f"{total} lookups is over the safety limit of {MAX_LOOKUPS}. Nothing was fetched.")
    key = clean_key(os.environ.get("BRIGHTDATA_API_KEY", ""))

    def run(platform):
        accounts = owners[platform]
        if not accounts:
            return {}, [], False
        try:
            counts, bad = read_records(collect(platform, list(accounts), key), list(accounts))
        except Exception as error:  # one platform's trouble must not lose the others
            return {}, [f"{platform}: {error}"], True
        return ({(accounts[h], platform): n for h, n in counts.items()},
                [f"{accounts[h]} {platform} ({h}): {why}" for h, why in bad.items()], not counts)

    print(f"Looking up {total} accounts. This can take several minutes.")
    results, problems, broken = {}, [], []
    with ThreadPoolExecutor(max_workers=len(PLATFORMS)) as pool:
        for platform, (counts, messages, failed) in zip(PLATFORMS, pool.map(run, PLATFORMS)):
            results.update(counts)
            problems += messages
            if failed:
                broken.append(platform)

    rows, accepted, warnings = merge(rows, results, dt.date.today().isoformat())
    if accepted:
        write_history(rows)
        build(players, rows)
    print(f"Updated {accepted} of {total}. Any others keep their previous count.")
    for line in problems + warnings:
        print("  !", line)
    if broken:
        sys.exit(f"No counts at all from: {', '.join(broken)}. See the messages above.")


if __name__ == "__main__":
    main()
