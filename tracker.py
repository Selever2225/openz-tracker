import urllib.request, re, json, os, html
from datetime import datetime, timezone

BASE = "https://openz.fr"
HEADERS = {"User-Agent": "Mozilla/5.0 (OpenZ-Diff-Tracker)"}

def fetch(url):
    req = urllib.request.Request(url, headers=HEADERS)
    with urllib.request.urlopen(req, timeout=30) as r:
        return r.read().decode("utf-8", errors="replace")

def parse_bundle():
    index_html = fetch(BASE + "/")
    m = re.search(r'src="(/assets/main-[^"]+\.js)"', index_html)
    if not m:
        raise RuntimeError("Could not find main bundle in index.html")
    main_url = BASE + m.group(1)
    main_js = fetch(main_url)

    # Also fetch all imported asset chunks referenced in main.js
    chunks = {"main": main_js}
    for rel in set(re.findall(r'assets/[a-zA-Z0-9_.-]+\.js', main_js)):
        try:
            chunks[rel] = fetch(f"{BASE}/{rel}")
        except Exception:
            pass

    all_js = "\n".join(chunks.values())

    # 1. Build metadata
    build = {}
    bm = re.search(r'sha:"([^"]+)",branch:"([^"]+)",dirty:(!0|!1|true|false),builtAt:"([^"]+)",mode:"([^"]+)"', all_js)
    if bm:
        build = {"sha": bm.group(1), "branch": bm.group(2), "builtAt": bm.group(4), "mode": bm.group(5)}
    vm = re.search(r'"(Alpha v[\d.]+[^"]*)"', all_js)
    build["version"] = vm.group(1) if vm else "unknown"

    # 2. Extract structured objects by ID / Name patterns
    stats = {}

    # Weapons / Items with numeric fields (damage, fireInterval, magSize, soundRadius, tier, rarity, etc.)
    for m in re.finditer(r'([a-z0-9_]{2,28}):\{([^{}]{10,450})\}', all_js):
        key, body = m.group(1), m.group(2)
        if any(k in body for k in ("damage:", "fireInterval:", "magSize:", "soundRadius:", "maxIntegrity:", "lengthM:", "heightM:", "priority:", "minZoom:", "tint:")):
            fields = {}
            for fm in re.finditer(r'([a-zA-Z0-9_]+):(-?\d+(?:\.\d+)?|"[^"]*")', body):
                fields[fm.group(1)] = fm.group(2).strip('"')
            if fields:
                stats[key] = fields

    # 3. Extract referenced assets (.png, .webp, .mp3, .wav, .m4a)
    assets = sorted(set(re.findall(r'[a-zA-Z0-9_./-]+\.(?:png|webp|mp3|wav|m4a)', all_js)))

    # 4. Extract named POI / Landmark / Route coordinates
    routes = {}
    for rm in re.finditer(r'"([a-z0-9-]+)":\{lengthM:(\d+),heading:(-?[\d.]+),waypoints:\[\[([-\d.]+),([-\d.]+)\]', all_js):
        routes[rm.group(1)] = {"lengthM": rm.group(2), "start": f"{rm.group(4)}, {rm.group(5)}"}

    return {"build": build, "stats": stats, "assets": assets, "routes": routes}

def diff_snapshots(old, new):
    changes = []
    if old.get("build") != new.get("build"):
        changes.append(("Build Version", str(old.get("build")), str(new.get("build"))))

    old_s, new_s = old.get("stats", {}), new.get("stats", {})
    for k in sorted(set(old_s) | set(new_s)):
        if k not in old_s:
            changes.append((f"ADDED: {k}", "—", json.dumps(new_s[k])))
        elif k not in new_s:
            changes.append((f"REMOVED: {k}", json.dumps(old_s[k]), "—"))
        elif old_s[k] != new_s[k]:
            diffs = []
            for fk in sorted(set(old_s[k]) | set(new_s[k])):
                ov, nv = old_s[k].get(fk, "—"), new_s[k].get(fk, "—")
                if ov != nv:
                    diffs.append(f"{fk}: {ov} → {nv}")
            if diffs:
                changes.append((f"CHANGED: {k}", ", ".join(diffs), ""))

    old_a, new_a = set(old.get("assets", [])), set(new.get("assets", []))
    for a in sorted(new_a - old_a):
        changes.append(("NEW ASSET", "—", a))
    for a in sorted(old_a - new_a):
        changes.append(("REMOVED ASSET", a, "—"))

    old_r, new_r = old.get("routes", {}), new.get("routes", {})
    for r in sorted(set(old_r) | set(new_r)):
        if r not in old_r:
            changes.append((f"NEW ROUTE: {r}", "—", str(new_r[r])))
        elif old_r[r] != new_r[r]:
            changes.append((f"CHANGED ROUTE: {r}", str(old_r[r]), str(new_r[r])))

    return changes

def render_html(snap, history):
    now = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    b = snap["build"]
    rows = ""
    for entry in reversed(history[-15:]):
        items = "".join(
            f"<tr><td><b>{html.escape(c[0])}</b></td><td>{html.escape(c[1])}</td><td class='new'>{html.escape(c[2])}</td></tr>"
            for c in entry["changes"]
        ) or "<tr><td colspan='3' class='muted'>No stat or asset changes detected in this check.</td></tr>"
        rows += f"<h2>{html.escape(entry['date'])} — {html.escape(entry['version'])} ({html.escape(entry['sha'])})</h2><table><tr><th>Stat / Item</th><th>Before</th><th>After</th></tr>{items}</table>"

    os.makedirs("docs", exist_ok=True)
    with open("docs/index.html", "w", encoding="utf-8") as f:
        f.write(f"""<!DOCTYPE html>
<html><head><meta charset="utf-8"><title>OpenZ Patch & Stat Diff Tracker</title>
<style>
  body {{ background:#0b0e12; color:#e8e6da; font-family:monospace; max-width:1000px; margin:30px auto; padding:0 16px; }}
  h1 {{ color:#F5C80A; }} h2 {{ color:#66E8B8; margin-top:28px; font-size:15px; }}
  .meta {{ background:#14191f; border:1px solid #26303d; padding:12px; border-radius:6px; margin-bottom:20px; }}
  table {{ width:100%; border-collapse:collapse; margin-bottom:20px; font-size:12px; }}
  th, td {{ border:1px solid #26303d; padding:8px; text-align:left; word-break:break-word; }}
  th {{ background:#161d24; color:#F5C80A; }}
  .new {{ color:#66E8B8; }} .muted {{ color:#7a828e; }}
</style></head><body>
<h1>OPENZ AUTOMATED STAT & PATCH DIFF TRACKER</h1>
<div class="meta">
  <b>Latest Build:</b> {html.escape(b.get('version','?'))} · SHA <code>{html.escape(b.get('sha','?'))}</code> · Built {html.escape(b.get('builtAt','?'))}<br>
  <b>Last Checked:</b> {now} · <b>Tracked Entries:</b> {len(snap['stats'])} objects, {len(snap['assets'])} assets
</div>
{rows}
</body></html>""")

def main():
    os.makedirs("data", exist_ok=True)
    snap_path = "data/latest.json"
    hist_path = "data/history.json"

    old = json.load(open(snap_path, encoding="utf-8")) if os.path.exists(snap_path) else None
    history = json.load(open(hist_path, encoding="utf-8")) if os.path.exists(hist_path) else []
    new = parse_bundle()

    if old is None:
        changes = [("INITIAL BASELINE CAPTURED", f"{len(new['stats'])} objects tracked", f"{len(new['assets'])} assets tracked")]
    else:
        changes = diff_snapshots(old, new)

    if old is None or changes:
        history.append({
            "date": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC"),
            "version": new["build"].get("version", "?"),
            "sha": new["build"].get("sha", "?"),
            "changes": changes
        })
        json.dump(new, open(snap_path, "w", encoding="utf-8"), indent=2)
        json.dump(history, open(hist_path, "w", encoding="utf-8"), indent=2)

    render_html(new, history)

if __name__ == "__main__":
    main()
