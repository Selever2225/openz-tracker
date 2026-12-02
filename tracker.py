import urllib.request, urllib.error, re, json, os, sys
import urllib.request, re, json, os, sys
from datetime import datetime, timezone

BASE = "https://openz.fr"
HEADERS = {"User-Agent": "Mozilla/5.0 (OpenZ-Code-Tracker)"}

def fetch(url):
    req = urllib.request.Request(url, headers=HEADERS)
    with urllib.request.urlopen(req, timeout=30) as r:
        return r.read().decode("utf-8", errors="replace")

def parse_code():
    index_html = fetch(BASE + "/")
    m = re.search(r'src="(/assets/main-[^"]+\.js)"', index_html)
    if not m:
        raise RuntimeError("Could not find main bundle in index.html")
    main_js = fetch(BASE + m.group(1))

    chunks = {"main": main_js}
    for rel in sorted(set(re.findall(r'assets/[a-zA-Z0-9_.-]+\.js', main_js))):
        try:
            chunks[rel] = fetch(f"{BASE}/{rel}")
        except Exception:
            pass

    all_js = "\n".join(chunks.values())

    build = {}
    bm = re.search(r'sha:"([^"]+)",branch:"([^"]+)",dirty:(!0|!1|true|false),builtAt:"([^"]+)",mode:"([^"]+)"', all_js)
    if bm:
        build = {"sha": bm.group(1), "branch": bm.group(2), "builtAt": bm.group(4), "mode": bm.group(5)}
    vm = re.search(r'"(Alpha v[\d.]+[^"]*)"', all_js)
    build["version"] = vm.group(1) if vm else "unknown"
    build["chunkCount"] = len(chunks)
    build["totalBytes"] = sum(len(v) for v in chunks.values())

    objects = {}
    for om in re.finditer(r'([a-z0-9_]{2,28}):\{([^{}]{10,500})\}', all_js):
        key, body = om.group(1), om.group(2)
        if any(k in body for k in (
            "damage:", "fireInterval:", "magSize:", "soundRadius:", "dispersion:",
            "maxIntegrity:", "lengthM:", "widthM:", "heightM:", "priority:",
            "minZoom:", "tint:", "reserveL:", "flightLps:", "fuelCapL:"
        )):
            fields = {}
            for fm in re.finditer(r'([a-zA-Z0-9_]+):(-?\d+(?:\.\d+)?|"[^"]*"|!0|!1|true|false)', body):
                fields[fm.group(1)] = fm.group(2).strip('"')
            if fields:
                objects[key] = fields

    assets = sorted(set(re.findall(r'[a-zA-Z0-9_./-]+\.(?:png|webp|mp3|wav|m4a)', all_js)))
    routes = {}
    for rm in re.finditer(r'"([a-z0-9-]+)":\{lengthM:(\d+),heading:(-?[\d.]+),waypoints:\[\[([-\d.]+),([-\d.]+)\]', all_js):
        routes[rm.group(1)] = {"lengthM": rm.group(2), "heading": rm.group(3), "start": f"{rm.group(4)}, {rm.group(5)}"}
    events = sorted(set(re.findall(r'"((?:admin|pvp|town|group|mission|vehicle|world|scene|revive|downed|afk|tm|faction):[a-z0-9:-]+)"', all_js)))

    return {
        "build": build,
        "chunks": sorted(chunks.keys()),
        "objects": objects,
        "assets": assets,
        "routes": routes,
        "events": events
    }

def compute_diff_summary(old, new):
    lines = []
    if old.get("build", {}).get("sha") != new.get("build", {}).get("sha"):
        lines.append(f"Build: {old.get('build',{}).get('version')} ({old.get('build',{}).get('sha')}) -> {new.get('build',{}).get('version')} ({new.get('build',{}).get('sha')})")

    old_o, new_o = old.get("objects", {}), new.get("objects", {})
    for k in sorted(set(old_o) | set(new_o)):
        if k not in old_o:
            lines.append(f"ADDED OBJECT {k}: {json.dumps(new_o[k])}")
        elif k not in new_o:
            lines.append(f"REMOVED OBJECT {k}")
        elif old_o[k] != new_o[k]:
            diffs = [f"{fk}: {old_o[k].get(fk)} -> {new_o[k].get(fk)}" for fk in sorted(set(old_o[k]) | set(new_o[k])) if old_o[k].get(fk) != new_o[k].get(fk)]
            if diffs:
                lines.append(f"CHANGED {k}: {', '.join(diffs)}")

    for a in sorted(set(new.get("assets", [])) - set(old.get("assets", []))):
        lines.append(f"NEW ASSET: {a}")
    for a in sorted(set(old.get("assets", [])) - set(new.get("assets", []))):
        lines.append(f"REMOVED ASSET: {a}")
    for e in sorted(set(new.get("events", [])) - set(old.get("events", []))):
        lines.append(f"NEW EVENT: {e}")
    for r in sorted(set(new.get("routes", {})) - set(old.get("routes", {}))):
        lines.append(f"NEW ROUTE: {r} ({new['routes'][r]})")
    return lines

def summarize_with_github_ai(diff_lines):
    token = os.environ.get("GITHUB_TOKEN")
    if not token or not diff_lines:
        return None
    prompt = (
        "You are a game data miner analyzing patch changes for the zombie survival game OpenZ (openz.fr). "
        "Summarize these code and stat changes into concise, clear bullet-point patch notes for players. "
        "Highlight weapon/vehicle buffs or nerfs, new items/vehicles/weapons, new map routes, and unreleased assets:\n\n"
        + "\n".join(diff_lines[:150])
    )
    payload = json.dumps({
        "model": "openai/gpt-4o-mini",
        "messages": [{"role": "user", "content": prompt}],
        "temperature": 0.3,
        "max_tokens": 500
    }).encode("utf-8")
    api_url = "".join(["https://", "models.", "github.", "ai/", "inference/", "chat/", "completions"])
    req = urllib.request.Request(
        api_url,
        data=payload,
        headers={
            "Accept": "application/vnd.github+json",
            "Authorization": f"Bearer {token}",
            "X-GitHub-Api-Version": "2022-11-28",
            "Content-Type": "application/json"
        }
    )
    try:
        with urllib.request.urlopen(req, timeout=25) as r:
            raw = r.read().decode("utf-8", errors="replace").strip()
            if not raw:
                return f"(AI summary unavailable: HTTP {r.status} empty response - check models: read permission)"
            res = json.loads(raw)
            return res["choices"][0]["message"]["content"].strip()
    except urllib.error.HTTPError as e:
        err_body = e.read().decode("utf-8", errors="replace")[:300]
        return f"(AI summary unavailable: HTTP {e.code} {e.reason} - {err_body})"
    except Exception as e:
        return f"(AI summary unavailable: {e})"




def build_site(index_list):
    html_out = f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<title>OpenZ AI Code & Stat Diff Tracker</title>
<style>
  * {{ box-sizing: border-box; }}
  body {{ background:#0b0e12; color:#e8e6da; font-family:monospace; max-width:1100px; margin:24px auto; padding:0 16px; }}
  h1 {{ color:#F5C80A; margin-bottom:6px; }}
  .controls {{ display:flex; flex-wrap:wrap; gap:12px; align-items:center; background:#14191f; border:1px solid #26303d; padding:14px; border-radius:6px; margin:16px 0; }}
  select {{ background:#0b0e12; color:#66E8B8; border:1px solid #354454; padding:6px 10px; font-family:monospace; border-radius:4px; }}
  .summary {{ display:grid; grid-template-columns:repeat(auto-fit, minmax(180px, 1fr)); gap:10px; margin-bottom:16px; }}
  .stat-box {{ background:#14191f; border:1px solid #26303d; padding:12px; border-radius:6px; }}
  .stat-box b {{ color:#F5C80A; display:block; font-size:11px; margin-bottom:4px; }}
  .ai-box {{ background:#111916; border:1px solid #2e5948; padding:14px; border-radius:6px; margin-bottom:16px; white-space:pre-wrap; line-height:1.5; }}
  .ai-box h3 {{ margin:0 0 8px 0; color:#66E8B8; font-size:13px; }}
  table {{ width:100%; border-collapse:collapse; font-size:12px; margin-top:10px; }}
  th, td {{ border:1px solid #26303d; padding:8px; text-align:left; vertical-align:top; word-break:break-word; }}
  th {{ background:#161d24; color:#F5C80A; }}
  .tag-add {{ color:#3ef08a; font-weight:bold; }}
  .tag-del {{ color:#ff5a55; font-weight:bold; }}
  .tag-chg {{ color:#F5C80A; font-weight:bold; }}
  .muted {{ color:#7a828e; }}
</style>
</head>
<body>
<h1>OPENZ AI CODE & STAT DIFF TRACKER</h1>
<div class="muted">Tracks client code &amp; stats only, with automatic GitHub AI patch summaries.</div>

<div class="controls">
  <label><b>Base (Old):</b> <select id="sel-a"></select></label>
  <label><b>Target (New):</b> <select id="sel-b"></select></label>
</div>

<div class="summary" id="summary"></div>
<div class="ai-box" id="ai-box" style="display:none;"><h3>✨ AI PATCH SUMMARY</h3><div id="ai-text"></div></div>
<div id="output"></div>

<script>
const INDEX = {json.dumps(index_list)};
const cache = {{}};

async function loadSnap(file) {{
  if (!cache[file]) {{
    const res = await fetch('data/snapshots/' + file);
    cache[file] = await res.json();
  }}
  return cache[file];
}}

function diffObj(a, b) {{
  const rows = [];
  const keys = new Set([...Object.keys(a.objects || {{}}), ...Object.keys(b.objects || {{}})]);
  for (const k of [...keys].sort()) {{
    const oa = a.objects[k], ob = b.objects[k];
    if (!oa) rows.push({{ type:'ADDED OBJECT', name:k, oldVal:'—', newVal:JSON.stringify(ob) }});
    else if (!ob) rows.push({{ type:'REMOVED OBJECT', name:k, oldVal:JSON.stringify(oa), newVal:'—' }});
    else {{
      const fkeys = new Set([...Object.keys(oa), ...Object.keys(ob)]);
      const diffs = [];
      for (const fk of [...fkeys].sort()) {{
        if (oa[fk] !== ob[fk]) diffs.push(`${{fk}}: ${{oa[fk] ?? '—'}} → ${{ob[fk] ?? '—'}}`);
      }}
      if (diffs.length) rows.push({{ type:'CHANGED STAT', name:k, oldVal:JSON.stringify(oa), newVal:diffs.join(' | ') }});
    }}
  }}
  const aAssets = new Set(a.assets || []), bAssets = new Set(b.assets || []);
  for (const x of [...bAssets].sort()) if (!aAssets.has(x)) rows.push({{ type:'NEW ASSET', name:x, oldVal:'—', newVal:x }});
  for (const x of [...aAssets].sort()) if (!bAssets.has(x)) rows.push({{ type:'REMOVED ASSET', name:x, oldVal:x, newVal:'—' }});
  const aEv = new Set(a.events || []), bEv = new Set(b.events || []);
  for (const x of [...bEv].sort()) if (!aEv.has(x)) rows.push({{ type:'NEW SOCKET EVENT', name:x, oldVal:'—', newVal:x }});
  for (const x of [...aEv].sort()) if (!bEv.has(x)) rows.push({{ type:'REMOVED SOCKET EVENT', name:x, oldVal:x, newVal:'—' }});
  const rKeys = new Set([...Object.keys(a.routes || {{}}), ...Object.keys(b.routes || {{}})]);
  for (const k of [...rKeys].sort()) {{
    const ra = a.routes[k], rb = b.routes[k];
    if (!ra) rows.push({{ type:'NEW ROUTE', name:k, oldVal:'—', newVal:JSON.stringify(rb) }});
    else if (!rb) rows.push({{ type:'REMOVED ROUTE', name:k, oldVal:JSON.stringify(ra), newVal:'—' }});
    else if (JSON.stringify(ra) !== JSON.stringify(rb)) rows.push({{ type:'CHANGED ROUTE', name:k, oldVal:JSON.stringify(ra), newVal:JSON.stringify(rb) }});
  }}
  return rows;
}}

async function compare() {{
  const fileA = document.getElementById('sel-a').value;
  const fileB = document.getElementById('sel-b').value;
  const [snapA, snapB] = await Promise.all([loadSnap(fileA), loadSnap(fileB)]);

  document.getElementById('summary').innerHTML = `
    <div class="stat-box"><b>BASE BUILD</b>${{snapA.build.version}} (${{snapA.build.sha}})<br><span class="muted">${{snapA.build.builtAt}}</span></div>
    <div class="stat-box"><b>TARGET BUILD</b>${{snapB.build.version}} (${{snapB.build.sha}})<br><span class="muted">${{snapB.build.builtAt}}</span></div>
    <div class="stat-box"><b>BUNDLE SIZE</b>${{(snapA.build.totalBytes/1024).toFixed(0)}} KB → ${{(snapB.build.totalBytes/1024).toFixed(0)}} KB</div>
    <div class="stat-box"><b>TRACKED OBJECTS</b>${{Object.keys(snapA.objects).length}} → ${{Object.keys(snapB.objects).length}}</div>
  `;

  const aiBox = document.getElementById('ai-box');
  const aiText = document.getElementById('ai-text');
  if (snapB.aiSummary) {{
    aiBox.style.display = 'block';
    aiText.textContent = snapB.aiSummary;
  }} else {{
    aiBox.style.display = 'none';
  }}

  const diffs = diffObj(snapA, snapB);
  const out = document.getElementById('output');
  if (!diffs.length) {{
    out.innerHTML = '<div class="stat-box muted">Zero code, stat, asset, or event differences between these two snapshots.</div>';
    return;
  }}

  const rowsHtml = diffs.map(d => {{
    const cls = d.type.startsWith('NEW') || d.type.startsWith('ADDED') ? 'tag-add' : d.type.startsWith('REMOVED') ? 'tag-del' : 'tag-chg';
    return `<tr><td class="${{cls}}">${{d.type}}</td><td><b>${{d.name}}</b></td><td class="muted">${{d.oldVal}}</td><td>${{d.newVal}}</td></tr>`;
  }}).join('');
  out.innerHTML = `<table><thead><tr><th>Change</th><th>Entry</th><th>Before</th><th>After / Diff</th></tr></thead><tbody>${{rowsHtml}}</tbody></table>`;
}}

function init() {{
  const selA = document.getElementById('sel-a');
  const selB = document.getElementById('sel-b');
  INDEX.forEach((item) => {{
    const text = `${{item.date}} — ${{item.version}} (${{item.sha}})${{item.label ? ' [' + item.label + ']' : ''}}`;
    selA.add(new Option(text, item.file));
    selB.add(new Option(text, item.file));
  }});
  if (INDEX.length >= 2) {{
    selA.selectedIndex = 1;
    selB.selectedIndex = 0;
  }}
  selA.onchange = compare;
  selB.onchange = compare;
  compare();
}}
init();
</script>
</body>
</html>"""
    with open("index.html", "w", encoding="utf-8") as f:
        f.write(html_out)

def main():
    label = sys.argv[1].strip() if len(sys.argv) > 1 else ""
    os.makedirs("data/snapshots", exist_ok=True)
    idx_path = "data/index.json"
    index_list = json.load(open(idx_path, encoding="utf-8")) if os.path.exists(idx_path) else []

    snap = parse_code()
    if index_list:
        prev_file = os.path.join("data/snapshots", index_list[0]["file"])
        if os.path.exists(prev_file):
            old_snap = json.load(open(prev_file, encoding="utf-8"))
            diff_lines = compute_diff_summary(old_snap, snap)
            if not diff_lines and old_snap.get("build", {}).get("totalBytes") == snap.get("build", {}).get("totalBytes"):
                print("No changes detected since last snapshot. Skipping save.")
                build_site(index_list)
                return

    now = datetime.now(timezone.utc)
    stamp = now.strftime("%Y-%m-%d_%H%M%S")
    sha = snap["build"].get("sha", "unknown")
    fname = f"{stamp}_{sha}.json"

    with open(f"data/snapshots/{fname}", "w", encoding="utf-8") as f:
        json.dump(snap, f, indent=2)

    index_list.insert(0, {
        "file": fname,
        "date": now.strftime("%Y-%m-%d %H:%M UTC"),
        "version": snap["build"].get("version", "?"),
        "sha": sha,
        "label": label
    })
    with open(idx_path, "w", encoding="utf-8") as f:
        json.dump(index_list, f, indent=2)

    build_site(index_list)

if __name__ == "__main__":
    main()
