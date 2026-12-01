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

    # Fetch all imported JS chunks
    chunks = {"main": main_js}
    for rel in sorted(set(re.findall(r'assets/[a-zA-Z0-9_.-]+\.js', main_js))):
        try:
            chunks[rel] = fetch(f"{BASE}/{rel}")
        except Exception:
            pass

    all_js = "\n".join(chunks.values())

    # 1. Build metadata & version
    build = {}
    bm = re.search(r'sha:"([^"]+)",branch:"([^"]+)",dirty:(!0|!1|true|false),builtAt:"([^"]+)",mode:"([^"]+)"', all_js)
    if bm:
        build = {"sha": bm.group(1), "branch": bm.group(2), "builtAt": bm.group(4), "mode": bm.group(5)}
    vm = re.search(r'"(Alpha v[\d.]+[^"]*)"', all_js)
    build["version"] = vm.group(1) if vm else "unknown"
    build["chunkCount"] = len(chunks)
    build["totalBytes"] = sum(len(v) for v in chunks.values())

    # 2. Extract structured game objects (weapons, vehicles, barricades, POIs, items)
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

    # 3. Extract referenced assets & audio files in code
    assets = sorted(set(re.findall(r'[a-zA-Z0-9_./-]+\.(?:png|webp|mp3|wav|m4a)', all_js)))

    # 4. Extract named routes & coordinates
    routes = {}
    for rm in re.finditer(r'"([a-z0-9-]+)":\{lengthM:(\d+),heading:(-?[\d.]+),waypoints:\[\[([-\d.]+),([-\d.]+)\]', all_js):
        routes[rm.group(1)] = {"lengthM": rm.group(2), "heading": rm.group(3), "start": f"{rm.group(4)}, {rm.group(5)}"}

    # 5. Extract Socket.IO event names
    events = sorted(set(re.findall(r'"((?:admin|pvp|town|group|mission|vehicle|world|scene|revive|downed|afk|tm|faction):[a-z0-9:-]+)"', all_js)))

    return {
        "build": build,
        "chunks": sorted(chunks.keys()),
        "objects": objects,
        "assets": assets,
        "routes": routes,
        "events": events
    }

def build_site(index_list):
    os.makedirs("docs", exist_ok=True)
    html_out = f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<title>OpenZ Code & Stat Diff Tracker</title>
<style>
  * {{ box-sizing: border-box; }}
  body {{ background:#0b0e12; color:#e8e6da; font-family:monospace; max-width:1100px; margin:24px auto; padding:0 16px; }}
  h1 {{ color:#F5C80A; margin-bottom:6px; }}
  .controls {{ display:flex; flex-wrap:wrap; gap:12px; align-items:center; background:#14191f; border:1px solid #26303d; padding:14px; border-radius:6px; margin:16px 0; }}
  select {{ background:#0b0e12; color:#66E8B8; border:1px solid #354454; padding:6px 10px; font-family:monospace; border-radius:4px; }}
  .summary {{ display:grid; grid-template-columns:repeat(auto-fit, minmax(180px, 1fr)); gap:10px; margin-bottom:16px; }}
  .stat-box {{ background:#14191f; border:1px solid #26303d; padding:10px; border-radius:6px; }}
  .stat-box b {{ color:#F5C80A; display:block; font-size:11px; margin-bottom:4px; }}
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
<h1>OPENZ CODE & STAT DIFF TRACKER</h1>
<div class="muted">Tracks only client code bundles &amp; definitions (no player telemetry).</div>

<div class="controls">
  <label><b>Base (Old):</b> <select id="sel-a"></select></label>
  <label><b>Target (New):</b> <select id="sel-b"></select></label>
  <label><input type="checkbox" id="only-diff" checked> Show only differences</label>
</div>

<div class="summary" id="summary"></div>
<div id="output"></div>

<script>
const INDEX = {json.dumps(index_list)};
const cache = {{}};

async function loadSnap(file) {{
  if (!cache[file]) {{
    const res = await fetch('../data/snapshots/' + file);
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
  INDEX.forEach((item, idx) => {{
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
    with open("docs/index.html", "w", encoding="utf-8") as f:
        f.write(html_out)

def main():
    label = sys.argv[1].strip() if len(sys.argv) > 1 else ""
    os.makedirs("data/snapshots", exist_ok=True)
    idx_path = "data/index.json"
    index_list = json.load(open(idx_path, encoding="utf-8")) if os.path.exists(idx_path) else []

    snap = parse_code()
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
if name == "main":
main()
