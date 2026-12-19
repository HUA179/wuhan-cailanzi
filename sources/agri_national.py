# -*- coding: utf-8 -*-
"""
农业农村部「全国农产品批发市场价格信息系统」· 全国参考价
============================================================
站点：https://pfsc.agri.cn/（Vue SPA，接口无签名、无验证码，带浏览器 UA 即可）

用到的两个接口（分页参数必须放 **JSON body**，放 query 会被忽略）：
    POST /api/farmWeekly/pageList   {"pageNum":1,"pageSize":300}   周报，共 246 期
    POST /api/FarmDaily/list        {"pageNum":1,"pageSize":430}   日报，共 1369 期

一、周报（分品种水果周价，元/公斤）
    每期正文 HTML 里有 5 张表，最后一张是「表5 重点监测的水果价格及变化幅度」，
    表头固定为 产品种类/上周/本周/去年同期/环比/同比。
    这里**不按表序号取**，而是找含有至少 2 个已知水果名的表，
    因为历史期数里表格数量并不总是 5 张。
    → 52 周历史里每一个点都是官方发布的真实周价，historyReal=True。

二、日报（全国均价基准）
    每期正文是结构化好的句子，直接正则抽数：
        fruitsConclusion     → 重点监测的 6 种水果平均价格 X 元/公斤
        vegetablesConclusion → 28 种蔬菜平均价格 X 元/公斤
        animalConclusion     → 猪肉/牛肉/羊肉/鸡蛋/白条鸡
        aquaticConclusion    → 鲫鱼/鲤鱼/白鲢鱼/大带鱼
    → 日均值按「同一周网格」抽样，得到 52 个真实周点。

设计原则（与前三个源保持一致）：
    · 只抽官方明文写出的数字，绝不反推；
    · 某周官方没发（节假日/技术原因）→ 该点 None，不插值；
    · 单位本来就叫元/公斤，不做任何换算。
"""

import math
import re
import threading
import time
from datetime import datetime, timedelta

import requests
from bs4 import BeautifulSoup

BASE = "https://pfsc.agri.cn"
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/126.0 Safari/537.36")

TIMEOUT = 25
RETRY = 2

# 官方「6 种水果」固定就是这 6 个，缺一个都说明表没解析对
WEEKLY_FRUITS = ["富士苹果", "巨峰葡萄", "香蕉", "菠萝", "西瓜", "鸭梨"]

# 日报里可抽的全国基准：(显示名, 分类, 来源字段)
DAILY_ITEMS = [
    ("全国蔬菜均价", "蔬菜",   "vegetables"),
    ("全国水果均价", "水果",   "fruits"),
    ("全国猪肉",     "肉禽蛋", "animal"),
    ("全国牛肉",     "肉禽蛋", "animal"),
    ("全国羊肉",     "肉禽蛋", "animal"),
    ("全国鸡蛋",     "肉禽蛋", "animal"),
    ("全国白条鸡",   "肉禽蛋", "animal"),
    ("全国鲫鱼",     "水产",   "aquatic"),
    ("全国鲤鱼",     "水产",   "aquatic"),
    ("全国白鲢鱼",   "水产",   "aquatic"),
    ("全国大带鱼",   "水产",   "aquatic"),
]

# 周报里点名的品种 → 中性显示名（加「全国」前缀，避免和新发地的同名品类撞车）
WEEKLY_DISPLAY = {}          # 空表示直接用官方品种名，加前缀见 display_weekly()

_UA_HEADERS = {
    "User-Agent": UA,
    "Accept": "application/json, text/plain, */*",
    "Origin": BASE,
    "Referer": BASE + "/",
}

_local = threading.local()
_RE_NUM = re.compile(r"-?\d+(?:\.\d+)?")
_RE_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_RE_WS = re.compile(r"\s+")
_RE_AVG = re.compile(r"(\d+)种(?:蔬菜|水果)平均价格为\s*([\d.]+)\s*元/公斤")
_RE_AVG_FALLBACK = re.compile(r"平均价格为\s*([\d.]+)\s*元/公斤")
_RE_ITEM = re.compile(r"([\u4e00-\u9fa5]{2,5}?)(?:平均价格为)?\s*([\d.]+)\s*元/公斤")
_RE_SEG_SPLIT = re.compile(r"[；;。]")


def _sess():
    """每个线程复用独立 Session，减少重复握手开销。"""
    s = getattr(_local, "s", None)
    if s is None:
        s = requests.Session()
        s.headers.update(_UA_HEADERS)
        _local.s = s
    return s


def _post(path, body=None, params=None, timeout=TIMEOUT, retries=RETRY):
    """
    POST 接口，返回 content 字典；失败抛异常（不静默返回空）。

    注意这两个接口的分页参数位置**不一致**（实测）：
        /api/farmWeekly/pageList  只认 query params，放 body 会被当成默认第 1 页 10 条
        /api/FarmDaily/list       只认 JSON body，放 query 会被忽略
    所以 params 和 body 分开传，调用方自己决定放哪。
    """
    last = None
    for i in range(retries + 1):
        try:
            r = _sess().post(BASE + path, params=params or {}, json=body or {},
                             timeout=timeout)
            j = r.json()
            if j.get("code") != 200:
                raise RuntimeError("接口返回 code=%s %s" % (j.get("code"), j.get("message")))
            return j.get("content") or {}
        except Exception as e:
            last = "%s: %s" % (type(e).__name__, e)
            if i == retries:
                break
            time.sleep(1.0 * (i + 1))
    raise RuntimeError("%s 连续 %d 次失败（%s）" % (path, retries + 1, last))


# ---------------------------------------------------------------- 周报

def _num(s):
    m = _RE_NUM.search((s or "").replace(",", ""))
    return float(m.group()) if m else None


def parse_fruit_table(html):
    """
    从一期周报正文里抽「表5 水果价格」。

    返回 {品种: 本周价}（元/公斤）。抽不到返回 {}。
    不按表格序号取：只认「表头有 产品种类 + 本周，且行里出现 ≥2 个官方水果名」的表。
    """
    if not html:
        return {}
    soup = BeautifulSoup(html, "html.parser")
    for table in soup.find_all("table"):
        rows = [[c.get_text(strip=True) for c in tr.find_all(["td", "th"])]
                for tr in table.find_all("tr")]
        rows = [r for r in rows if r]
        if len(rows) < 3:
            continue
        head = rows[0]
        if "产品种类" not in head or "本周" not in head:
            continue
        i_name = head.index("产品种类")
        i_cur = head.index("本周")
        hits, out = 0, {}
        for cells in rows[1:]:
            # 表头第二行是「单位（元/公斤） | （%）」，只有 2 格，跳过
            if len(cells) <= max(i_name, i_cur):
                continue
            name = _RE_WS.sub("", cells[i_name])
            if name not in WEEKLY_FRUITS:
                continue
            v = _num(cells[i_cur])
            if v is None or v <= 0 or v > 500:
                continue
            out[name] = round(v, 2)
            hits += 1
        if hits >= 2:
            return out
    return {}


def fetch_weekly_rows(page_size=120):
    """
    拉最近周报（默认 120 期，够覆盖 52 周 + 停更余量），返回按日期**降序**的 [{date, content}]。

    只做元数据整理，不解析表5 —— 解析哪几期由 collect() 按需决定，
    避免为了 52 周数据把全部历史 HTML 全嚼一遍。
    """
    content = _post("/api/farmWeekly/pageList", params={"pageNum": 1, "pageSize": page_size})
    rows = content.get("list") or []
    out = []
    for r in rows:
        d = (r.get("weeklyTime") or "")[:10]
        if not _RE_DATE.match(d):
            continue
        out.append({"date": d, "content": r.get("content") or ""})
    out.sort(key=lambda x: x["date"], reverse=True)
    return out


# ---------------------------------------------------------------- 日报


def parse_daily_row(row):
    """
    解析一期日报，返回 {字段: {品种: 价格}}。

    正文是官方写好的句子，这里只做「切开句子 + 取数字」，不做任何推断：
        猪肉平均价格为15.76元/公斤，比昨天下降0.6%；牛肉72.81元/公斤…
    """
    out = {"vegetables": {}, "fruits": {}, "animal": {}, "aquatic": {}}

    for field, key in (("vegetablesConclusion", "vegetables"),
                       ("fruitsConclusion", "fruits")):
        txt = row.get(field) or ""
        m = _RE_AVG.search(txt) or _RE_AVG_FALLBACK.search(txt)
        if m:
            val = m.groups()[-1]
            try:
                out[key]["均价"] = round(float(val), 2)
            except (TypeError, ValueError):
                pass

    for field, key in (("animalConclusion", "animal"), ("aquaticConclusion", "aquatic")):
        txt = row.get(field) or ""
        if "元/公斤" not in txt:
            continue
        for seg in _RE_SEG_SPLIT.split(txt):
            m = _RE_ITEM.search(seg)
            if not m:
                continue
            name, val = m.group(1), m.group(2)
            name = name.replace("平均价格为", "").strip()
            if not name:
                continue
            try:
                v = float(val)
            except (TypeError, ValueError):
                continue
            if math.isfinite(v) and 0 < v < 1000:
                out[key][name] = round(v, 2)
        # 精确兜底：若原文措辞含前导词或省去「平均」二字，按已知品种名再匹配一次
        for display, _cat, f_key in DAILY_ITEMS:
            if f_key != key:
                continue
            target_name = display.replace("全国", "")
            if target_name in out[key]:
                continue
            m_fb = re.search(
                re.escape(target_name) + r"(?:平均价格为|价格为|均价为|平均价为|为)?\s*([\d.]+)\s*元/公斤",
                txt,
            )
            if m_fb:
                try:
                    vf = float(m_fb.group(1))
                except (TypeError, ValueError):
                    continue
                if math.isfinite(vf) and 0 < vf < 1000:
                    out[key][target_name] = round(vf, 2)
    return out


def fetch_daily_rows(days=430):
    """
    拉最近 N 期日报（接口默认一页 10 条，pageSize 必须写在 body 里）。
    返回按日期升序的 [{date, values}]。
    """
    content = _post("/api/FarmDaily/list", {"pageNum": 1, "pageSize": int(days)})
    rows = content.get("list") or []
    out = []
    for r in rows:
        d = (r.get("daylyDate") or "")[:10]
        if not _RE_DATE.match(d):
            continue
        out.append({"date": d, "values": parse_daily_row(r)})
    out.sort(key=lambda x: x["date"])
    return out


# ---------------------------------------------------------------- 组装

def _grid(last_date, weeks):
    """以最后发布日期为锚，往前取 weeks 个 7 天间隔的日期（升序）。"""
    d0 = datetime.strptime(last_date, "%Y-%m-%d")
    return [(d0 - timedelta(weeks=i)).strftime("%Y-%m-%d") for i in range(weeks - 1, -1, -1)]


def _pick(points, target, tol_days=3):
    """
    在 [(date, value)] 里找最接近 target 的一天（±tol_days 内），返回 value 或 None。

    官方周报/日报在节假日会停更，宁可在图上留一个断口，也不把上周的价格
    搬到本周来充当「本周数据」。
    """
    if not points:
        return None
    t0 = datetime.strptime(target, "%Y-%m-%d")
    best, best_gap = None, None
    for d, v in points:
        try:
            dt = d if isinstance(d, datetime) else datetime.strptime(d, "%Y-%m-%d")
            gap = abs((dt - t0).days)
        except Exception:
            continue
        if gap <= tol_days and (best_gap is None or gap < best_gap):
            best, best_gap = v, gap
    return best


def _covered(parsed_dates, dates, tol=3):
    """网格里每一天是否都能在 ±tol 天内找到一期已解析的周报。"""
    parsed_dt = [datetime.strptime(p, "%Y-%m-%d") for p in parsed_dates]
    for d in dates:
        t = datetime.strptime(d, "%Y-%m-%d")
        if not any(abs((p - t).days) <= tol for p in parsed_dt):
            return False
    return True


def collect(weeks=52, daily_days=430, log=print):
    """
    抓全国参考数据，周报（6 种水果）与日报（11 项全国均价基准）使用各自独立的时间轴与 latest，
    避免周报滞后把每天更新的日报锁死在旧日期。

    返回：
        {
          "dates": [周报 52 周网格],
          "latest": "周报与日报中较新的日期",
          "weekly_latest": "...",
          "daily_latest": "...",
          "series": {显示名: {"category":..., "values":[52], "obs":..., "dates":[52], "latest":..., "granularity":...} },
          "stats": {...}
        }
    series 里的 values 与其自身 dates 一一对应，缺数据的位置是 None。
    """
    result = {"dates": [], "latest": None, "weekly_latest": None, "daily_latest": None, "series": {}, "stats": {}}

    rows = fetch_weekly_rows(page_size=max(weeks + 40, 120))
    if not rows:
        raise RuntimeError("周报接口没返回任何期数")

    # 从最新往回解析，凑满 52 个网格点就停；周报锚点取最新一期【成功解析出表5】的日期
    parsed = []
    cap = min(len(rows), weeks + 30)
    prelim_dates = _grid(rows[0]["date"], weeks)
    for row in rows[:cap]:
        fruits = parse_fruit_table(row["content"])
        if fruits:
            parsed.append({"date": row["date"], "fruits": fruits})
        if len(parsed) >= weeks and _covered([p["date"] for p in parsed], prelim_dates):
            break
    parsed.sort(key=lambda x: x["date"])

    log("  周报 %d 期可用，解析 %d 份（%s ~ %s），表5 成功 %d 份"
        % (len(rows), min(cap, len(rows)),
           rows[min(cap, len(rows)) - 1]["date"], rows[0]["date"], len(parsed)))
    if not parsed:
        raise RuntimeError("周报一份都没解析出水果表，格式可能变了")

    weekly_latest = parsed[-1]["date"]
    weekly_dates = _grid(weekly_latest, weeks)
    result["dates"] = weekly_dates
    result["weekly_latest"] = weekly_latest

    # 每个水果品种一条 (date, price) 序列，按周报网格抽样
    for fruit in WEEKLY_FRUITS:
        pts = [(x["date"], x["fruits"][fruit]) for x in parsed if fruit in x["fruits"]]
        values = [_pick(pts, d) for d in weekly_dates]
        result["series"]["全国" + fruit] = {
            "category": "水果",
            "values": values,
            "obs": len([v for v in values if v is not None]),
            "dates": weekly_dates,
            "latest": weekly_latest,
            "granularity": "weekly",
        }

    # ---- 日报：独立锚定 daily[-1]["date"] ----
    daily = fetch_daily_rows(daily_days)
    log("  日报 %d 期（%s ~ %s）"
        % (len(daily), daily[0]["date"] if daily else "-", daily[-1]["date"] if daily else "-"))
    daily_latest = daily[-1]["date"] if daily else weekly_latest
    daily_dates = _grid(daily_latest, weeks)
    result["daily_latest"] = daily_latest if daily else None
    result["latest"] = max(weekly_latest, daily_latest)

    def day_points(field, name=None):
        pts = []
        for row in daily:
            bucket = row["values"].get(field) or {}
            v = bucket.get("均价") if name is None else bucket.get(name)
            if v:
                pts.append((row["date"], v))
        return pts

    for display, cat, field in DAILY_ITEMS:
        if field in ("vegetables", "fruits"):
            pts = day_points(field)
        else:
            # animal/aquatic 段落里的品种名和显示名对应关系：全国猪肉 → 猪肉
            pts = day_points(field, display.replace("全国", ""))
        values = [_pick(pts, d, tol_days=4) for d in daily_dates]
        result["series"][display] = {
            "category": cat,
            "values": values,
            "obs": len([v for v in values if v is not None]),
            "dates": daily_dates,
            "latest": daily_latest,
            "granularity": "daily",
        }

    result["stats"] = {
        "weekly_issues": len(rows),          # 站点上总共有多少期
        "weekly_parsed": len(parsed),        # 实际解析成功多少期
        "weekly_span": (parsed[0]["date"], parsed[-1]["date"]) if parsed else None,
        "weekly_latest": weekly_latest,
        "daily_rows": len(daily),
        "daily_latest": daily[-1]["date"] if daily else None,
    }
    return result
