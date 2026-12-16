#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""VLR.gg /stats 球员数据爬虫 - 最小原型。

仅依赖 Python 标准库(urllib/cookiejar) + lxml，不需要 requests / bs4 / 浏览器。

用法示例:
    python scraper.py                                   # 默认 VCT / 60d，抓第 1 页 -> stats.csv
    python scraper.py --region china --span 30d --side t
    python scraper.py --tier vct vcl --span all --pages 3 --out out.csv
    python scraper.py --agent jett raze --role duelist --map haven --min-rating 1500
    python scraper.py --from 2026-01-01 --to 2026-06-30
"""

from __future__ import annotations

import argparse
import csv
import http.cookiejar
import json
import os
import sys
import time
import urllib.parse
import urllib.request

from lxml import html

BASE_URL = "https://www.vlr.gg/stats"
USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/125.0.0.0 Safari/537.36"
)

# 输出 CSV 的列顺序
CSV_FIELDS = [
    "rank", "player", "player_id", "player_url", "team_abbr", "team_region", "country",
    "agents", "maps", "rounds", "rating", "acs", "kd", "kast", "adr",
    "kpr", "apr", "fk_fd", "fk_pct", "fd_pct", "hs_pct", "cl_pct",
    "cl_won", "cl_total", "kmax", "kmax_url", "k", "d", "a", "fk", "fd",
]

# 地图名称 -> 站内 map_id
MAP_IDS = {
    "ascent": 5, "breeze": 8, "haven": 2, "lotus": 11, "split": 3,
    "summit": 16, "sunset": 12, "abyss": 13, "bind": 1, "corrode": 14,
    "fracture": 9, "icebox": 6, "pearl": 10,
}

# 可选位置 / 特工（用于 --help 提示）
ROLES = ["controller", "initiator", "sentinel", "duelist"]
AGENTS = [
    "astra", "brimstone", "clove", "harbor", "miks", "omen", "viper",
    "breach", "fade", "gekko", "kayo", "skye", "sova", "tejo",
    "chamber", "cypher", "deadlock", "killjoy", "sage", "veto", "vyse",
    "iso", "jett", "neon", "phoenix", "raze", "reyna", "waylay", "yoru",
]

TIERS = ["vct", "vcl", "t3", "gc", "cg", "off"]
REGIONS = ["americas", "emea", "pacific", "china", "intl"]
SPANS = ["60d", "30d", "90d", "all", "2026", "2025", "2024", "2023", "2022", "2021", "2020"]
MIN_RATINGS = [0, 1300, 1400, 1500, 1550, 1650, 1750, 1850]
SIDES = [("all", "Both"), ("t", "Attack"), ("ct", "Defend")]
SORT_FIELDS = [
    ("rating", "Rating"), ("acs", "ACS"), ("kd", "K:D"), ("kast", "KAST"),
    ("adr", "ADR"), ("kpr", "KPR"), ("apr", "APR"), ("fkfd", "FK:FD"),
    ("fkpr", "FK%"), ("fdpr", "FD%"), ("hsp", "HS%"), ("clp", "CL%"),
    ("cl", "CL"), ("kmax", "KMAX"), ("k", "K"), ("d", "D"), ("a", "A"),
    ("fk", "FK"), ("fd", "FD"), ("maps", "Maps"), ("rnd", "Rnd"),
]

# 队伍缩写 -> 所属赛区 的词典文件（可手动维护）
TEAM_REGIONS_FILE = "team_regions.json"
VALID_REGIONS = {"americas", "emea", "pacific", "china", "intl"}


def resolve_map_id(value: str) -> int:
    """地图参数：数字原样返回，名称转成站内 map_id。"""
    value = value.strip()
    if value.isdigit():
        return int(value)
    if value.lower() in MAP_IDS:
        return MAP_IDS[value.lower()]
    raise SystemExit(f"未知地图: {value}，可用: {', '.join(sorted(MAP_IDS))}")


def load_team_regions(path: str = TEAM_REGIONS_FILE) -> dict:
    """读取队伍->赛区词典。下划线开头的键视为注释，忽略。"""
    if not os.path.isfile(path):
        return {}
    with open(path, encoding="utf-8") as f:
        data = json.load(f)
    if not isinstance(data, dict):
        return {}
    return {
        str(k).strip(): str(v).strip().lower()
        for k, v in data.items()
        if str(k).strip() and not str(k).strip().startswith("_")
    }


def _lookup_region(team_regions: dict, abbr: str) -> str:
    """按队伍缩写查所属赛区；先精确匹配，再忽略大小写匹配。"""
    if not abbr:
        return ""
    if abbr in team_regions:
        return team_regions[abbr]
    low = abbr.lower()
    for k, v in team_regions.items():
        if k.lower() == low:
            return v
    return ""


def unmapped_teams(rows: list[dict]) -> list[str]:
    """返回有队伍、但词典里没有对应赛区的队伍缩写（去重排序）。"""
    return sorted({
        r["team_abbr"]
        for r in rows
        if r.get("team_abbr") and not r.get("team_region")
    })


def build_opener() -> urllib.request.OpenerDirector:
    """带 cookie 持久化和浏览器请求头的 opener。

    vlr.gg 对默认 UA 会回 302 并下发 abok=1 cookie；用浏览器 UA + cookie jar
    即可正常拿到 200。urllib 会自动跟随重定向并把 cookie 存进 jar。
    """
    jar = http.cookiejar.CookieJar()
    opener = urllib.request.build_opener(
        urllib.request.HTTPCookieProcessor(jar)
    )
    opener.addheaders = [
        ("User-Agent", USER_AGENT),
        ("Accept", "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8"),
        ("Accept-Language", "en-US,en;q=0.9,zh-CN;q=0.8"),
        ("Referer", "https://www.vlr.gg/"),
    ]
    return opener


def warmup(opener: urllib.request.OpenerDirector) -> None:
    """先访问一次 /stats 把 abok cookie 拿到。

    关键坑：第一次访问 /stats?... 时若没有 abok cookie，服务器会 302 到
    不带查询串的 /stats，urllib 跟随重定向后会丢掉我们传入的筛选参数，
    导致永远拿到默认页。因此先预热一次，后续带参数的请求才会生效。
    """
    with opener.open(BASE_URL, timeout=30) as resp:
        resp.read()


def fetch_page(opener: urllib.request.OpenerDirector, params: dict, page: int) -> str:
    """请求一页并返回 HTML 文本。"""
    qs = urllib.parse.urlencode(dict(params, page=page), doseq=True)
    url = f"{BASE_URL}?{qs}"
    with opener.open(url, timeout=30) as resp:
        return resp.read().decode("utf-8", errors="replace")


def _num(text: str) -> float | int:
    """把 '179.2' / '76%' / '1/14' 这类文本尽量转成数字。"""
    text = text.strip().replace("%", "").replace(",", "")
    try:
        val = float(text)
        return int(val) if val.is_integer() else val
    except ValueError:
        return text


def _agents_text(cell) -> str:
    """Agent 单元格 -> 'neon 75% | jett 25%' 形式的字符串。"""
    parts = []
    # 精确匹配 class token "st-agent"，避免误匹配 "st-agent-n"
    for span in cell.xpath(
        './/span[contains(concat(" ", normalize-space(@class), " "), " st-agent ")]'
    ):
        img = span.find("img")
        name = ""
        if img is not None:
            src = img.get("src", "")
            name = src.rsplit("/", 1)[-1].rsplit(".", 1)[0]
        pct_el = span.xpath('.//span[contains(@class, "st-agent-n")]')
        pct = pct_el[0].text_content().strip() if pct_el else ""
        parts.append(f"{name} {pct}".strip())
    return " | ".join(parts)


def parse_page(html_text: str, team_regions: dict | None = None) -> list[dict]:
    """把 /stats 的 HTML 解析成一行行结构化数据。

    team_regions: 队伍缩写 -> 赛区 词典，用于给每行补一个“选手所属赛区”列。
    """
    tree = html.fromstring(html_text)
    rows = []
    trs = tree.xpath('//table[@id="st-table"]/tbody/tr')
    regions = team_regions or {}

    for rank, tr in enumerate(trs, start=1):
        row: dict = {"rank": rank}

        # 球员名 / id / 链接
        a = tr.xpath('./td[contains(@class, "mod-player")]/a')[0]
        row["player"] = (a.xpath('.//*[contains(@class, "st-pl-name")]/text()') or [""])[0].strip()
        href = a.get("href", "")
        row["player_url"] = href
        row["player_id"] = href.strip("/").split("/")[1] if href.startswith("/player/") else ""

        country_el = a.xpath('.//i[contains(@class, "flag")]')
        row["country"] = ""
        if country_el:
            cls = country_el[0].get("class", "").split()
            row["country"] = next((c[4:] for c in cls if c.startswith("mod-")), "")

        team_el = a.xpath('.//*[contains(@class, "st-pl-country")]')
        row["team_abbr"] = team_el[0].text_content().strip() if team_el else ""
        row["team_region"] = _lookup_region(regions, row["team_abbr"])

        row["agents"] = _agents_text(tr.xpath('./td[contains(@class, "mod-agents")]')[0])

        # 普通数值列，按 data-col 定位
        for col, key in [
            ("maps", "maps"), ("rnd", "rounds"), ("rating", "rating"),
            ("acs", "acs"), ("kd", "kd"), ("kast", "kast"), ("adr", "adr"),
            ("kpr", "kpr"), ("apr", "apr"), ("fkfd", "fk_fd"),
            ("fkpr", "fk_pct"), ("fdpr", "fd_pct"), ("hsp", "hs_pct"),
            ("clp", "cl_pct"), ("k", "k"), ("d", "d"), ("a", "a"),
            ("fk", "fk"), ("fd", "fd"),
        ]:
            cells = tr.xpath(f'./td[@data-col="{col}"]')
            row[key] = _num(cells[0].text_content()) if cells else ""

        # CL: "1/14" 拆成 胜/总 两列；部分行可能没有 clutch 数据（空单元格）
        cl_x = tr.xpath('./td[@data-col="cl"]//span[contains(@class, "st-cl-x")]/text()')
        cl_y = tr.xpath('./td[@data-col="cl"]//span[contains(@class, "st-cl-y")]/text()')
        row["cl_won"] = int(cl_x[0]) if cl_x else ""
        row["cl_total"] = int(cl_y[0]) if cl_y else ""

        # KMAX: 数字 + 比赛链接；部分行可能没有链接
        kmax_a = tr.xpath('./td[@data-col="kmax"]/a')
        if kmax_a:
            row["kmax"] = int(kmax_a[0].text_content().strip())
            row["kmax_url"] = kmax_a[0].get("href", "")
        else:
            row["kmax"] = ""
            row["kmax_url"] = ""

        rows.append(row)
    return rows


def save_csv(rows: list[dict], path: str) -> None:
    with open(path, "w", newline="", encoding="utf-8-sig") as f:
        writer = csv.DictWriter(f, fieldnames=CSV_FIELDS, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)


def build_filter_params(args) -> dict:
    params = {}
    if args.tier:
        params["tier[]"] = args.tier
    if args.region:
        params["region[]"] = args.region
    if args.role:
        params["role[]"] = args.role
    if args.agent:
        params["agent[]"] = args.agent
    if args.map:
        params["map_id[]"] = [resolve_map_id(m) for m in args.map]
    if args.span:
        params["span"] = args.span
    if args.side:
        params["side"] = args.side
    if args.min_rounds is not None:
        params["min_rounds"] = args.min_rounds
    if args.min_rating is not None:
        params["min_rating"] = args.min_rating
    if args.date_from or args.date_to:
        params["span"] = "custom"
        params["from"] = args.date_from or ""
        params["to"] = args.date_to or ""
    if args.sort:
        params["sort"] = args.sort
    if args.dir:
        params["dir"] = args.dir
    return params


def main() -> int:
    p = argparse.ArgumentParser(description="VLR.gg /stats 爬虫原型")
    p.add_argument("--tier", nargs="*", help="赛事层级，如 vct vcl t3 gc cg off")
    p.add_argument("--region", nargs="*", help="赛区，如 americas emea pacific china intl")
    p.add_argument("--role", nargs="*", choices=ROLES, help="位置过滤，可多个")
    p.add_argument("--agent", nargs="*", help="特工过滤，可多个，如 jett raze omen")
    p.add_argument("--map", nargs="*", help="地图过滤，可多个，支持名称或 ID")
    p.add_argument("--span", help="时间范围，如 all/30d/60d/90d/2026")
    p.add_argument("--side", choices=["all", "t", "ct"], help="攻防侧")
    p.add_argument("--min-rounds", type=int, help="最少回合数，默认 100")
    p.add_argument("--min-rating", type=int, help="对手强度下限 0/1300/1400/1500/1550/1650/1750/1850")
    p.add_argument("--from", dest="date_from", help="自定义起始日期 YYYY-MM-DD（自动 span=custom）")
    p.add_argument("--to", dest="date_to", help="自定义结束日期 YYYY-MM-DD（自动 span=custom）")
    p.add_argument("--sort", default="rating", help="排序字段，默认 rating")
    p.add_argument("--dir", choices=["asc", "desc"], default="desc")
    p.add_argument("--pages", type=int, default=1, help="抓取页数，每页 100 行")
    p.add_argument("--delay", type=float, default=1.0, help="翻页间隔秒数，礼貌抓取")
    p.add_argument("--out", default="stats.csv", help="输出 CSV 路径")
    p.add_argument("--html", help="可选：本地 HTML 文件路径（离线调试用，不发请求）")
    p.add_argument("--teams", default=TEAM_REGIONS_FILE, help="队伍->赛区词典 JSON 路径")
    args = p.parse_args()

    team_regions = load_team_regions(args.teams)
    all_rows: list[dict] = []
    if args.html:
        with open(args.html, encoding="utf-8", errors="replace") as f:
            all_rows = parse_page(f.read(), team_regions)
    else:
        opener = build_opener()
        warmup(opener)
        params = build_filter_params(args)
        for page in range(1, args.pages + 1):
            print(f"[fetch] page={page} {dict(params)}")
            html_text = fetch_page(opener, params, page)
            rows = parse_page(html_text, team_regions)
            if not rows:
                print(f"[warn] page {page} 没有解析到数据，停止")
                break
            all_rows.extend(rows)
            if page < args.pages:
                time.sleep(args.delay)

    save_csv(all_rows, args.out)
    print(f"[done] {len(all_rows)} 行 -> {args.out}")
    missing = unmapped_teams(all_rows)
    if missing:
        print(f"[提示] {len(missing)} 个队伍不在 {args.teams} 词典中，team_region 列已留空：")
        print("  " + ", ".join(missing))
    return 0


if __name__ == "__main__":
    sys.exit(main())
