# -*- coding: utf-8 -*-
"""
离线单元测试（不联网）
=====================
覆盖三件最容易悄悄坏掉的事：
    1. 品种映射表（错一个，橘子价就会被苹果价污染）
    2. 周报表5解析（表格序号在历史期数里会变）
    3. 日报句子抽数（正则抽错一位，全国基准全歪）

再覆盖城市配置的载入与报错行为。

运行：python -m unittest discover -s tests -v
"""

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from cities import load_city              # noqa: E402
from sources import agri_national, variety_map, xinfadi   # noqa: E402


# ---------------------------------------------------------------- 映射表

class TestVarietyMap(unittest.TestCase):
    def test_apple(self):
        for name in ["富士", "花牛", "黄元帅", "嘎啦", "辽宁寒富苹果", "蛇果", "123沙果（K9）"]:
            if name.startswith("123"):
                # 沙果不是苹果，必须映射不到
                self.assertIsNone(variety_map.classify(name), name)
            else:
                self.assertEqual(variety_map.classify(name), "apple", name)

    def test_citrus(self):
        # 「金秋砂糖桔」含「糖」字，黑名单若不是整词就会误杀
        for name in ["蜜桔", "叶桔", "金秋砂糖桔", "爱媛", "沃柑", "丑橘"]:
            self.assertEqual(variety_map.classify(name), "citrus", name)

    def test_watermelon(self):
        # 「无籽西瓜」含「籽」字，黑名单若写成单字也会误杀
        for name in ["无籽西瓜", "甜王", "麒麟", "黑美人", "特小凤"]:
            self.assertEqual(variety_map.classify(name), "watermelon", name)

    def test_dried_and_nuts_excluded(self):
        for name in ["香蕉干", "葡萄干", "核桃", "板栗", "葵花籽", "五香花生米", "猕猴桃干"]:
            self.assertIsNone(variety_map.classify(name), name)

    def test_ambiguous_stays_unknown(self):
        # 青州蜜在多地指青州蜜桃，不能算橘子；橙/柚/柠檬也不算橘子
        for name in ["青州蜜", "脐橙", "蜜柚", "柠檬", "哈密瓜", "玉菇", "鸡心果"]:
            self.assertIsNone(variety_map.classify(name), name)

    def test_spec_suffix_stripped(self):
        self.assertEqual(variety_map.classify("红香酥梨（纸箱）"), None)   # 梨不在四类里
        self.assertEqual(variety_map.classify("富士（纸箱）"), "apple")

    def test_display_and_category(self):
        self.assertEqual(variety_map.display_of("citrus"), "橘子")
        self.assertEqual(variety_map.category_of("apple"), "水果")


# ---------------------------------------------------------------- 周报表5

FRUIT_TABLE_HTML = """
<div><p>表4 上涨蔬菜</p>
<table><tr><th>产品种类</th><th>上周</th><th>本周</th><th>环比</th></tr>
<tr><td>青椒</td><td>4.40</td><td>4.07</td><td>-7.5%</td></tr></table>
<p>表5 重点监测的水果价格及变化幅度</p>
<table>
<tr><th>产品种类</th><th>上周</th><th>本周</th><th>去年同期</th><th>环比</th><th>同比</th></tr>
<tr><td>单位（元/公斤）</td><td>（%）</td></tr>
<tr><td>鸭梨</td><td>5.37</td><td>5.28</td><td>5.52</td><td>-1.7%</td><td>-4.3%</td></tr>
<tr><td>富士苹果</td><td>8.96</td><td>8.91</td><td>9.34</td><td>-0.6%</td><td>-4.6%</td></tr>
<tr><td>巨峰葡萄</td><td>9.84</td><td>9.82</td><td>9.98</td><td>-0.2%</td><td>-1.6%</td></tr>
<tr><td>香蕉</td><td>4.94</td><td>4.89</td><td>4.99</td><td>-1.0%</td><td>-2.0%</td></tr>
<tr><td>菠萝</td><td>7.45</td><td>7.39</td><td>8.86</td><td>-0.8%</td><td>-16.6%</td></tr>
<tr><td>西瓜</td><td>3.52</td><td>3.65</td><td>3.69</td><td>3.7%</td><td>-1.1%</td></tr>
</table></div>
"""


class TestWeeklyParse(unittest.TestCase):
    def test_parse_table5(self):
        got = agri_national.parse_fruit_table(FRUIT_TABLE_HTML)
        self.assertEqual(len(got), 6)
        self.assertEqual(got["富士苹果"], 8.91)
        self.assertEqual(got["西瓜"], 3.65)
        # 蔬菜表不能被当成水果表
        self.assertNotIn("青椒", got)

    def test_empty(self):
        self.assertEqual(agri_national.parse_fruit_table(""), {})
        self.assertEqual(agri_national.parse_fruit_table("<p>无表格</p>"), {})

    def test_grid_length(self):
        dates = agri_national._grid("2026-10-12", 5)
        self.assertEqual(len(dates), 5)
        self.assertEqual(dates[-1], "2026-10-12")
        self.assertEqual(dates[0], "2026-09-14")

    def test_pick_tolerance(self):
        pts = [("2026-10-01", 5.0), ("2026-10-08", 6.0)]
        self.assertEqual(agri_national._pick(pts, "2026-10-09"), 6.0)       # 1 天内
        self.assertIsNone(agri_national._pick(pts, "2026-10-20"))           # 超出容差 → None


# ---------------------------------------------------------------- 日报抽数

DAILY_ROW = {
    "daylyDate": "2026-10-21 00:00:00",
    "fruitsConclusion": "重点监测的6种水果平均价格为6.78元/公斤，比昨天上升1.6%。",
    "vegetablesConclusion": "重点监测的28种蔬菜平均价格为4.18元/公斤，比昨天上升0.7%；",
    "animalConclusion": ("猪肉平均价格为15.76元/公斤，比昨天下降0.6%；牛肉72.81元/公斤，"
                         "比昨天下降1.0%；羊肉67.32元/公斤，比昨天下降1.5%；"
                         "鸡蛋9.48元/公斤，比昨天下降0.9%；白条鸡17.02元/公斤，比昨天下降1.2%。"),
    "aquaticConclusion": ("鲫鱼19.56元/公斤，比昨天上升0.8%；鲤鱼13.99元/公斤，比昨天上升0.9%；"
                          "白鲢鱼10.2元/公斤，比昨天上升1.6%；大带鱼42.09元/公斤，比昨天上升0.5%。"),
}


class TestDailyParse(unittest.TestCase):
    def test_values(self):
        v = agri_national.parse_daily_row(DAILY_ROW)
        self.assertEqual(v["fruits"]["均价"], 6.78)
        self.assertEqual(v["vegetables"]["均价"], 4.18)
        self.assertEqual(v["animal"]["猪肉"], 15.76)
        self.assertEqual(v["animal"]["牛肉"], 72.81)
        self.assertEqual(v["animal"]["白条鸡"], 17.02)
        self.assertEqual(v["aquatic"]["鲫鱼"], 19.56)
        self.assertEqual(v["aquatic"]["大带鱼"], 42.09)

    def test_missing_fields_do_not_raise(self):
        v = agri_national.parse_daily_row({"daylyDate": "2026-01-01 00:00:00"})
        self.assertEqual(v["fruits"], {})
        self.assertEqual(v["animal"], {})

    def test_every_daily_item_has_parser(self):
        """DAILY_ITEMS 里每一项都必须能从日报里抽出来，否则就是配置写错了。"""
        v = agri_national.parse_daily_row(DAILY_ROW)
        for display, _cat, field in agri_national.DAILY_ITEMS:
            key = "均价" if field in ("vegetables", "fruits") else display.replace("全国", "")
            self.assertIn(key, v[field], "%s 抽不到" % display)


# ---------------------------------------------------------------- 新发地聚合

XINFADI_ROWS = [
    {"prodCat": "水果", "prodName": "富士", "avgPrice": "3.8", "unitInfo": "斤"},
    {"prodCat": "水果", "prodName": "花牛", "avgPrice": "4.2", "unitInfo": "斤"},
    {"prodCat": "水果", "prodName": "黄元帅", "avgPrice": "4.0", "unitInfo": "斤"},
    {"prodCat": "水果", "prodName": "香蕉干", "avgPrice": "20", "unitInfo": "斤"},
    {"prodCat": "水果", "prodName": "蜜桔", "avgPrice": "2.5", "unitInfo": "斤"},
    {"prodCat": "水果", "prodName": "澳柑", "avgPrice": "9.9", "unitInfo": "箱"},
    {"prodCat": "水果", "prodName": "青州蜜", "avgPrice": "3.0", "unitInfo": "斤"},
    {"prodCat": "蔬菜", "prodName": "大白菜", "avgPrice": "0.38", "unitInfo": "斤"},
]


class TestXinfadiAggregate(unittest.TestCase):
    def test_median_and_unit(self):
        agg, _unm = xinfadi.aggregate(XINFADI_ROWS)
        # 苹果三个品种 3.8/4.2/4.0 斤价 → ×2 = 7.6/8.4/8.0，中位数 8.0
        self.assertEqual(agg["apple"]["price"], 8.0)
        self.assertEqual(agg["apple"]["n"], 3)
        # 橘子只认蜜桔（澳柑按箱卖，口径不同，跳过）
        self.assertEqual(agg["citrus"]["price"], 5.0)
        self.assertEqual(agg["citrus"]["n"], 1)

    def test_no_blacklisted_or_vegetable(self):
        agg, unm = xinfadi.aggregate(XINFADI_ROWS)
        self.assertNotIn("banana", agg)              # 香蕉干不算香蕉
        self.assertNotIn("watermelon", agg)
        self.assertEqual(unm.get("香蕉干"), 1)
        self.assertEqual(unm.get("青州蜜"), 1)
        self.assertNotIn("大白菜", unm)               # 蔬菜根本不进水果统计


# ---------------------------------------------------------------- 城市配置

class TestCity(unittest.TestCase):
    def test_wuhan(self):
        c = load_city("wuhan")
        self.assertEqual(c["id"], "wuhan")
        self.assertEqual(c["name"], "武汉")
        self.assertEqual(c["area_code"], "420100")
        self.assertEqual(c["local_unit_label"], "元/500g")
        self.assertTrue(c["fgj"]["api"])
        self.assertTrue(c["category_map"]["肉禽蛋"])
        self.assertTrue(c["use_national"])

    def test_unknown_city_raises(self):
        with self.assertRaises(ValueError):
            load_city("atlantis")

    def test_required_fields(self):
        from cities.base import make_city
        with self.assertRaises(ValueError):
            make_city(id="x")


# ---------------------------------------------------------------- 回归保护（离线）

class TestFetchLogic(unittest.TestCase):
    def test_variety_norm_malformed_brackets(self):
        # 逆序或未闭合括号不能抛 ValueError
        self.assertEqual(variety_map.classify("）富士（纸箱"), "apple")
        self.assertEqual(variety_map.classify(")富士("), "apple")
        self.assertIsNone(variety_map.classify("（未闭合"))

    def test_pick_cheapest_supermarket_tie_prefers_zhongbai(self):
        import fetch_data
        stores = [
            {"name": "沃尔玛江汉路店", "prices": {"鸡蛋": 4.20, "丝瓜": 5.00}},
            {"name": "中百仓储关山店", "prices": {"鸡蛋": 4.20, "丝瓜": 5.50}},
        ]
        price, store = fetch_data.pick_cheapest_supermarket(stores, "鸡蛋")
        self.assertEqual((price, store), (4.20, "中百仓储关山店"))
        price2, store2 = fetch_data.pick_cheapest_supermarket(stores, "丝瓜")
        self.assertEqual((price2, store2), (5.00, "沃尔玛江汉路店"))

    def test_price_sane(self):
        import fetch_data
        self.assertTrue(fetch_data.price_sane(10.0, 12.0, 1))
        self.assertFalse(fetch_data.price_sane(10.0, 25.0, 1))   # 超 +120%
        self.assertFalse(fetch_data.price_sane(10.0, 4.0, 1))    # 超 -55%
        self.assertTrue(fetch_data.price_sane(10.0, 25.0, 5))    # 长期停报复出放行

    def test_norm_history_keeps_none_gaps(self):
        import fetch_data
        h = fetch_data.norm_history([1.2, None, -3, 2.5], weeks=5)
        self.assertEqual(h, [None, 1.2, None, None, 2.5])

    def test_append_price_same_day_idempotent_and_no_backdate(self):
        import fetch_data
        item = {
            "name": "测试菜",
            "source": fetch_data.LOCAL_SOURCE_NAME,
            "currentPrice": 5.0,
            "updated": "2026-10-20",
            "history": [None] * 50 + [4.8, 5.0],
            "historyDates": fetch_data.dates_ending(52, "2026-10-20"),
            "prevObsAge": 2,
            "obsWeeks": 2,
        }
        # 同日重跑：覆盖末位，不增加 obsWeeks，不篡改 prevObsAge
        self.assertTrue(fetch_data.append_price(item, 5.1, "2026-10-20", gap_weeks=1))
        self.assertEqual(item["currentPrice"], 5.1)
        self.assertEqual(item["obsWeeks"], 2)
        self.assertEqual(item["prevObsAge"], 2)
        # 历史日期不能倒退覆盖
        self.assertFalse(fetch_data.append_price(item, 4.9, "2026-10-19", gap_weeks=1))
        self.assertEqual(item["updated"], "2026-10-20")


# ---------------------------------------------------------------- 第一批 P0 止损回归

class TestBatch1Resilience(unittest.TestCase):
    def _make_old_fixture(self):
        import fetch_data
        dates = fetch_data.dates_ending(52, "2026-12-18")
        # 构造 10 周以上发改委真实历史（满足 build_cat_index >= 8 锚点）
        fgj_hist = [round(3.0 + (i % 5) * 0.2, 2) for i in range(52)]
        items = [
            {
                "id": 1,
                "name": "花菜",
                "rawName": "花菜",
                "pinyin": "hc",
                "category": "蔬菜",
                "unit": "500g",
                "currentPrice": fgj_hist[-1],
                "supermarketPrice": 4.2,
                "storeName": "中百仓储",
                "yearPosition": 50,
                "history": list(fgj_hist),
                "historyDates": list(dates),
                "historyKind": "real",
                "historyReal": True,
                "prevObs": fgj_hist[-2],
                "prevObsAge": 1,
                "obsWeeks": 52,
                "source": fetch_data.LOCAL_SOURCE_NAME,
                "updated": "2026-12-18",
            },
            {
                "id": 2,
                "name": "猪五花肉",
                "rawName": "猪五花肉",
                "pinyin": "zwhr",
                "category": "肉禽蛋",
                "unit": "500g",
                "currentPrice": 10.98,
                "supermarketPrice": 10.98,
                "storeName": "中百仓储",
                "yearPosition": None,
                "history": [None] * 51 + [10.98],
                "historyDates": list(dates),
                "historyKind": "none",
                "historyReal": False,
                "prevObs": None,
                "prevObsAge": None,
                "obsWeeks": 1,
                "source": fetch_data.SUPER_EXTRA.get("source") or "发改委·商超",
                "updated": "2026-12-16",
            },
            {
                "id": 3,
                "name": "豇豆",
                "rawName": "豇豆",
                "pinyin": "jd",
                "category": "蔬菜",
                "unit": "500g",
                "currentPrice": 4.0,
                "supermarketPrice": None,
                "storeName": "",
                "yearPosition": 50,
                "history": [round(4.0, 2)] * 52,
                "historyDates": list(dates),
                "historyKind": "index",
                "historyReal": False,
                "prevObs": None,
                "prevObsAge": None,
                "obsWeeks": 52,
                "source": "农业农村局·批发",
                "updated": "2026-12-18",
            },
        ]
        # 补足全国参考与新发地旧数据
        items.append({
            "id": 4, "name": "全国猪肉", "rawName": "全国猪肉", "pinyin": "qgzr",
            "category": "肉禽蛋", "unit": "kg", "unitLabel": "元/公斤",
            "currentPrice": 15.38, "supermarketPrice": None, "storeName": "",
            "yearPosition": 50, "history": [15.0] * 52, "historyDates": list(dates),
            "historyKind": "real", "historyReal": True, "prevObs": 15.0,
            "prevObsAge": 1, "obsWeeks": 52, "source": "全国参考", "updated": "2026-12-07",
        })
        items.append({
            "id": 5, "name": "苹果", "rawName": "苹果", "pinyin": "pg",
            "category": "水果", "unit": "kg", "unitLabel": "元/公斤",
            "currentPrice": 6.3, "supermarketPrice": None, "storeName": "",
            "yearPosition": 50, "history": [6.0] * 52, "historyDates": list(dates),
            "historyKind": "real", "historyReal": True, "prevObs": 6.0,
            "prevObsAge": 1, "obsWeeks": 52, "source": "新发地·批发", "updated": "2026-12-17",
        })
        return items, dates

    def test_full_fetch_single_week_none_does_not_crash(self):
        import json
        import tempfile
        from unittest import mock
        import fetch_data

        with tempfile.TemporaryDirectory() as td:
            out_file = os.path.join(td, "data.json")
            probe_date = "2026-12-18"
            probe_rows = {"花菜": {"avg": 3.8, "max": 4.0, "min": 3.5, "unit": "元/500g", "spec": ""}}

            def fake_daily(d):
                # 模拟中间某一周返回 None（网络超时）
                if d == "2026-10-02":
                    return None
                return {"花菜": {"avg": 3.5, "max": 4.0, "min": 3.0, "unit": "元/500g", "spec": ""}}

            def fake_latest():
                fetch_data._LAST_FGJ_PROBE = (probe_date, probe_rows)
                return probe_date

            with mock.patch.object(fetch_data, "DATA_FILE", out_file), \
                 mock.patch.object(fetch_data, "fgj_latest_date", side_effect=fake_latest), \
                 mock.patch.object(fetch_data, "fgj_daily", side_effect=fake_daily), \
                 mock.patch.object(fetch_data, "fgj_supermarkets", return_value=[]), \
                 mock.patch.object(fetch_data, "latest_article_urls", return_value=[]), \
                 mock.patch.object(fetch_data, "sw_fetch", return_value={"ok": False, "date": None, "rows": {}, "reason": "图", "url": "", "title": ""}), \
                 mock.patch.object(fetch_data, "add_reference", side_effect=lambda items, idx, old_items=None: (items, idx)):
                fetch_data.full_fetch()

            saved = json.load(open(out_file, encoding="utf-8"))
            cauli = next(x for x in saved if x["name"] == "花菜")
            self.assertEqual(cauli["currentPrice"], 3.8)
            self.assertEqual(cauli["obsWeeks"], 51)
            self.assertIn(None, cauli["history"])

    def test_fgj_unreachable_restores_first_and_keeps_nyncj_history_and_super(self):
        import io
        import json
        import tempfile
        from contextlib import redirect_stdout
        from unittest import mock
        import fetch_data

        old_items, _dates = self._make_old_fixture()
        with tempfile.TemporaryDirectory() as td:
            out_file = os.path.join(td, "data.json")
            with open(out_file, "w", encoding="utf-8") as f:
                json.dump(old_items, f, ensure_ascii=False)

            # 模拟农业局原始表含同名「花菜」（批发价 1.5），以及独有「小白菜」（批发价 2.2）
            # 文章日期故意设为 2026-12-01（陈旧 > 3 天），验证 full_fetch 打印 WARNING 但不丢弃且写文章真实日期
            def fake_urls(col, take, base=None):
                if "scpfjg" in col:
                    return ["https://nyncj.wuhan.gov.cn/zwgk_25/202612/t20261201_100.shtml"]
                return []

            def fake_parse(url):
                return [{"name": "花菜", "price": 1.5}, {"name": "小白菜", "price": 2.2}]

            buf = io.StringIO()
            with mock.patch.object(fetch_data, "DATA_FILE", out_file), \
                 mock.patch.object(fetch_data, "fgj_latest_date", return_value=None), \
                 mock.patch.object(fetch_data, "latest_article_urls", side_effect=fake_urls), \
                 mock.patch.object(fetch_data, "parse_price_table", side_effect=fake_parse), \
                 mock.patch.object(fetch_data, "sw_fetch", return_value={"ok": False, "date": None, "rows": {}, "reason": "图", "url": "", "title": ""}), \
                 mock.patch.object(fetch_data.agri_national, "collect", side_effect=RuntimeError("boom")), \
                 mock.patch.object(fetch_data.xinfadi, "collect", side_effect=RuntimeError("boom")), \
                 redirect_stdout(buf):
                fetch_data.full_fetch()

            log_txt = buf.getvalue()
            self.assertIn("[WARNING] 数据源陈旧 | 农业农村局·蔬菜", log_txt)
            saved = json.load(open(out_file, encoding="utf-8"))
            by_name = {x["name"]: x for x in saved}
            # 重名「花菜」必须保留发改委零售价，绝不能被批发价 1.5 覆写
            self.assertEqual(by_name["花菜"]["source"], fetch_data.LOCAL_SOURCE_NAME)
            self.assertEqual(by_name["花菜"]["currentPrice"], old_items[0]["currentPrice"])
            # 猪五花肉商超快照不丢
            self.assertIn("猪五花肉", by_name)
            self.assertEqual(by_name["猪五花肉"]["source"], "发改委·商超")
            # 小白菜入库且保留反算的分类指数历史（非全空）、真实文章日期、真实 obsWeeks
            self.assertIn("小白菜", by_name)
            self.assertEqual(by_name["小白菜"]["updated"], "2026-12-01")
            self.assertEqual(by_name["小白菜"]["historyKind"], "index")
            self.assertEqual(by_name["小白菜"]["obsWeeks"], sum(1 for v in by_name["小白菜"]["history"] if v is not None))
            # 失败的全国参考与新发地已从旧基准继承
            self.assertIn("全国猪肉", by_name)
            self.assertIn("苹果", by_name)
            self.assertIn("全国参考", fetch_data.LAST_FALLBACK_SOURCES)
            self.assertIn("新发地·批发", fetch_data.LAST_FALLBACK_SOURCES)

    def test_save_items_rejects_nan(self):
        import tempfile
        from unittest import mock
        import fetch_data

        with tempfile.TemporaryDirectory() as td:
            out_file = os.path.join(td, "data.json")
            bad = [{
                "id": 1, "name": "脏菜", "category": "蔬菜",
                "currentPrice": float("nan"), "history": [1.0] * 52,
                "historyDates": fetch_data.dates_ending(52, "2026-12-18"),
                "historyKind": "real", "historyReal": True, "updated": "2026-12-18",
            }]
            with mock.patch.object(fetch_data, "DATA_FILE", out_file):
                with self.assertRaises(ValueError):
                    fetch_data.save_items(bad, tag="测试")

    def test_index_gh_401_no_retry_and_409_refreshes_sha(self):
        import io
        import json
        import tempfile
        import urllib.error
        from unittest import mock
        import index as scf_index

        def make_http_err(code, msg):
            return urllib.error.HTTPError("https://api.github.com/test", code, msg, {}, io.BytesIO(b""))

        with mock.patch.object(scf_index, "GH_TOKEN", "dummy"), \
             mock.patch.object(scf_index.urllib.request, "urlopen", side_effect=make_http_err(401, "Unauthorized")) as m_open:
            with self.assertRaises(urllib.error.HTTPError) as ctx:
                scf_index._gh("https://api.github.com/test", retries=3)
            self.assertEqual(ctx.exception.code, 401)
            self.assertEqual(m_open.call_count, 1)

        with tempfile.TemporaryDirectory() as td:
            p = os.path.join(td, "data.json")
            with open(p, "wb") as f:
                f.write(b'[{"a":1}]')
            calls = []

            def fake_gh(url, method="GET", payload=None, retries=3):
                calls.append((method, (payload or {}).get("sha")))
                if method == "PUT" and len(calls) == 1:
                    raise make_http_err(409, "Conflict")
                if method == "GET":
                    return {"sha": "freshsha123456"}
                return {"content": {"sha": "newsha123456"}}

            with mock.patch.object(scf_index, "WORK_DIR", td), \
                 mock.patch.object(scf_index, "_gh", side_effect=fake_gh):
                pushed = scf_index.push_data_json("oldsha")
            self.assertTrue(pushed)
            self.assertEqual(calls, [("PUT", "oldsha"), ("GET", None), ("PUT", "freshsha123456")])

    def test_index_verify_per_source_and_rollback_guard(self):
        import json
        import tempfile
        from unittest import mock
        import index as scf_index

        dates = ["2026-12-18"] * 52

        def mk(src, n, real=False, blank=False):
            return [{
                "name": f"{src}-{i}",
                "source": src,
                "currentPrice": 5.0,
                "history": [None] * 52 if blank else [5.0] * 52,
                "historyDates": dates,
                "historyReal": real,
                "updated": "2026-12-18",
            } for i in range(n)]

        with tempfile.TemporaryDirectory() as td:
            # 1) 缺全国参考应被分源下限拦截
            p1 = os.path.join(td, "d1.json")
            data1 = mk("武汉市发改委", 40, real=True) + mk("农业农村局·批发", 100) + mk("新发地·批发", 4, real=True)
            json.dump(data1, open(p1, "w", encoding="utf-8"), ensure_ascii=False)
            with self.assertRaises(RuntimeError):
                scf_index.verify(p1)

            # 2) 农业局全部空白历史应被拦截
            p2 = os.path.join(td, "d2.json")
            data2 = mk("武汉市发改委", 40, real=True) + mk("农业农村局·批发", 100, blank=True) + mk("全国参考", 17, real=True) + mk("新发地·批发", 4, real=True)
            json.dump(data2, open(p2, "w", encoding="utf-8"), ensure_ascii=False)
            with self.assertRaises(RuntimeError):
                scf_index.verify(p2)

            # 3) 正常数据通过 verify
            p3 = os.path.join(td, "d3.json")
            data3 = mk("武汉市发改委", 40, real=True) + mk("农业农村局·批发", 100) + mk("全国参考", 17, real=True) + mk("新发地·批发", 4, real=True)
            json.dump(data3, open(p3, "w", encoding="utf-8"), ensure_ascii=False)
            self.assertEqual(scf_index.verify(p3), (161, 61))

            # 4) use_bundled + 降级继承必须拦截防回滚
            with mock.patch.object(scf_index, "_PULL_WAS_REMOTE", False), \
                 mock.patch.object(scf_index, "_REMOTE_MAX_UPDATED", ""):
                with self.assertRaises(RuntimeError):
                    scf_index.guard_against_rollback(p3, ["全国参考"])


class TestBatch2Sources(unittest.TestCase):
    def test_agri_national_weekly_and_daily_independent_anchors(self):
        from unittest import mock

        weekly_rows = [
            {"date": "2026-12-14", "content": "<p>无水果表</p>"},
            {"date": "2026-12-07", "content": FRUIT_TABLE_HTML},
        ]
        daily_rows = [
            {"date": "2026-12-18", "values": agri_national.parse_daily_row(DAILY_ROW)},
        ]
        with mock.patch.object(agri_national, "fetch_weekly_rows", return_value=weekly_rows), \
             mock.patch.object(agri_national, "fetch_daily_rows", return_value=daily_rows):
            res = agri_national.collect(weeks=5)

        self.assertEqual(res["weekly_latest"], "2026-12-07")
        self.assertEqual(res["daily_latest"], "2026-12-18")
        self.assertEqual(res["latest"], "2026-12-18")
        self.assertEqual(res["series"]["全国富士苹果"]["latest"], "2026-12-07")
        self.assertEqual(res["series"]["全国富士苹果"]["dates"][-1], "2026-12-07")
        self.assertEqual(res["series"]["全国富士苹果"]["granularity"], "weekly")
        self.assertEqual(res["series"]["全国猪肉"]["latest"], "2026-12-18")
        self.assertEqual(res["series"]["全国猪肉"]["dates"][-1], "2026-12-18")
        self.assertEqual(res["series"]["全国猪肉"]["granularity"], "daily")

    def test_build_ref_items_trailing_none_prev_obs_not_self(self):
        import fetch_data
        res = {
            "dates": ["2026-11-30", "2026-12-07", "2026-12-14"],
            "latest": "2026-12-14",
            "series": {
                "全国富士苹果": {
                    "category": "水果",
                    "values": [8.0, 9.0, None],
                    "dates": ["2026-11-30", "2026-12-07", "2026-12-14"],
                    "latest": "2026-12-14",
                    "granularity": "weekly",
                }
            },
        }
        got = fetch_data.build_ref_items(res, "全国参考")
        self.assertEqual(len(got), 1)
        it = got[0]
        self.assertEqual(it["currentPrice"], 9.0)
        self.assertEqual(it["updated"], "2026-12-07")
        self.assertEqual(it["prevObs"], 8.0)
        self.assertEqual(it["prevObsAge"], 1)

    def test_xinfadi_single_week_failure_does_not_abort_source(self):
        from unittest import mock

        def fake_fetch(start, end, limit=5000, max_pages=4):
            if end == "2026-12-17":
                return [{"prodCat": "水果", "prodName": "富士", "avgPrice": "4.0", "unitInfo": "斤", "pubDate": "2026-12-17"}]
            raise RuntimeError("timeout")

        with mock.patch.object(xinfadi, "fetch_range", side_effect=fake_fetch):
            # 固定 day_snapshot 让 collect 从 2026-12-17 启动
            with mock.patch.object(xinfadi, "day_snapshot", return_value=("2026-12-17", {"apple": 8.0})):
                res = xinfadi.collect(weeks=3, log=lambda *a, **k: None)
        self.assertEqual(res["latest"], "2026-12-17")
        self.assertEqual(res["series"]["苹果"]["values"][-1], 8.0)
        self.assertEqual(res["series"]["苹果"]["values"][0], None)
        self.assertEqual(res["stats"]["weeks_hit"], 1)

    def test_parse_price_table_ignores_footer_kg_word(self):
        from bs4 import BeautifulSoup
        from unittest import mock
        import fetch_data

        html = """
        <html><body>
          <div class="content">
            <p>白沙洲农副产品批发市场价格（单位：元/500g）</p>
            <table>
              <tr><th>品名</th><th>大宗价</th></tr>
              <tr><td>萝卜</td><td>1.20</td></tr>
            </table>
          </div>
          <footer>相关新闻：某省公斤价格指数发布</footer>
        </body></html>
        """
        with mock.patch.object(fetch_data, "get_soup", return_value=BeautifulSoup(html, "html.parser")):
            rows = fetch_data.parse_price_table("https://nyncj.wuhan.gov.cn/t20261218_1.shtml")
        self.assertEqual(rows, [{"name": "萝卜", "price": 1.2}])

    def test_daily_parse_fallback_leading_words(self):
        row = {
            "daylyDate": "2026-12-18 00:00:00",
            "animalConclusion": "今天重点监测猪肉价格为16.50元/公斤，鸡蛋10.20元/公斤。",
            "aquaticConclusion": "白鲢鱼10.10元/公斤。",
        }
        v = agri_national.parse_daily_row(row)
        self.assertEqual(v["animal"]["猪肉"], 16.5)
        self.assertEqual(v["animal"]["鸡蛋"], 10.2)
        self.assertEqual(v["aquatic"]["白鲢鱼"], 10.1)


class TestBatch3Hardening(unittest.TestCase):
    def test_chain_index_immune_to_composition_shift(self):
        import fetch_data
        dates = [f"2026-01-{i+1:02d}" for i in range(10)]
        # A 品种全程 10.0 元不变；B 品种（高价季节菜 40.0 元）仅在第 5~9 周出现。
        # 旧算术均值在第 5 周会从 10 突变到 25（+150%），链式指数必须保持恒为 1.0！
        daily_cache = {}
        for i, d in enumerate(dates):
            day = {"A": {"avg": 10.0}}
            if i >= 5:
                day["B"] = {"avg": 40.0}
            daily_cache[d] = day
        idx = fetch_data.build_cat_index(daily_cache, dates, {"A": "蔬菜", "B": "蔬菜"})
        self.assertEqual(idx["蔬菜"], [1.0] * 10)

    def test_append_price_same_week_does_not_shift_slots(self):
        import fetch_data
        start_dates = fetch_data.dates_ending(52, "2026-12-18")
        hist = [float(i + 1) for i in range(52)]
        item = {
            "name": "丝瓜",
            "source": fetch_data.LOCAL_SOURCE_NAME,
            "currentPrice": 52.0,
            "updated": "2026-12-18",
            "history": list(hist),
            "historyDates": list(start_dates),
            "historyReal": True,
            "obsWeeks": 52,
        }
        # 隔 1 天（12-19）仍在同一周槽位（距倒数第 2 格 12-11 仅 8 天 < 10）：应原地覆写末位，不淘汰最老一周（1.0）
        self.assertTrue(fetch_data.append_price(item, 53.0, "2026-12-19", gap_weeks=1))
        self.assertEqual(item["history"][0], 1.0)
        self.assertEqual(item["history"][-1], 53.0)
        self.assertEqual(item["updated"], "2026-12-19")
        # 隔 7 天（12-26，距倒数第 2 格 12-12 达 14 天 >= 10）：真正跨周右移，最老一周被淘汰
        self.assertTrue(fetch_data.append_price(item, 54.0, "2026-12-26", gap_weeks=1))
        self.assertEqual(item["history"][0], 2.0)
        self.assertEqual(item["history"][-1], 54.0)
        self.assertIsInstance(item["prevObsAge"], int)

    def test_daily_update_isolates_sources_by_source_key(self):
        import json
        import tempfile
        from unittest import mock
        import fetch_data

        dates = fetch_data.dates_ending(52, "2026-12-18")
        seed = [
            {
                "id": 1, "name": "苹果", "rawName": "苹果", "pinyin": "pg",
                "category": "水果", "unit": "kg", "unitLabel": "元/公斤",
                "currentPrice": 6.3, "supermarketPrice": None, "storeName": "",
                "yearPosition": 50, "history": [6.0] * 51 + [6.3],
                "historyDates": dates, "historyKind": "real", "historyReal": True,
                "obsWeeks": 52, "source": "新发地·批发", "updated": "2026-12-18",
            },
            {
                "id": 2, "name": "萝卜", "rawName": "萝卜", "pinyin": "lb",
                "category": "蔬菜", "unit": "500g",
                "currentPrice": 1.2, "supermarketPrice": None, "storeName": "",
                "yearPosition": 50, "history": [1.2] * 52,
                "historyDates": dates, "historyKind": "index", "historyReal": False,
                "obsWeeks": 52, "source": "农业农村局·批发", "updated": "2026-12-18",
            },
        ]
        with tempfile.TemporaryDirectory() as td:
            p = os.path.join(td, "data.json")
            with open(p, "w", encoding="utf-8") as f:
                json.dump(seed, f, ensure_ascii=False)
            today_str = fetch_data._now_cst().strftime("%Y-%m-%d")
            url = f"https://nyncj.wuhan.gov.cn/t{today_str.replace('-', '')}_1.shtml"

            # 模拟农业局原始表同时返回「苹果 3.0（元/500g）」与「萝卜 1.3」
            with mock.patch.object(fetch_data, "DATA_FILE", p), \
                 mock.patch.object(fetch_data, "fgj_reachable", return_value=False), \
                 mock.patch.object(fetch_data, "latest_article_urls", side_effect=lambda col, take, base=None: [url] if "scpfjg" in col else []), \
                 mock.patch.object(fetch_data, "parse_price_table", return_value=[{"name": "苹果", "price": 3.0}, {"name": "萝卜", "price": 1.3}]), \
                 mock.patch.object(fetch_data, "sw_fetch", return_value={"ok": False, "date": None, "rows": {}, "reason": "图", "url": "", "title": ""}), \
                 mock.patch.object(fetch_data, "refresh_reference", return_value=0):
                fetch_data.daily_update()

            with open(p, encoding="utf-8") as f:
                after = {x["name"]: x for x in json.load(f)}
            # 新发地苹果（元/公斤 6.3）绝不能被农业局苹果（3.0）覆盖
            self.assertEqual(after["苹果"]["currentPrice"], 6.3)
            self.assertEqual(after["苹果"]["source"], "新发地·批发")
            self.assertEqual(after["萝卜"]["currentPrice"], 1.3)

    def test_fetch_data_help_exits_zero_without_writing(self):
        import io
        from contextlib import redirect_stdout
        import fetch_data

        buf = io.StringIO()
        with self.assertRaises(SystemExit) as ctx, redirect_stdout(buf):
            fetch_data.main(["--help"])
        self.assertEqual(ctx.exception.code, 0)
        with self.assertRaises(SystemExit) as ctx2:
            fetch_data.main(["--unknown-flag"])
        self.assertNotEqual(ctx2.exception.code, 0)


class TestSaturdayGridFix(unittest.TestCase):
    def test_fgj_week_sample_saturday_falls_back_to_same_week_friday(self):
        from unittest import mock
        import fetch_data

        sample = {"丝瓜": {"avg": 5.0, "max": 5.5, "min": 4.5, "unit": "元/500g", "spec": ""}}
        calls = []

        def fake_daily(d):
            calls.append(d)
            if d in ("2026-12-11", "2026-10-10"):
                return sample
            if d == "2026-11-07":
                return None  # 网络故障必须立刻止损
            return {}

        with mock.patch.object(fetch_data, "fgj_daily", side_effect=fake_daily):
            # 1) 普通周六 2026-12-12 无数据 → 回退同周周五 2026-12-11
            calls.clear()
            ad, rows = fetch_data.fgj_week_sample("2026-12-12", ceiling_str="2026-12-19")
            self.assertEqual(ad, "2026-12-11")
            self.assertEqual(rows, sample)
            self.assertEqual(calls, ["2026-12-12", "2026-12-11"])

            # 2) 调休补班周六 2026-10-10 当天有数据 → 直接命中不回退
            calls.clear()
            ad2, rows2 = fetch_data.fgj_week_sample("2026-10-10", ceiling_str="2026-12-19")
            self.assertEqual(ad2, "2026-10-10")
            self.assertEqual(rows2, sample)
            self.assertEqual(calls, ["2026-10-10"])

            # 3) 整周长假无数据（如 2026-02-21）→ 返回空 {}（绝不跨周借数）
            calls.clear()
            ad3, rows3 = fetch_data.fgj_week_sample("2026-02-21", ceiling_str="2026-12-19")
            self.assertEqual(ad3, "2026-02-21")
            self.assertEqual(rows3, {})
            self.assertTrue(all("2026-02-16" <= c <= "2026-02-21" for c in calls))

            # 4) 网络失败返回 None → 仅请求 1 次立刻返回 None
            calls.clear()
            ad4, rows4 = fetch_data.fgj_week_sample("2026-11-07", ceiling_str="2026-12-19")
            self.assertEqual(ad4, "2026-11-07")
            self.assertIsNone(rows4)
            self.assertEqual(calls, ["2026-11-07"])

    def test_fgj_week_sample_holiday_monday_falls_forward_within_same_week(self):
        from unittest import mock
        import fetch_data

        sample = {"冬瓜": {"avg": 2.0, "max": 2.2, "min": 1.8, "unit": "元/500g", "spec": ""}}
        calls = []

        def fake_daily(d):
            calls.append(d)
            # 2026-12-07 周一休假无数据，同周周二 12-08 与上周五 12-04 都有数据
            if d in ("2026-12-04", "2026-12-08"):
                return sample
            return {}

        with mock.patch.object(fetch_data, "fgj_daily", side_effect=fake_daily):
            ad, rows = fetch_data.fgj_week_sample("2026-12-07", ceiling_str="2026-12-19")
        self.assertEqual(ad, "2026-12-08")
        self.assertEqual(rows, sample)
        self.assertNotIn("2026-12-04", calls)

    def test_full_fetch_on_saturday_recovers_full_52w_curves(self):
        import json
        import tempfile
        from datetime import datetime
        from unittest import mock
        import fetch_data

        probe_date = "2026-12-19"  # 周六
        probe_rows = {"丝瓜": {"avg": 7.17, "max": 7.5, "min": 6.8, "unit": "元/500g", "spec": ""}}

        def fake_daily(d):
            dt = datetime.strptime(d, "%Y-%m-%d").date()
            if d == probe_date:
                return probe_rows
            if dt.weekday() < 5:  # 仅普通工作日有数据
                return {"丝瓜": {"avg": 5.0, "max": 5.5, "min": 4.5, "unit": "元/500g", "spec": ""}}
            return {}

        def fake_latest():
            fetch_data._LAST_FGJ_PROBE = (probe_date, probe_rows)
            return probe_date

        with tempfile.TemporaryDirectory() as td:
            out_file = os.path.join(td, "data.json")
            with mock.patch.object(fetch_data, "DATA_FILE", out_file), \
                 mock.patch.object(fetch_data, "fgj_latest_date", side_effect=fake_latest), \
                 mock.patch.object(fetch_data, "fgj_daily", side_effect=fake_daily), \
                 mock.patch.object(fetch_data, "fgj_supermarkets", return_value=[]), \
                 mock.patch.object(fetch_data, "latest_article_urls", side_effect=lambda col, take, base=None: ["https://nyncj.wuhan.gov.cn/t20261219_1.shtml"] if "scpfjg" in col else []), \
                 mock.patch.object(fetch_data, "parse_price_table", return_value=[{"name": "小白菜", "price": 2.5}]), \
                 mock.patch.object(fetch_data, "sw_fetch", return_value={"ok": False, "date": None, "rows": {}, "reason": "图", "url": "", "title": ""}), \
                 mock.patch.object(fetch_data, "add_reference", side_effect=lambda items, idx, old_items=None: (items, idx)):
                fetch_data.full_fetch()
            with open(out_file, encoding="utf-8") as f:
                by_name = {x["name"]: x for x in json.load(f)}

        self.assertEqual(by_name["丝瓜"]["obsWeeks"], 52)
        self.assertEqual(by_name["丝瓜"]["prevObsAge"], 1)
        self.assertEqual(by_name["丝瓜"]["historyDates"][-2], "2026-12-11")
        self.assertEqual(by_name["丝瓜"]["historyDates"][-1], "2026-12-19")
        self.assertEqual(by_name["小白菜"]["obsWeeks"], 52)
        self.assertEqual(by_name["小白菜"]["historyKind"], "index")

    def test_index_verify_rejects_sparse_9week_history(self):
        import json
        import tempfile
        import index as scf_index

        dates = ["2026-12-19"] * 52
        sparse_h = [None] * 43 + [5.0] * 9

        def mk(src, n, h, real=False):
            return [{
                "name": f"{src}-{i}",
                "source": src,
                "currentPrice": 5.0,
                "history": list(h),
                "historyDates": dates,
                "historyReal": real,
                "updated": "2026-12-19",
            } for i in range(n)]

        with tempfile.TemporaryDirectory() as td:
            p = os.path.join(td, "sparse.json")
            data = (mk("武汉市发改委", 40, sparse_h, real=True)
                    + mk("农业农村局·批发", 112, sparse_h)
                    + mk("全国参考", 17, [5.0] * 52, real=True)
                    + mk("新发地·批发", 4, [5.0] * 52, real=True))
            with open(p, "w", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False)
            with self.assertRaises(RuntimeError):
                scf_index.verify(p)


if __name__ == "__main__":
    unittest.main(verbosity=2)
