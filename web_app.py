#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""VLR.gg 爬虫的本地 Web 界面。

零第三方依赖：仅用 Python 标准库 http.server，复用 scraper.py 的抓取/解析逻辑。
运行: python web_app.py  然后浏览器打开 http://127.0.0.1:8000
"""

from __future__ import annotations

import argparse
import csv
import io
import json
import os
import threading
import time
import urllib.error
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import scraper

HOST = "127.0.0.1"
PORT = 8000
_TEAMS_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), scraper.TEAM_REGIONS_FILE)

# 列名 -> 界面展示名
FIELD_LABELS = {
    "rank": "#", "player": "选手", "player_id": "ID", "player_url": "链接",
    "team_abbr": "战队", "team_region": "所属赛区", "country": "国家", "agents": "特工", "maps": "地图",
    "rounds": "回合", "rating": "Rating", "acs": "ACS", "kd": "K:D",
    "kast": "KAST", "adr": "ADR", "kpr": "KPR", "apr": "APR",
    "fk_fd": "FK:FD", "fk_pct": "FK%", "fd_pct": "FD%", "hs_pct": "HS%",
    "cl_pct": "CL%", "cl_won": "CL胜", "cl_total": "CL总", "kmax": "KMAX",
    "kmax_url": "KMAX链接", "k": "K", "d": "D", "a": "A", "fk": "FK", "fd": "FD",
}

_lock = threading.Lock()
_last: dict | None = None  # 缓存最近一次抓取结果，供 CSV 下载


def _build_params(payload: dict) -> dict:
    params: dict = {}
    if payload.get("tier"):
        params["tier[]"] = payload["tier"]
    if payload.get("region"):
        params["region[]"] = payload["region"]
    if payload.get("role"):
        params["role[]"] = payload["role"]
    if payload.get("agent"):
        params["agent[]"] = payload["agent"]
    if payload.get("map"):
        params["map_id[]"] = [scraper.resolve_map_id(m) for m in payload["map"]]
    if payload.get("span"):
        params["span"] = payload["span"]
    if payload.get("side"):
        params["side"] = payload["side"]
    if payload.get("min_rounds") not in (None, ""):
        params["min_rounds"] = int(payload["min_rounds"])
    if payload.get("min_rating") not in (None, ""):
        params["min_rating"] = int(payload["min_rating"])
    if payload.get("from") or payload.get("to"):
        params["span"] = "custom"
        params["from"] = payload.get("from") or ""
        params["to"] = payload.get("to") or ""
    if payload.get("sort"):
        params["sort"] = payload["sort"]
    if payload.get("dir"):
        params["dir"] = payload["dir"]
    return params


def _run_scrape(params: dict, pages: int, delay: float, team_regions: dict) -> list[dict]:
    opener = scraper.build_opener()
    scraper.warmup(opener)
    rows: list[dict] = []
    for page in range(1, pages + 1):
        html_text = scraper.fetch_page(opener, params, page)
        parsed = scraper.parse_page(html_text, team_regions)
        if not parsed:
            break
        rows.extend(parsed)
        if page < pages:
            time.sleep(delay)
    return rows


def _fields() -> list[dict]:
    return [{"key": k, "label": FIELD_LABELS.get(k, k)} for k in scraper.CSV_FIELDS]


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass  # 静默访问日志

    def _send(self, status: int, body: bytes, ctype: str, extra: list[tuple] | None = None):
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        for k, v in (extra or []):
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def _send_json(self, obj, status: int = 200):
        body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self._send(status, body, "application/json; charset=utf-8")

    def _send_csv(self, data: dict):
        buf = io.StringIO()
        writer = csv.DictWriter(buf, fieldnames=scraper.CSV_FIELDS, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(data["rows"])
        body = buf.getvalue().encode("utf-8-sig")
        self._send(
            200, body, "text/csv; charset=utf-8",
            [("Content-Disposition", 'attachment; filename="vlr_stats.csv"')],
        )

    def do_GET(self):
        if self.path == "/":
            self._send(200, HTML.encode("utf-8"), "text/html; charset=utf-8")
        elif self.path == "/api/options":
            self._send_json({
                "tiers": scraper.TIERS,
                "regions": scraper.REGIONS,
                "spans": scraper.SPANS,
                "roles": scraper.ROLES,
                "agents": scraper.AGENTS,
                "maps": [{"id": v, "name": k} for k, v in scraper.MAP_IDS.items()],
                "sides": [{"value": v, "label": l} for v, l in scraper.SIDES],
                "min_ratings": scraper.MIN_RATINGS,
                "sorts": [{"value": v, "label": l} for v, l in scraper.SORT_FIELDS],
                "fields": _fields(),
            })
        elif self.path == "/api/last.csv":
            if not _last:
                self._send_json({"error": "还没有抓取结果"}, 404)
            else:
                self._send_csv(_last)
        else:
            self._send_json({"error": "not found"}, 404)

    def do_POST(self):
        if self.path != "/api/scrape":
            self._send_json({"error": "not found"}, 404)
            return
        try:
            length = int(self.headers.get("Content-Length", 0) or 0)
            payload = json.loads(self.rfile.read(length).decode("utf-8") or "{}")
        except Exception as exc:
            self._send_json({"error": f"请求解析失败: {exc}"}, 400)
            return

        pages = int(payload.get("pages", 1) or 1)
        delay = float(payload.get("delay", 1.0) or 0)
        params = _build_params(payload)
        team_regions = scraper.load_team_regions(_TEAMS_FILE)
        try:
            with _lock:
                start = time.time()
                rows = _run_scrape(params, pages, delay, team_regions)
                elapsed = round(time.time() - start, 2)
        except urllib.error.HTTPError as exc:
            self._send_json({"error": f"vlr.gg 返回 {exc.code}，可能被限流，请稍后再试"}, 502)
            return
        except urllib.error.URLError as exc:
            self._send_json({"error": f"网络错误: {exc.reason}"}, 502)
            return
        except Exception as exc:
            self._send_json({"error": f"抓取失败: {exc}"}, 500)
            return

        global _last
        _last = {"rows": rows, "params": params}
        self._send_json({
            "count": len(rows),
            "elapsed": elapsed,
            "params": params,
            "fields": _fields(),
            "rows": rows,
            "unmapped_teams": scraper.unmapped_teams(rows),
        })


HTML = """<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>VLR.gg 数据抓取</title>
<style>
  :root { --bg:#0f1218; --card:#171c26; --line:#242b38; --txt:#e7ecf3; --mut:#8b96a8;
          --acc:#ff4655; --acc2:#4f7cff; }
  * { box-sizing:border-box; }
  body { margin:0; font:14px/1.5 "Segoe UI",system-ui,-apple-system,"Microsoft YaHei",sans-serif;
         background:var(--bg); color:var(--txt); }
  header { padding:16px 24px; border-bottom:1px solid var(--line); display:flex; align-items:baseline; gap:12px; }
  header h1 { margin:0; font-size:18px; }
  header .sub { color:var(--mut); font-size:12px; }
  main { padding:20px 24px 60px; max-width:1200px; margin:0 auto; }
  .card { background:var(--card); border:1px solid var(--line); border-radius:10px; padding:18px; margin-bottom:18px; }
  .card h2 { margin:0 0 14px; font-size:14px; color:var(--mut); font-weight:600; letter-spacing:.5px; }
  .grid { display:grid; grid-template-columns:repeat(auto-fill,minmax(220px,1fr)); gap:14px; }
  .field label.lbl { display:block; color:var(--mut); font-size:12px; margin-bottom:6px; }
  .chips { display:flex; flex-wrap:wrap; gap:6px; }
  .chip { position:relative; }
  .chip input { position:absolute; opacity:0; }
  .chip span { display:inline-block; padding:5px 11px; border:1px solid var(--line); border-radius:16px;
               cursor:pointer; color:var(--txt); font-size:12px; user-select:none; }
  .chip input:checked + span { background:var(--acc); border-color:var(--acc); color:#fff; }
  select, input[type=text], input[type=number], input[type=date] {
    width:100%; padding:7px 10px; border-radius:8px; border:1px solid var(--line);
    background:#0d1118; color:var(--txt); font:inherit; }
  .row2 { display:flex; gap:10px; }
  .row2 > * { flex:1; }
  .actions { display:flex; gap:10px; margin-top:6px; flex-wrap:wrap; }
  button { padding:9px 18px; border:none; border-radius:8px; cursor:pointer; font:inherit; font-weight:600; }
  .btn-go { background:var(--acc); color:#fff; }
  .btn-go:disabled { opacity:.5; cursor:not-allowed; }
  .btn-dl { background:var(--acc2); color:#fff; }
  .btn-dl:disabled { opacity:.4; cursor:not-allowed; }
  .btn-reset { background:#2a3242; color:var(--txt); }
  .status { min-height:20px; color:var(--mut); margin-top:12px; }
  .status.err { color:#ff6b6b; }
  .status.ok { color:#55d6a2; }
  .tablewrap { overflow:auto; max-height:65vh; border:1px solid var(--line); border-radius:8px; }
  table { border-collapse:collapse; width:100%; font-size:12px; white-space:nowrap; }
  th, td { padding:6px 9px; border-bottom:1px solid var(--line); text-align:right; }
  th { position:sticky; top:0; background:#1c2330; color:var(--mut); font-weight:600; z-index:1; }
  th:first-child, td:first-child { text-align:left; }
  tbody tr:hover { background:#1b2230; }
  td.empty { color:#4b5563; }
  a { color:var(--acc2); text-decoration:none; }
  .hint { color:var(--mut); font-size:12px; margin-top:8px; }
</style>
</head>
<body>
<header>
  <h1>VLR.gg 选手数据抓取</h1>
  <span class="sub">本地 Web 界面 · 数据来源 vlr.gg/stats</span>
</header>
<main>
  <div class="card">
    <h2>筛选条件</h2>
    <div class="grid">
      <div class="field"><label class="lbl">Tier 赛事层级</label><div class="chips" id="tier"></div></div>
      <div class="field"><label class="lbl">Region 赛区</label><div class="chips" id="region"></div></div>
      <div class="field"><label class="lbl">Span 时间范围</label><select id="span"></select></div>
      <div class="field"><label class="lbl">Side 攻防侧</label><select id="side"></select></div>
      <div class="field"><label class="lbl">最少回合数 min_rounds</label><input id="min_rounds" type="number" value="100" min="0" max="999"></div>
      <div class="field"><label class="lbl">对手强度下限 min_rating</label><select id="min_rating"></select></div>
      <div class="field"><label class="lbl">Role 位置</label><div class="chips" id="role"></div></div>
      <div class="field" style="grid-column:span 2"><label class="lbl">Agent 特工</label><div class="chips" id="agent"></div></div>
      <div class="field" style="grid-column:span 2"><label class="lbl">Map 地图</label><div class="chips" id="map"></div></div>
      <div class="field"><label class="lbl">自定义起始日期（自动 span=custom）</label><input id="from" type="date"></div>
      <div class="field"><label class="lbl">自定义结束日期</label><input id="to" type="date"></div>
      <div class="field"><label class="lbl">排序字段 sort</label><select id="sort"></select></div>
      <div class="field"><label class="lbl">排序方向 dir</label><select id="dir"><option value="desc">降序</option><option value="asc">升序</option></select></div>
      <div class="field"><label class="lbl">抓取页数（每页 100 行）</label><input id="pages" type="number" value="1" min="1" max="50"></div>
      <div class="field"><label class="lbl">翻页间隔（秒）</label><input id="delay" type="number" value="1" min="0" step="0.5"></div>
    </div>
    <div class="actions">
      <button class="btn-go" id="go" onclick="run()">开始抓取</button>
      <button class="btn-dl" id="dl" onclick="downloadCSV()" disabled>下载 CSV</button>
      <button class="btn-reset" onclick="resetForm()">重置</button>
    </div>
    <div class="status" id="status"></div>
  </div>

  <div class="card" id="resultCard" style="display:none">
    <h2 id="resultTitle">结果</h2>
    <div class="tablewrap"><table id="resultTable"></table></div>
  </div>
</main>

<script>
const $ = (id) => document.getElementById(id);

function chips(containerId, items, valueFn, labelFn) {
  const box = $(containerId);
  box.innerHTML = "";
  for (const it of items) {
    const val = valueFn(it), lab = labelFn(it);
    const label = document.createElement("label");
    label.className = "chip";
    label.innerHTML = `<input type="checkbox" value="${val}"><span>${lab}</span>`;
    box.appendChild(label);
  }
}

function options(selectId, items, valueFn, labelFn, placeholder) {
  const sel = $(selectId);
  sel.innerHTML = "";
  if (placeholder) {
    const o = document.createElement("option");
    o.value = ""; o.textContent = placeholder;
    sel.appendChild(o);
  }
  for (const it of items) {
    const o = document.createElement("option");
    o.value = valueFn(it); o.textContent = labelFn(it);
    sel.appendChild(o);
  }
}

async function loadOptions() {
  const res = await fetch("/api/options");
  const o = await res.json();
  chips("tier", o.tiers, (v) => v, (v) => v.toUpperCase());
  chips("region", o.regions, (v) => v, (v) => v.charAt(0).toUpperCase() + v.slice(1));
  chips("role", o.roles, (v) => v, (v) => v.charAt(0).toUpperCase() + v.slice(1));
  chips("agent", o.agents, (v) => v, (v) => v.charAt(0).toUpperCase() + v.slice(1));
  chips("map", o.maps, (m) => m.id, (m) => m.name.charAt(0).toUpperCase() + m.name.slice(1));
  options("span", o.spans, (v) => v, (v) => v, null);
  $("span").value = "60d";
  options("side", o.sides, (v) => v.value, (v) => v.label, null);
  options("min_rating", o.min_ratings, (v) => v, (v) => v === 0 ? "All" : v, null);
  options("sort", o.sorts, (v) => v.value, (v) => v.label, null);
  $("sort").value = "rating";
}

function checkedValues(id) {
  return Array.from($(id).querySelectorAll("input:checked")).map((i) => i.value);
}

function collect() {
  const p = {
    tier: checkedValues("tier"),
    region: checkedValues("region"),
    role: checkedValues("role"),
    agent: checkedValues("agent"),
    map: checkedValues("map"),
    span: $("span").value || null,
    side: $("side").value || null,
    min_rounds: $("min_rounds").value,
    min_rating: $("min_rating").value,
    from: $("from").value || null,
    to: $("to").value || null,
    sort: $("sort").value || "rating",
    dir: $("dir").value,
    pages: $("pages").value,
    delay: $("delay").value,
  };
  return p;
}

function setStatus(text, cls) {
  const s = $("status");
  s.textContent = text;
  s.className = "status" + (cls ? " " + cls : "");
}

function fmt(v) {
  if (v === "" || v === null || v === undefined) return '<span class="empty">-</span>';
  return String(v);
}

function renderTable(fields, rows) {
  const t = $("resultTable");
  let html = "<thead><tr>";
  for (const f of fields) html += `<th>${f.label}</th>`;
  html += "</tr></thead><tbody>";
  for (const r of rows) {
    html += "<tr>";
    for (const f of fields) {
      const key = f.key, v = r[key];
      if (key === "player" && r.player_url) {
        html += `<td><a href="https://www.vlr.gg${r.player_url}" target="_blank">${v}</a></td>`;
      } else if (key === "kmax_url" && v) {
        html += `<td><a href="https://www.vlr.gg${v}" target="_blank">${r.kmax}</a></td>`;
      } else if (key === "kmax_url") {
        html += `<td class="empty">-</td>`;
      } else {
        html += `<td>${fmt(v)}</td>`;
      }
    }
    html += "</tr>";
  }
  html += "</tbody>";
  t.innerHTML = html;
}

async function run() {
  const payload = collect();
  $("go").disabled = true;
  $("dl").disabled = true;
  setStatus("抓取中，请稍候……");
  $("resultCard").style.display = "none";
  try {
    const res = await fetch("/api/scrape", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    const data = await res.json();
    if (!res.ok) {
      setStatus(data.error || "请求失败", "err");
      return;
    }
    renderTable(data.fields, data.rows);
    $("resultTitle").textContent = `结果 · 共 ${data.count} 行 · 用时 ${data.elapsed}s`;
    $("resultCard").style.display = "block";
    if (data.unmapped_teams && data.unmapped_teams.length) {
      setStatus(`完成：${data.count} 行。提示：${data.unmapped_teams.length} 个队伍不在词典中，所属赛区留空 —— ${data.unmapped_teams.join(", ")}`, "ok");
    } else {
      setStatus(`完成：${data.count} 行`, "ok");
    }
    $("dl").disabled = false;
  } catch (e) {
    setStatus("请求出错：" + e.message, "err");
  } finally {
    $("go").disabled = false;
  }
}

function downloadCSV() {
  window.location.href = "/api/last.csv";
}

function resetForm() {
  location.reload();
}

loadOptions();
</script>
</body>
</html>
"""


def main() -> int:
    ap = argparse.ArgumentParser(description="VLR.gg 爬虫本地 Web 界面")
    ap.add_argument("--host", default=HOST, help="监听地址，默认 127.0.0.1")
    ap.add_argument("--port", type=int, default=PORT, help="监听端口，默认 8000")
    args = ap.parse_args()

    server = ThreadingHTTPServer((args.host, args.port), Handler)
    print(f"打开浏览器访问 http://{args.host}:{args.port}")
    print("按 Ctrl+C 退出")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n已退出")
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    main()
