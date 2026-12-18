#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
全天候年度追踪（2026）· 双锚版
================================
不是所有资产腿都按中国宏观定价。按各腿的真实定价锚分两条轴，各自用一套三因子状态机：

  【中国锚】→ 判 A股（中证1000）、长期国债（中债 10Y）
    增长  = 中国制造业 PMI 3 个月均值    vs 50       → 扩张 / 收缩
    通胀  = 中国 PPI 同比 3 个月均值 vs 前 3 个月     → 上行 / 下行（±0.1pp 走平）
    流动性 = SHIBOR 隔夜 20 日均值 vs 250 日均值      → 宽松 / 收紧

  【全球锚】→ 判 商品（南华综合剔贵金属·复刻）、黄金（沪金ETF）、美股（纳指）
    增长  = 美国 ISM 制造业 PMI 3 个月均值 vs 50     → 扩张 / 收缩
    通胀  = 5y5y 通胀预期 20 日均值 vs 250 日均值    → 上行 / 下行（无死区）
    流动性 = 10Y TIPS 实际利率 20 日均值 vs 250 日均值 → 宽松 / 收紧

每个锚各自切「状态阶段」，逐阶段：
  1) 按最初的宏观假设（增长 × 通胀 四象限）该锚下哪些资产应该受益 / 不受益
  2) 该阶段实际表现
  3) 符合 / 不符合 判定
  4) 不符合项给出经济逻辑解释（人工撰写、可复核，见 EXPLAIN）

数据源
  - 国家统计局 / 东方财富：PMI、CPI、PPI（月度），中债 10Y 到期收益率（日）
  - 中国货币网：SHIBOR 隔夜（日）
  - 新浪财经：中证1000、沪金ETF(518880) 日收盘；20 个南华 NHCI 成分主力连续（日）
  - 本地 raw_series.json（CI 每日刷新）：ISM 制造业 PMI（mfg_pmi）、5y5y 通胀预期（t5y5y）、
    10Y TIPS（tips10）、美元指数（dxy）、纳指（ndx_comp）
  - scripts/nanhua_nhci_2026.json：南华综合指数 2026 年官方权重（20 个成分）

输出
  scripts/allweather_annual.json   机器可读快照（含两份原始序列，抓取失败时可回退）
  allweather-annual.html           自包含页面（无 JS / 无外链）

口径说明
  - 公开数据与产品最初宏观假设的对照复盘，不是产品净值/持仓，不构成投资建议。
  - 商品腿 = 南华综合指数剔除贵金属（AU/AG）后的固定权重线性复刻（2026 官方权重），非官方指数点位。
  - 全球锚的「通胀」用市场定价的 5y5y 通胀预期，不用 CPI：CPI 同比滞后且 2026 年序列缺月，
    而资产定价的是预期；「流动性」用 10Y TIPS 作美元流动性的价格代理（实际利率）。
  - CTA 属策略层且无公开日序列，不纳入任何一条锚的判定。
  - 阶段收益 = 该阶段末收盘 / 上一阶段末收盘 − 1；首段起点为 2025 年最后一个交易日；两锚共用同一交易日历。
"""

import os
import json
import math
import time
import ssl
import bisect
import datetime as dt
import urllib.request
from concurrent.futures import ThreadPoolExecutor

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)

YEAR = 2026
BOND_DUR = 8.0          # 中债 10Y 久期假设（与 china_us_sync.py 一致）
TH_TREND = 0.1          # PPI 3M 均值差阈值（pp）
SHIBOR_SHORT = 20
SHIBOR_LONG = 250
GL_SHORT = 20           # 全球：t5y5y / TIPS 短均线
GL_LONG = 250           # 全球：t5y5y / TIPS 长均线

CTX = ssl.create_default_context()
CTX.check_hostname = False
CTX.verify_mode = ssl.CERT_NONE
UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)", "Referer": "https://data.eastmoney.com/"}

FUT_CODES = ["RB", "I", "CU", "AL", "NI", "SN", "LC", "AU", "AG", "SC",
             "TA", "RU", "SA", "FG", "V", "P", "M", "Y", "OI", "CF"]
FUT_NAME = {"RB": "螺纹钢", "I": "铁矿石", "CU": "铜", "AL": "铝", "NI": "镍", "SN": "锡",
            "LC": "碳酸锂", "AU": "黄金", "AG": "白银", "SC": "原油", "TA": "PTA", "RU": "天然橡胶",
            "SA": "纯碱", "FG": "玻璃", "V": "PVC", "P": "棕榈油", "M": "豆粕", "Y": "豆油",
            "OI": "菜籽油", "CF": "棉花"}


def num(x):
    try:
        v = float(x)
        return v if v == v and math.isfinite(v) else None
    except Exception:
        return None


def get(url, ref=None, tries=4, timeout=30):
    h = dict(UA)
    if ref:
        h["Referer"] = ref
    err = None
    for i in range(tries):
        try:
            r = urllib.request.Request(url, headers=h)
            return urllib.request.urlopen(r, timeout=timeout, context=CTX).read().decode("utf-8", "ignore")
        except Exception as e:
            err = e
            time.sleep(1.0 * (i + 1))
    raise err


def em(report, sort_col, page_size=500, page=1):
    u = ("https://datacenter-web.eastmoney.com/api/data/v1/get?"
         f"reportName={report}&columns=ALL&pageSize={page_size}&pageNumber={page}"
         f"&sortColumns={sort_col}&sortTypes=-1")
    j = json.loads(get(u))
    r = j.get("result") or {}
    return r.get("data") or [], int(r.get("pages") or 1)


# ---------------------------------------------------------------- 取数
def fetch_shibor(start="2024-06-01"):
    """SHIBOR 隔夜，接口单次范围超过约 1 年会静默返回空 → 120 天分段。"""
    sh, d, end = [], dt.date.fromisoformat(start), dt.date.today()
    while d < end:
        e2 = min(d + dt.timedelta(days=120), end)
        u = ("https://www.chinamoney.com.cn/ags/ms/cm-u-bk-shibor/ShiborHis"
             f"?lang=CN&startDate={d.isoformat()}&endDate={e2.isoformat()}")
        j = json.loads(get(u, ref="https://www.chinamoney.com.cn/"))
        for r in j.get("records") or []:
            v, dd = num(r.get("ON")), r.get("showDateCN")
            if v is not None and dd:
                sh.append([dd, v])
        d = e2
        time.sleep(0.2)
    out, seen = [], set()
    for d0, v in sorted(sh):
        if d0 not in seen:
            seen.add(d0)
            out.append([d0, v])
    return out


def fetch_sina_kline(sym, datalen=600):
    u = ("https://money.finance.sina.com.cn/quotes_service/api/json_v2.php/"
         f"CN_MarketData.getKLineData?symbol={sym}&scale=240&ma=no&datalen={datalen}")
    rows = json.loads(get(u, ref="https://finance.sina.com.cn/"))
    return [[r["day"], num(r["close"])] for r in rows if num(r.get("close")) is not None]


def fetch_futures(code):
    import re
    u = ("https://stock2.finance.sina.com.cn/futures/api/jsonp.php/var%20_"
         f"{code}0=/InnerFuturesNewService.getDailyKLine?symbol={code}0")
    raw = get(u, ref="https://finance.sina.com.cn/")
    m = re.search(r"=\((\[.*\])\)", raw, re.S)
    if not m:
        return code, []
    arr = json.loads(m.group(1))
    data = [[x["d"], num(x["c"])] for x in arr if num(x.get("c")) is not None]
    return code, data[-500:]


def fetch_all():
    raw = {"src": {}}
    for key, rep, field in (("pmi", "RPT_ECONOMY_PMI", "MAKE_INDEX"),
                            ("cpi", "RPT_ECONOMY_CPI", "NATIONAL_SAME"),
                            ("ppi", "RPT_ECONOMY_PPI", "BASE_SAME")):
        d, _ = em(rep, "REPORT_DATE", 120)
        raw[key] = sorted([[r["REPORT_DATE"][:7], num(r[field])] for r in d if num(r[field]) is not None])
    c10 = []
    for p in range(1, 4):
        d, pages = em("RPTA_WEB_TREASURYYIELD", "SOLAR_DATE", 500, p)
        if not d:
            break
        c10 += [[r["SOLAR_DATE"][:10], num(r["EMM00166466"])] for r in d]
        if p >= pages:
            break
    raw["cn10"] = sorted([x for x in c10 if x[1] is not None])
    raw["shibor"] = fetch_shibor("2024-06-01")
    raw["cn_eq1000"] = fetch_sina_kline("sh000852", 600)
    raw["cn_gold"] = fetch_sina_kline("sh518880", 600)

    futs = {}
    with ThreadPoolExecutor(8) as ex:
        for code, data in ex.map(fetch_futures, FUT_CODES):
            futs[code] = data
    raw["futs"] = futs

    rs = load_json(os.path.join(HERE, "raw_series.json"), {}) or {}
    cutoff = f"{YEAR - 2}-06-01"
    raw["ndx"] = [x for x in (rs.get("ndx_comp") or []) if str(x[0]) >= f"{YEAR - 1}-11-01"]
    raw["tips"] = [x for x in (rs.get("tips10") or []) if str(x[0]) >= cutoff]
    raw["dxy"] = [x for x in (rs.get("dxy") or []) if str(x[0]) >= cutoff]
    raw["t5y5y"] = [x for x in (rs.get("t5y5y") or []) if str(x[0]) >= cutoff]
    raw["ism"] = [[str(x[0])[:7] + "-01", num(x[1])] for x in (rs.get("mfg_pmi") or []) if num(x[1]) is not None]
    raw["src"] = {
        "pmi": "国家统计局 / 东方财富（中国制造业 PMI）",
        "ppi": "国家统计局 / 东方财富（中国 PPI 当月同比）",
        "cn10": "东方财富 · 中债国债到期收益率(10Y)",
        "shibor": "中国货币网 · SHIBOR 隔夜",
        "cn_eq1000": "新浪财经 · 中证1000 (sh000852) 日收盘",
        "cn_gold": "新浪财经 · 沪金ETF (sh518880) 日收盘",
        "futs": "新浪财经 · 20 个南华 NHCI 成分主力连续日收盘",
        "ism": "scripts/raw_series.json · 美国 ISM 制造业 PMI（mfg_pmi）",
        "t5y5y": "scripts/raw_series.json · 5y5y 通胀预期（t5y5y）",
        "tips": "scripts/raw_series.json · 10Y TIPS 实际利率（tips10）",
        "dxy": "scripts/raw_series.json · 美元指数（dxy）",
        "ndx": "scripts/raw_series.json · 纳指（ndx_comp）",
    }
    return raw


def load_json(p, default=None):
    try:
        with open(p, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return default


# ---------------------------------------------------------------- 状态规则
def month_end(m):
    y, mo = int(m[:4]), int(m[5:7])
    if mo == 12:
        return f"{y}-12-31"
    first_next = dt.date(y, mo + 1, 1)
    return (first_next - dt.timedelta(days=1)).isoformat()


def month_release(m, day):
    """月度数据次月 day 日发布（如 PPI 次月 9 日左右）。"""
    y, mo = int(m[:4]), int(m[5:7])
    y2, mo2 = (y + 1, 1) if mo == 12 else (y, mo + 1)
    return dt.date(y2, mo2, day).isoformat()


def build_state_funcs(raw):
    """中国锚三因子。"""
    pmi = {d: v for d, v in raw["pmi"] if v is not None}
    ppi = {d: v for d, v in raw["ppi"] if v is not None}
    sh = [(d, v) for d, v in raw["shibor"] if v is not None]
    sh_d = [d for d, _ in sh]
    months = sorted(pmi)

    def pmi3(d):
        av = [m for m in months if month_end(m) <= d]
        if len(av) < 3:
            return None, []
        m3 = av[-3:]
        return sum(pmi[m] for m in m3) / 3, m3

    def ppi_dir(d):
        av = [m for m in sorted(ppi) if month_release(m, 9) <= d]
        if len(av) < 7:
            return None, 0.0, []
        cur = sum(ppi[m] for m in av[-3:]) / 3
        prev = sum(ppi[m] for m in av[-6:-3]) / 3
        diff = cur - prev
        st = "上行" if diff > TH_TREND else ("下行" if diff < -TH_TREND else "走平")
        return st, diff, av[-3:]

    def liq(d):
        i = bisect.bisect_right(sh_d, d)
        if i < SHIBOR_LONG:
            return None, None, None
        vals = [v for _, v in sh[:i]]
        m20 = sum(vals[-SHIBOR_SHORT:]) / SHIBOR_SHORT
        m250 = sum(vals[-SHIBOR_LONG:]) / SHIBOR_LONG
        return ("宽松" if m20 < m250 else "收紧"), m20, m250

    return pmi3, ppi_dir, liq


def state_at(d, funcs):
    pmi3, ppi_dir, liq = funcs
    p, m3 = pmi3(d)
    g = "扩张" if (p is not None and p >= 50) else "收缩"
    ist, diff, im = ppi_dir(d)
    l, m20, m250 = liq(d)
    ist = ist or "数据不足"
    l = l or "数据不足"
    return {
        "date": d, "growth": g, "pmi3": round(p, 2) if p is not None else None, "pmi_months": m3,
        "infl": ist, "ppi_diff": round(diff, 2), "ppi_months": im,
        "liq": l, "sh20": round(m20, 3) if m20 is not None else None,
        "sh250": round(m250, 3) if m250 is not None else None,
        "code": f"{g}·通胀{ist}·流动{l}",
    }


def build_global_funcs(raw):
    """全球锚三因子：ISM 3M（增长）/ 5y5y 20D vs 250D（通胀预期）/ 10Y TIPS 20D vs 250D（实际利率=流动性）。"""
    ism = {str(d)[:7]: float(v) for d, v in (raw.get("ism") or []) if v is not None}
    t5 = [(str(d), float(v)) for d, v in (raw.get("t5y5y") or []) if v is not None]
    tp = [(str(d), float(v)) for d, v in (raw.get("tips") or []) if v is not None]
    t5d, t5v = [d for d, _ in t5], [v for _, v in t5]
    tpd, tpv = [d for d, _ in tp], [v for _, v in tp]

    def ism3(d):
        av = [m for m in sorted(ism) if month_release(m, 1) <= d]
        if len(av) < 3:
            return None, []
        m3 = av[-3:]
        return sum(ism[m] for m in m3) / 3, m3

    def infl_dir(d):
        i = bisect.bisect_right(t5d, d)
        if i < GL_LONG:
            return None, 0.0, None, None
        a = sum(t5v[i - GL_SHORT:i]) / GL_SHORT
        b = sum(t5v[i - GL_LONG:i]) / GL_LONG
        return ("上行" if a > b else "下行"), a - b, a, b

    def liq(d):
        i = bisect.bisect_right(tpd, d)
        if i < GL_LONG:
            return None, None, None
        a = sum(tpv[i - GL_SHORT:i]) / GL_SHORT
        b = sum(tpv[i - GL_LONG:i]) / GL_LONG
        return ("宽松" if a < b else "收紧"), a, b

    return ism3, infl_dir, liq


def gstate_at(d, funcs):
    ism3, infl_dir, liq = funcs
    p, m3 = ism3(d)
    g = "扩张" if (p is not None and p >= 50) else "收缩"
    ist, diff, a, b = infl_dir(d)
    l, t20, t250 = liq(d)
    ist = ist or "数据不足"
    l = l or "数据不足"
    return {
        "date": d, "growth": g, "ism3": round(p, 2) if p is not None else None, "ism_months": m3,
        "infl": ist, "t5diff": round(diff, 4), "t520": round(a, 3) if a is not None else None,
        "t5250": round(b, 3) if b is not None else None,
        "liq": l, "tips20": round(t20, 3) if t20 is not None else None,
        "tips250": round(t250, 3) if t250 is not None else None,
        "code": f"{g}·通胀{ist}·流动{l}",
    }


def compress_states(states):
    """把逐周状态压成连续阶段，并标注同状态第几次出现。"""
    stages = []
    for st in states:
        if not stages or stages[-1]["code"] != st["code"]:
            stages.append({"code": st["code"], "growth": st["growth"], "infl": st["infl"], "liq": st["liq"],
                           "weeks": [st["date"]], "start": st["date"], "end": st["date"], "state": st})
        else:
            stages[-1]["weeks"].append(st["date"])
            stages[-1]["end"] = st["date"]
            stages[-1]["state"] = st
    occ = {}
    for st in stages:
        occ[st["code"]] = occ.get(st["code"], 0) + 1
        st["occ"] = occ[st["code"]]
        st["weeks_n"] = len(st["weeks"])
    return stages


# ---------------------------------------------------------------- 宏观假设（最初的）
QUAD = {
    ("扩张", "上行"): {"name": "增长扩张 · 通胀上行（过热）", "good": ["商品", "黄金"], "bad": ["股票", "长期国债"]},
    ("扩张", "下行"): {"name": "增长扩张 · 通胀下行（金发姑娘）", "good": ["股票", "长期国债"], "bad": ["商品", "黄金"]},
    ("收缩", "上行"): {"name": "增长收缩 · 通胀上行（滞胀）", "good": ["黄金", "商品"], "bad": ["股票", "长期国债"]},
    ("收缩", "下行"): {"name": "增长收缩 · 通胀下行（衰退）", "good": ["长期国债", "现金"], "bad": ["股票", "商品"]},
}

# 资产腿 → 定价锚（cn = 中国三因子 / gl = 全球三因子 / None = 假设未覆盖策略层）
ASSETS = [
    {"key": "cn_equity", "name": "A股", "detail": "中证1000", "anchor": "cn"},
    {"key": "cn_rates", "name": "长期国债", "detail": "中债10Y × 久期8", "anchor": "cn"},
    {"key": "commodity", "name": "商品", "detail": "南华综合剔贵金属（复刻）", "anchor": "gl"},
    {"key": "gold", "name": "黄金", "detail": "沪金ETF 518880", "anchor": "gl"},
    {"key": "us_equity", "name": "美股", "detail": "纳斯达克综合指数", "anchor": "gl"},
    {"key": "cta", "name": "CTA", "detail": "无公开序列", "anchor": None},
]
ASSET_BY_KEY = {a["key"]: a for a in ASSETS}
EXPECT_CLASS = {"cn_equity": "股票", "cn_rates": "长期国债", "commodity": "商品", "gold": "黄金",
                "us_equity": "股票", "cta": None}
CN_KEYS = ("cn_equity", "cn_rates")
GL_KEYS = ("commodity", "gold", "us_equity")
ANCHOR_META = {
    "cn": {"name": "中国锚", "cls": "cn",
           "rule": "中国增长 × 中国通胀（中国三因子）",
           "why": {"cn_equity": "中证1000 由国内盈利、政策与资金面（SHIBOR）定价",
                   "cn_rates": "中债 10Y 由国内增长、通胀与银行间资金面定价"}},
    "gl": {"name": "全球锚", "cls": "gl",
           "rule": "全球增长 × 全球通胀（全球三因子）",
           "why": {"commodity": "美元计价，全球供需 + 美元实际利率",
                   "gold": "10Y 实际利率（TIPS）与美元是直接定价锚",
                   "us_equity": "美国盈利、美联储政策与美元流动性"}},
    None: {"name": "未覆盖", "cls": "no", "rule": "策略层，全象限", "why": {"cta": "无公开日序列，不作方向判定"}},
}


def expected(key, g, i):
    """返回 +1 受益 / -1 不受益 / 0 假设未覆盖。"""
    cls = EXPECT_CLASS.get(key)
    if not cls or (g, i) not in QUAD:
        return 0
    q = QUAD[(g, i)]
    if cls in q["good"]:
        return 1
    if cls in q["bad"]:
        return -1
    return 0


# ---------------------------------------------------------------- 收益计算工具
def to_map(pairs):
    return {str(d): float(v) for d, v in (pairs or []) if v is not None}


def at_or_before(mp, d):
    ds = sorted(mp)
    i = bisect.bisect_right(ds, d) - 1
    return (ds[i], mp[ds[i]]) if i >= 0 else (None, None)


def ret_simple(mp, d0, d1):
    _, p0 = at_or_before(mp, d0)
    _, p1 = at_or_before(mp, d1)
    if p0 and p1:
        return (p1 / p0 - 1) * 100
    return None


def bond_ret(cn10, d0, d1):
    _, y0 = at_or_before(cn10, d0)
    _, y1 = at_or_before(cn10, d1)
    if y0 is None or y1 is None:
        return None
    return -(y1 - y0) * BOND_DUR


def commodity_ret(futs_map, weights, d0, d1):
    """固定权重线性加总（剔 AU/AG）——与官方 NHCI 简单加总口径一致，阶段收益可加。"""
    tot, contrib = 0.0, {}
    for code, w in weights.items():
        mp = futs_map.get(code)
        if not mp:
            continue
        r = ret_simple(mp, d0, d1)
        if r is None:
            continue
        tot += w * r
        contrib[code] = round(w * r, 3)
    return tot, contrib


# ---------------------------------------------------------------- 人工解释（2026，双锚）
# key = (状态代码, 该状态在当年的第几次出现) -> {资产 key: 文本}
# 中国锚：只解释 cn_equity / cn_rates 的不符项
# 全球锚：解释 commodity / gold / us_equity 的不符项
EXPLAIN = {
    # ---------------- 中国锚 ----------------
    ("cn", "收缩·通胀上行·流动宽松", 1): {
        "cn_equity": "增长「收缩」是浅收缩——PMI 3 个月均值 49.4～49.9，贴着 50 下方运行，并非失速；"
                     "同时银行间流动性宽松（SHIBOR 隔夜 20 日均值 1.28% 对 250 日均值 1.34%），"
                     "叠加海外风险偏好回暖（标普 500 由 6846 升至 7580，+10.7%），A 股由流动性与估值修复驱动，"
                     "不是盈利驱动。四象限判的是水平，市场交易的是边际与流动性。",
        "cn_rates": "预期说「通胀上行→长期国债不利」，实际 10Y 收益率从 1.85% 降到 1.71%（约 −14bp）。"
                    "因为 PPI 上行是上游成本推动（CPI 全年 0.2～1.3，下游不跟），对长端利率的传导弱；"
                    "宽松资金面与配置盘把 10Y 压了下来——债券定价的是增长与资金面，不是 PPI 同比。",
    },
    ("cn", "扩张·通胀上行·流动收紧", 1): {
        "cn_rates": "名义上「扩张 + 通胀上行」该利空债，实际幅度≈0（10Y 1.74%→1.73%，+0.12%）。"
                    "紧货币先抬的是短端（SHIBOR 隔夜 20 日均值约 1.38%，高于 250 日均值约 4bp），"
                    "长端则被 7 月 PMI 回落到 49.2 的增长预期按住。",
    },
    ("cn", "收缩·通胀上行·流动收紧", 1): {
        "cn_rates": "增长已确认收缩（PMI 3 个月均值 49.8 以下），长端交易增长下行与避险；"
                    "PPI 上行来自供给端（能源化工）而非需求端，未传导到 CPI，长端通胀预期没有被撬动，"
                    "10Y 收益率 1.73%→1.65%，债券反而赚钱（+0.64%）。",
    },
    ("cn", "收缩·通胀上行·流动宽松", 2): {
        "cn_rates": "这一条其实符合「流动性宽松→债受益」：10 月 22 日 SHIBOR 隔夜 20 日均值下穿 250 均值转松，"
                    "叠加增长收缩，10Y 收益率 1.64%→1.49%。说明第三维（流动性）对债券的解释力强于「通胀上行→债不利」。",
    },
    # ---------------- 全球锚 ----------------
    ("gl", "扩张·通胀下行·流动宽松", 1): {
        "commodity": "上涨发生在供给端与实物端，不是通胀预期：WTI 从 57.3 涨到 101.3（+77%），"
                     "而 5y5y 通胀预期同期从 2.24% 降到 2.06%、10Y 盈亏平衡只升 6bp。"
                     "同期 ISM 3M 在 51.9 以上、全球制造业扩张给需求端托底。"
                     "四象限用「通胀预期下行→商品不受益」的标签，被供给冲击盖过。",
        "gold": "沪金ETF 在 1 月 29 日冲到 11.90（较年初 +28%）、1 月 30 日 −7.5%、2 月 2 日 −10.0%，"
                "到 3 月 27 日回到 9.49——阶段净 +2.1% 是 1 月余温 + 3 月避险（VIX 14.9→31.0、标普 −7.0%）的残值。"
                "实际利率同期 +20bp（1.93→2.13）本应压制黄金，但美元只升 1.9%、避险买盘把跌幅买回。",
        "us_equity": "「增长扩张·通胀预期下行」组合下美股不但没涨，还跌了约 9.9%（纳指 23242→20948）。"
                     "原因是估值锚抬升 + 风险溢价扩张：TIPS 1.93→2.13（+20bp）、VIX 14.9→31.0、标普 −7.0%。"
                     "扩张的 ISM 没能抵消贴现率上行。",
    },
    ("gl", "扩张·通胀下行·流动收紧", 1): {
        "gold": "TIPS 由 2.13 回落到 1.93（−20bp）、美元 100.2→97.8（−2.3%）、5y5y 通胀预期 2.06→2.28（+22bp）"
                "——实际利率与通胀预期同向利多黄金，金价 +4.1% 完全符合定价逻辑。"
                "判成「不符」只因标签看的是通胀预期的趋势方向（20D<250D），而金价看的是实际利率与美元的水平变化。",
    },
    ("gl", "扩张·通胀上行·流动收紧", 1): {
        "commodity": "此阶段「通胀上行」只是边缘信号：t5y5y 20D 均值仅比 250D 高 0.3～2.5bp"
                     "（且 5 月中 t5y5y 已从 2.28 回落到 2.23）。真正驱动是原油回落（WTI 98.9→80.4，−18.7%）"
                     "+ 美元 97.8→100.9（+3.1%）+ TIPS 1.93→2.21（+28bp）：成本端退潮 + 美元计价压制，商品 −7.2%。",
        "gold": "同一段：TIPS +28bp、美元 +3.1%，通胀预期反而走平（5y5y 2.28→2.23）。"
                "名义利率被美联储紧缩预期推升（9/17 加息已进入定价），黄金的实际利率锚全面转紧 → −9.8%。",
        "us_equity": "纳指 26247→26518 基本走平（+1.0%），AI 半导体链条延续盈利上修，"
                     "把「通胀上行→股票不受益」的压制抵消；幅度只有 1%，属方向上的小背离。",
    },
    ("gl", "扩张·通胀下行·流动收紧", 2): {
        "commodity": "WTI 80.4→91.7（+14.2%）反弹带动南华商品 +2.5%；美元只升 0.6%、TIPS +22bp 的压制被能源反弹抵消。"
                     "商品内部是原油/能化独立行情，不是通胀预期驱动（5y5y 2.23→2.28 仅 +5bp）。",
        "us_equity": "TIPS 2.21→2.43（+22bp）、5y5y 仅 +5bp——实际利率上行杀久期资产，纳指 26518→24976（−5.8%）。"
                     "美联储 9 月加息的预期在这段开始被定价，「增长扩张」没有阻止估值压缩。",
    },
    ("gl", "扩张·通胀上行·流动收紧", 2): {
        "commodity": "16 周里 TIPS 从 2.43 升到 2.91（+48bp）、美元 101.5→103.4，实际利率与美元双杀，"
                     "WTI 持平、铜 −3.8%，商品 −1.2%。t5y5y 同期反而从 2.28% 回落到 2.18%（−10bp）"
                     "——「通胀预期上行」的 20D vs 250D 只是相对均值的位置，水平在回落。",
        "gold": "9/17 美联储加息 25bp，10Y TIPS 2.43→2.91（+48bp）是全年最陡的一段，"
                "实际利率的机会成本直接压过避险需求；美元 +1.9%，沪金 −5.1%。",
        "us_equity": "纳指 24976→25136（+0.6%）几乎原地——加息 + 实际利率 +48bp 本应利空，"
                     "但 AI 资本开支周期撑住了盈利端；方向上只是持平级别的微背离。",
    },
    ("gl", "扩张·通胀下行·流动收紧", 3): {
        "us_equity": "12/10 美联储再加息 25bp（年内第二次），美元 103.4→106.1（约 +2.6%）、WTI 约 −15%、铜约 −11%"
                     "——通胀预期下行（5y5y 2.18→2.15）反映的是需求转弱（衰退定价），不是「通胀下行利多股票」的金发姑娘。"
                     "TIPS 虽回落约 10bp（2.91→2.81），美元走强与盈利预期下修更重：纳指 25136→24420（−2.9%）。",
    },
}


# ---------------------------------------------------------------- 计算
def analyze(raw, weights):
    cn_funcs = build_state_funcs(raw)
    gl_funcs = build_global_funcs(raw)
    eq = to_map(raw["cn_eq1000"])
    gold = to_map(raw["cn_gold"])
    cn10 = to_map(raw["cn10"])
    ndx = to_map(raw.get("ndx") or [])
    tips = to_map(raw.get("tips") or [])
    dxy = to_map(raw.get("dxy") or [])
    t5 = to_map(raw.get("t5y5y") or [])
    futs_map = {c: to_map(raw["futs"].get(c) or []) for c in FUT_CODES}
    # 商品腿权重：剔除贵金属后重新归一
    w_comm = {}
    w_all = weights if isinstance(weights, dict) else {m["code"]: m["weight"] / 100.0 for m in weights["members"]}
    base_sum = sum(w for c, w in w_all.items() if c not in ("AU", "AG"))
    for c, w in w_all.items():
        if c not in ("AU", "AG"):
            w_comm[c] = w / base_sum

    # 周度网格：以中证1000 交易日历为准，每周最后一个交易日（两条锚共用）
    days = sorted(d for d in eq if d[:4] == str(YEAR))
    weeks = {}
    for d in days:
        iso = dt.date.fromisoformat(d).isocalendar()
        weeks.setdefault((iso[0], iso[1]), []).append(d)
    wends = [max(v) for _, v in sorted(weeks.items())]

    # 起点：上一年最后一个交易日
    prev_days = sorted(d for d in eq if d[:4] == str(YEAR - 1))
    start0 = prev_days[-1] if prev_days else None

    cn_states = [state_at(d, cn_funcs) for d in wends]
    gl_states = [gstate_at(d, gl_funcs) for d in wends]
    cn_stages = compress_states(cn_states)
    gl_stages = compress_states(gl_states)

    def ret_cn(k, d0, d1):
        if k == "cn_equity":
            return ret_simple(eq, d0, d1)
        if k == "cn_rates":
            return bond_ret(cn10, d0, d1)
        return None

    def ret_gl(k, d0, d1):
        if k == "commodity":
            return commodity_ret(futs_map, w_comm, d0, d1)[0]
        if k == "gold":
            return ret_simple(gold, d0, d1)
        if k == "us_equity":
            return ret_simple(ndx, d0, d1)
        return None

    def fill(stages, keys, ret_fn, extra_fn):
        prev = start0
        for st in stages:
            d0, d1 = prev, st["end"]
            prev = d1
            st["d0"], st["d1"] = d0, d1
            rets = {k: ret_fn(k, d0, d1) for k in keys}
            st["rets"] = {k: (round(v, 2) if v is not None else None) for k, v in rets.items()}
            verdict = {}
            for k in keys:
                e = expected(k, st["growth"], st["infl"])
                r = rets[k]
                if e == 0:
                    verdict[k] = "未覆盖"
                elif r is None:
                    verdict[k] = "无数据"
                else:
                    ok = (r > 0) if e > 0 else (r < 0)
                    verdict[k] = "符合" if ok else "不符"
            st["verdict"] = verdict
            st.update(extra_fn(d0, d1))
        return stages

    fill(cn_stages, CN_KEYS, ret_cn,
         lambda d0, d1: {"yield": {"d0": at_or_before(cn10, d0)[1], "d1": at_or_before(cn10, d1)[1]}})
    fill(gl_stages, GL_KEYS, ret_gl,
         lambda d0, d1: {"eng": {"tips0": at_or_before(tips, d0)[1], "tips1": at_or_before(tips, d1)[1],
                                 "dxy0": at_or_before(dxy, d0)[1], "dxy1": at_or_before(dxy, d1)[1]}})

    # 全年收益
    last = wends[-1]
    ytd = {
        "cn_equity": ret_simple(eq, start0, last),
        "cn_rates": bond_ret(cn10, start0, last),
        "gold": ret_simple(gold, start0, last),
        "us_equity": ret_simple(ndx, start0, last),
    }
    yc, yc_contrib = commodity_ret(futs_map, w_comm, start0, last)
    ytd["commodity"] = yc
    ytd["cta"] = None
    ytd = {k: (round(v, 2) if v is not None else None) for k, v in ytd.items()}

    # 命中率
    hits = {a["key"]: {"n": 0, "hit": 0} for a in ASSETS}
    for st in cn_stages + gl_stages:
        for k, v in st["verdict"].items():
            if v in ("符合", "不符"):
                hits[k]["n"] += 1
                if v == "符合":
                    hits[k]["hit"] += 1
    axis = {}
    for name, keys in (("cn", CN_KEYS), ("gl", GL_KEYS)):
        axis[name] = {"hit": sum(hits[k]["hit"] for k in keys), "n": sum(hits[k]["n"] for k in keys)}
    n_total = sum(v["n"] for v in hits.values())
    n_hit = sum(v["hit"] for v in hits.values())

    # 估值锚（年内变化）
    _, y_0 = at_or_before(cn10, start0)
    _, y_1 = at_or_before(cn10, last)
    _, t_0 = at_or_before(tips, start0) if tips else (None, None)
    _, t_1 = at_or_before(tips, last) if tips else (None, None)
    _, x_0 = at_or_before(dxy, start0) if dxy else (None, None)
    _, x_1 = at_or_before(dxy, last) if dxy else (None, None)
    _, f_0 = at_or_before(t5, start0) if t5 else (None, None)
    _, f_1 = at_or_before(t5, last) if t5 else (None, None)
    ppi_m = {d: v for d, v in raw["ppi"] if v is not None}
    cpi_m = {d: v for d, v in raw["cpi"] if v is not None}
    ppi_year = [ppi_m[m] for m in sorted(ppi_m) if m[:4] == str(YEAR)]
    cpi_year = [cpi_m[m] for m in sorted(cpi_m) if m[:4] == str(YEAR)]
    ism_y = [s["ism3"] for s in gl_states if s["ism3"] is not None]
    aux = {
        "cn10_start": y_0, "cn10_end": y_1,
        "cn10_chg_bp": round((y_1 - y_0) * 100, 1) if (y_0 is not None and y_1 is not None) else None,
        "tips_start": t_0, "tips_end": t_1,
        "tips_chg_bp": round((t_1 - t_0) * 100, 1) if (t_0 is not None and t_1 is not None) else None,
        "dxy_start": x_0, "dxy_end": x_1,
        "dxy_chg_pct": round((x_1 / x_0 - 1) * 100, 1) if (x_0 and x_1) else None,
        "t5_start": f_0, "t5_end": f_1,
        "t5_chg_bp": round((f_1 - f_0) * 100, 1) if (f_0 is not None and f_1 is not None) else None,
        "ppi_min": min(ppi_year) if ppi_year else None, "ppi_max": max(ppi_year) if ppi_year else None,
        "cpi_min": min(cpi_year) if cpi_year else None, "cpi_max": max(cpi_year) if cpi_year else None,
        "pmi3_min": min(s["pmi3"] for s in cn_states if s["pmi3"] is not None) if cn_states else None,
        "pmi3_max": max(s["pmi3"] for s in cn_states if s["pmi3"] is not None) if cn_states else None,
        "ism3_min": min(ism_y) if ism_y else None, "ism3_max": max(ism_y) if ism_y else None,
    }

    return {
        "year": YEAR, "generatedAt": dt.datetime.now().strftime("%Y-%m-%d %H:%M"),
        "asof": last, "start": start0,
        "cn_stages": cn_stages, "gl_stages": gl_stages,
        "ytd": ytd, "ytdCommContrib": yc_contrib,
        "hits": {k: {"n": v["n"], "hit": v["hit"]} for k, v in hits.items()},
        "axis": axis, "n_total": n_total, "n_hit": n_hit, "aux": aux,
        "cn_now": cn_states[-1] if cn_states else None,
        "gl_now": gl_states[-1] if gl_states else None,
    }


# ---------------------------------------------------------------- HTML
CSS = """
*{box-sizing:border-box}
body{margin:0;background:#f0f2f5;color:#1a1d29;font-family:-apple-system,BlinkMacSystemFont,"Segoe UI","PingFang SC","Microsoft YaHei",sans-serif;line-height:1.6;font-size:14px}
.wrap{max-width:1120px;margin:0 auto;padding:26px 20px 60px}
.hd{display:flex;justify-content:space-between;align-items:flex-end;gap:16px;flex-wrap:wrap}
h1{font-size:21px;font-weight:600;letter-spacing:.2px}
.sub{color:#6b7280;font-size:13px}
.chips{display:flex;flex-wrap:wrap;gap:6px;margin:12px 0 16px}
.chip{background:#fff;border:1px solid #e5e7eb;border-radius:6px;padding:3px 8px;font-size:11px;color:#6b7280}
.chip b{color:#1a1d29;font-weight:500;margin-left:3px}
.card{background:#fff;border-radius:12px;padding:18px 20px;border:1px solid #f0f0f0;margin-bottom:14px}
h2{font-size:14px;font-weight:600;margin:0 0 10px;display:flex;align-items:center;gap:8px}
h2::before{content:"";width:3px;height:13px;background:#4361ee;border-radius:2px}
h3{font-size:13.5px;font-weight:600;margin:0}
.note{font-size:11.5px;color:#6b7280;line-height:1.75}
.note b{color:#1a1d29}
table{width:100%;border-collapse:collapse;font-size:12.5px}
th{text-align:left;color:#9ca3af;font-weight:500;font-size:11px;padding:6px 8px;border-bottom:1px solid #eef0f4}
td{padding:7px 8px;border-bottom:1px solid #f5f7fa;vertical-align:top}
tr:last-child td{border-bottom:none}
.up{color:#e63946;font-weight:600}
.down{color:#2a9d8f;font-weight:600}
.neu{color:#9ca3af}
.v{text-align:right;font-variant-numeric:tabular-nums;white-space:nowrap}
.pill{display:inline-block;font-size:10.5px;padding:1px 7px;border-radius:10px;background:#eef3ff;color:#4361ee;white-space:nowrap}
.pill.ok{background:#e8f7f1;color:#0f766e}
.pill.bad{background:#fdecec;color:#b91c1c}
.pill.gray{background:#f1f3f5;color:#6b7280}
.pill.warn{background:#fff4e5;color:#b45309}
.anch{display:inline-block;font-size:10.5px;padding:1px 7px;border-radius:10px;white-space:nowrap}
.anch.cn{background:#eef3ff;color:#4361ee}
.anch.gl{background:#e6f7f1;color:#0f766e}
.anch.no{background:#f1f3f5;color:#6b7280}
.subh{font-size:12px;color:#374151;font-weight:600;margin:14px 0 6px;display:flex;align-items:center;gap:6px}
.grid3{display:grid;grid-template-columns:repeat(3,1fr);gap:10px}
.grid2{display:grid;grid-template-columns:1fr 1fr;gap:14px}
@media(max-width:860px){.grid3,.grid2{grid-template-columns:1fr}}
.dim{color:#9ca3af}
.kv{display:flex;justify-content:space-between;gap:10px;font-size:12px;padding:4px 0;border-bottom:1px dashed #f0f0f0}
.kv:last-child{border-bottom:none}
.kv .k{color:#6b7280}
.kv .val{text-align:right;font-variant-numeric:tabular-nums}
.timeline{display:flex;gap:4px;margin:6px 0 4px;align-items:stretch}
.tl{border-radius:8px;padding:8px 8px;font-size:11px;color:#fff;min-width:0;overflow:hidden;line-height:1.35}
.tl b{display:block;font-size:11px;font-weight:600;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.tl .d{opacity:.85;font-size:10px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.tl.g1{background:#4361ee}
.tl.g2{background:#7c3aed}
.tl.g3{background:#0f766e}
.tl.g4{background:#b45309}
.tl.g5{background:#be123c}
.stage{border:1px solid #e5e7eb;border-radius:10px;padding:14px 16px;margin-bottom:12px;background:#fff}
.sh{display:flex;justify-content:space-between;gap:10px;flex-wrap:wrap;align-items:baseline;margin-bottom:6px}
.sh .t{font-size:14px;font-weight:600}
.sh .r{font-size:11.5px;color:#6b7280}
.read{font-size:11.5px;color:#6b7280;background:#fafbfc;border:1px solid #f0f0f0;border-radius:6px;padding:6px 10px;margin:6px 0 8px;line-height:1.7}
.read b{color:#1a1d29}
.explain{margin-top:8px;font-size:12px;line-height:1.75}
.explain .ex{background:#fff8e6;border:1px solid #fde68a;border-radius:6px;padding:8px 11px;margin-top:6px}
.explain .ex b{color:#92400e}
.explain .ex .a{font-weight:600;color:#1a1d29}
.q4{display:grid;grid-template-columns:1fr 1fr;gap:8px}
.q{border:1px solid #e5e7eb;border-radius:8px;padding:9px 11px;background:#fafbfc;font-size:12px}
.q.on{background:#eef3ff;border-color:#4361ee}
.q .qt{font-size:11px;color:#6b7280}
.q .qa{margin-top:3px}
.q .qa b{font-weight:600}
.foot{color:#9ca3af;font-size:11px;text-align:center;margin-top:22px;line-height:1.8}
.big{font-size:22px;font-weight:600;font-variant-numeric:tabular-nums}
"""

STATE_DOT = {"扩张": "#e63946", "收缩": "#0f766e", "上行": "#e63946", "下行": "#0f766e",
             "走平": "#9ca3af", "宽松": "#4361ee", "收紧": "#b45309", "数据不足": "#9ca3af"}
GCOL = ["g1", "g2", "g3", "g4", "g5"]


def esc(s):
    return str(s).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def signed(v, digits=2, suffix="%"):
    if v is None:
        return "—"
    return f'{"+" if v > 0 else ""}{v:.{digits}f}{suffix}'


def f2(v, d=2, suf=""):
    return "—" if v is None else f"{v:.{d}f}{suf}"


def cls_ret(v):
    if v is None:
        return "neu"
    return "up" if v > 0 else ("down" if v < 0 else "neu")


def verdict_pill(v):
    m = {"符合": "ok", "不符": "bad", "未覆盖": "gray", "无数据": "gray"}
    return f'<span class="pill {m.get(v, "gray")}">{v}</span>'


def exp_label(e):
    if e > 0:
        return '<span class="up">受益</span>'
    if e < 0:
        return '<span class="down">不受益</span>'
    return '<span class="dim">—</span>'


def anch_tag(anchor):
    m = ANCHOR_META.get(anchor) or ANCHOR_META[None]
    return f'<span class="anch {m["cls"]}">{m["name"]}</span>'


def timeline_html(stages):
    items = []
    for i, s in enumerate(stages):
        items.append(
            f'<div class="tl {GCOL[i % len(GCOL)]}" style="flex:{s["weeks_n"]} 1 0" title="{esc(s["code"])}">'
            f'<b>{s["growth"]}·{s["infl"]}·{s["liq"]}</b>'
            f'<div class="d">{s["start"][5:]} ~ {s["end"][5:]} · {s["weeks_n"]}周</div></div>')
    weeks_total = sum(s["weeks_n"] for s in stages)
    return (f'<div class="timeline">{"".join(items)}</div>'
            f'<div class="note">宽度 = 该状态持续的周数（每周取当周最后一个交易日的状态）。'
            f'年初 {stages[0]["start"] if stages else "—"} 至 {stages[-1]["end"] if stages else "—"} 共 {weeks_total} 周，'
            f'切换 {max(len(stages) - 1, 0)} 次。</div>')


def explain_block(s, keys, mode):
    ex = []
    for a in sorted([x for x in ASSETS if x["key"] in keys], key=lambda x: keys.index(x["key"])):
        k = a["key"]
        if s["verdict"].get(k) != "不符":
            continue
        txt = (EXPLAIN.get((mode, s["code"], s["occ"])) or {}).get(k)
        if not txt:
            txt = "该阶段的方向与假设相反，尚无人工复核过的解释，保留分歧待补充。"
        e = expected(k, s["growth"], s["infl"])
        ex.append(f'<div class="ex"><span class="a">{a["name"]}</span>'
                  f'（假设{"受益" if e > 0 else "不受益"}，实际 {signed(s["rets"].get(k))}）：{esc(txt)}</div>')
    if not ex:
        return '<div class="note" style="margin-top:8px">本阶段该锚下被覆盖的资产均符合假设，无需解释。</div>'
    return (f'<div class="explain"><div class="dim" style="font-size:11.5px;margin-bottom:2px">'
            f'不符合假设的资产 · 经济逻辑解释</div>{"".join(ex)}</div>')


def stage_block(s, idx, mode):
    st = s["state"]
    keys = CN_KEYS if mode == "cn" else GL_KEYS
    rows = ""
    for a in [x for x in ASSETS if x["key"] in keys]:
        k = a["key"]
        e = expected(k, s["growth"], s["infl"])
        r = s["rets"].get(k)
        v = s["verdict"].get(k, "未覆盖")
        rows += (f'<tr><td><b>{a["name"]}</b><span class="dim">（{a["detail"]}）</span></td>'
                 f'<td>{exp_label(e)}</td><td class="v {cls_ret(r)}">{signed(r)}</td>'
                 f'<td>{verdict_pill(v)}</td></tr>')
    ex = explain_block(s, keys, mode)
    if mode == "cn":
        y0, y1 = s["yield"]["d0"], s["yield"]["d1"]
        ys = (f'{y0:.2f}% → {y1:.2f}%（{(y1 - y0) * 100:+.0f}bp）') if (y0 is not None and y1 is not None) else "—"
        read = (f'阶段末读数：PMI 3M <b>{f2(st["pmi3"])}</b>　·　PPI 3M 均值差 <b>{st["ppi_diff"]:+.2f}pp</b>'
                f'　·　SHIBOR 隔夜 20D <b>{f2(st["sh20"], 3, "%")}</b> / 250D <b>{f2(st["sh250"], 3, "%")}</b>'
                f'　·　10Y 中债收益率 {ys}')
        tag = "中国锚"
        cc = "cn"
    else:
        e0 = s.get("eng") or {}
        d0x, d1x = e0.get("dxy0"), e0.get("dxy1")
        dxs = f'{d0x:.1f} → {d1x:.1f}（{(d1x / d0x - 1) * 100:+.1f}%）' if (d0x and d1x) else "—"
        read = (f'阶段末读数：ISM 3M <b>{f2(st["ism3"])}</b>　·　5y5y 通胀预期 20D <b>{f2(st["t520"])}%</b> / 250D '
                f'<b>{f2(st["t5250"])}%</b>（差 {f2(st["t5diff"], 2)}pp）　·　10Y TIPS 20D <b>{f2(st["tips20"])}%</b> / '
                f'250D <b>{f2(st["tips250"])}%</b>　·　美元指数 {dxs}')
        tag = "全球锚"
        cc = "gl"
    return (
        f'<div class="stage"><div class="sh">'
        f'<div><span class="pill">{("阶段 " + str(idx + 1))}</span> <span class="t">{s["start"]} ~ {s["end"]}</span>'
        f'<span class="r">（{s["weeks_n"]} 周）</span></div>'
        f'<div class="r"><span class="anch {cc}">{tag}</span> 增长 <b>{s["growth"]}</b> · 通胀 <b>{s["infl"]}</b> · 流动性 <b>{s["liq"]}</b></div></div>'
        f'<div class="read">{read}</div>'
        f'<table><tr><th>资产腿</th><th>最初的假设</th><th class="v">阶段实际</th><th>判定</th></tr>{rows}</table>'
        f'{ex}</div>')


def render(D):
    cn_now, gl_now = D["cn_now"], D["gl_now"]
    aux = D["aux"]
    n_hit, n_total = D["n_hit"], D["n_total"]
    hit_rate = (n_hit / n_total * 100) if n_total else 0
    ax_cn, ax_gl = D["axis"]["cn"], D["axis"]["gl"]

    # 当前状态卡：中国锚 / 全球锚各一组三张
    cn_cards = (
        f'<div class="card" style="margin:0"><div class="note">增长 · 中国 PMI 3 个月均值</div>'
        f'<div class="big" style="color:{STATE_DOT[cn_now["growth"]]}">{cn_now["growth"]}</div>'
        f'<div class="note">PMI 3M <b>{f2(cn_now["pmi3"])}</b> ·（{" ".join(cn_now["pmi_months"])}）· 阈值 50</div></div>'
        f'<div class="card" style="margin:0"><div class="note">通胀 · 中国 PPI 同比 3 个月均值（对前 3 个月）</div>'
        f'<div class="big" style="color:{STATE_DOT[cn_now["infl"]]}">{cn_now["infl"]}</div>'
        f'<div class="note">PPI 3M 均值差 <b>{cn_now["ppi_diff"]:+.2f}pp</b> ·（{" ".join(cn_now["ppi_months"])}）· 阈值 ±0.1pp</div></div>'
        f'<div class="card" style="margin:0"><div class="note">流动性 · SHIBOR 隔夜 20 日均值 vs 250 日均值</div>'
        f'<div class="big" style="color:{STATE_DOT[cn_now["liq"]]}">{cn_now["liq"]}</div>'
        f'<div class="note">20D <b>{f2(cn_now["sh20"], 3)}%</b> · 250D <b>{f2(cn_now["sh250"], 3)}%</b> · 20D&lt;250D 为宽松</div></div>'
    )
    gl_cards = (
        f'<div class="card" style="margin:0"><div class="note">增长 · 美国 ISM 制造业 PMI 3 个月均值</div>'
        f'<div class="big" style="color:{STATE_DOT[gl_now["growth"]]}">{gl_now["growth"]}</div>'
        f'<div class="note">ISM 3M <b>{f2(gl_now["ism3"])}</b> ·（{" ".join(gl_now["ism_months"])}）· 阈值 50</div></div>'
        f'<div class="card" style="margin:0"><div class="note">通胀 · 5y5y 通胀预期 20 日均值 vs 250 日均值</div>'
        f'<div class="big" style="color:{STATE_DOT[gl_now["infl"]]}">{gl_now["infl"]}</div>'
        f'<div class="note">20D <b>{f2(gl_now["t520"])}%</b> · 250D <b>{f2(gl_now["t5250"])}%</b> · 差 <b>{f2(gl_now["t5diff"], 2)}pp</b> · 20D&gt;250D 为上行</div></div>'
        f'<div class="card" style="margin:0"><div class="note">流动性 · 10Y TIPS 实际利率 20 日均值 vs 250 日均值</div>'
        f'<div class="big" style="color:{STATE_DOT[gl_now["liq"]]}">{gl_now["liq"]}</div>'
        f'<div class="note">20D <b>{f2(gl_now["tips20"])}%</b> · 250D <b>{f2(gl_now["tips250"])}%</b> · 20D&lt;250D 为宽松</div></div>'
    )

    # 锚归属表
    anchor_rows = ""
    for a in ASSETS:
        m = ANCHOR_META.get(a["anchor"]) or ANCHOR_META[None]
        why = (m.get("why") or {}).get(a["key"], "")
        anchor_rows += (f'<tr><td><b>{a["name"]}</b> <span class="dim">{a["detail"]}</span></td>'
                        f'<td>{anch_tag(a["anchor"])}</td><td>{m["rule"]}</td><td class="dim">{why}</td></tr>')

    # 四象限（两个锚共用一张表，分别高亮各自当前格）
    qcards = []
    kn = (cn_now["growth"], cn_now["infl"])
    kg = (gl_now["growth"], gl_now["infl"])
    for key in [("扩张", "上行"), ("扩张", "下行"), ("收缩", "下行"), ("收缩", "上行")]:
        q = QUAD[key]
        on = " on" if key in (kn, kg) else ""
        marks = []
        if key == kn:
            marks.append("◉ 中国锚当前")
        if key == kg:
            marks.append("◉ 全球锚当前")
        qcards.append(
            f'<div class="q{on}"><div class="qt">{q["name"]} {" / ".join(marks)}</div>'
            f'<div class="qa"><b>受益</b>：{"、".join(q["good"])}</div>'
            f'<div class="qa"><b>不受益</b>：{"、".join(q["bad"])}</div></div>')
    quad_html = f'<div class="q4">{"".join(qcards)}</div>'

    cn_blocks = "".join(stage_block(s, i, "cn") for i, s in enumerate(D["cn_stages"]))
    gl_blocks = "".join(stage_block(s, i, "gl") for i, s in enumerate(D["gl_stages"]))

    # 全年汇总
    sum_rows = ""
    for a in ASSETS:
        k = a["key"]
        h = D["hits"][k]
        y = D["ytd"].get(k)
        note = f'方向符合率 {h["hit"] / h["n"] * 100:.0f}%' if h["n"] else "未纳入判定"
        sum_rows += (
            f'<tr><td><b>{a["name"]}</b> <span class="dim">{a["detail"]}</span></td>'
            f'<td>{anch_tag(a["anchor"])}</td>'
            f'<td class="v">{h["hit"]} / {h["n"]}</td>'
            f'<td class="v {cls_ret(y)}">{signed(y)}</td>'
            f'<td class="dim">{note}</td></tr>')
    aux_rows = (
        f'<div class="kv"><span class="k">10Y 中债收益率</span><span class="val">{aux["cn10_start"]:.2f}% → {aux["cn10_end"]:.2f}%（{aux["cn10_chg_bp"]:+.0f}bp）</span></div>'
        f'<div class="kv"><span class="k">10Y TIPS 实际利率</span><span class="val">{aux["tips_start"]:.2f}% → {aux["tips_end"]:.2f}%（{aux["tips_chg_bp"]:+.0f}bp）</span></div>'
        f'<div class="kv"><span class="k">美元指数</span><span class="val">{aux["dxy_start"]:.1f} → {aux["dxy_end"]:.1f}（{aux["dxy_chg_pct"]:+.1f}%）</span></div>'
        f'<div class="kv"><span class="k">5y5y 通胀预期</span><span class="val">{aux["t5_start"]:.2f}% → {aux["t5_end"]:.2f}%（{aux["t5_chg_bp"]:+.0f}bp）</span></div>'
        f'<div class="kv"><span class="k">中国 PPI 同比（年内区间）</span><span class="val">{aux["ppi_min"]:.1f}% ～ {aux["ppi_max"]:.1f}%</span></div>'
        f'<div class="kv"><span class="k">中国 CPI 同比（年内区间）</span><span class="val">{aux["cpi_min"]:.1f}% ～ {aux["cpi_max"]:.1f}%</span></div>'
        f'<div class="kv"><span class="k">中国 PMI 3M（年内区间）</span><span class="val">{aux["pmi3_min"]:.2f} ～ {aux["pmi3_max"]:.2f}</span></div>'
        f'<div class="kv"><span class="k">美国 ISM 3M（年内区间）</span><span class="val">{f2(aux["ism3_min"])} ～ {f2(aux["ism3_max"])}</span></div>'
    )
    cc = sorted(D["ytdCommContrib"].items(), key=lambda x: x[1])
    cc_neg = "、".join(f"{FUT_NAME.get(c, c)}{v:+.1f}pp" for c, v in cc if v < 0)[:400]
    cc_pos = "、".join(f"{FUT_NAME.get(c, c)}{v:+.1f}pp" for c, v in reversed(cc) if v > 0)[:400]

    html = f"""<!DOCTYPE html>
<html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>全天候年度追踪 · {YEAR} · 双锚</title><style>{CSS}</style></head><body><div class="wrap">
<div class="hd"><div><h1>全天候年度追踪 · {YEAR}</h1>
<div class="sub">两条定价锚 → 各自的宏观假设 → 各资产腿实际表现 → 符合 / 不符合 → 经济逻辑解释</div></div>
<div class="sub">数据截至 {D["asof"]}　·　生成 {D["generatedAt"]}</div></div>
<div class="chips">
<span class="chip">中国锚 <b>{cn_now["growth"]} · 通胀{cn_now["infl"]} · 流动{cn_now["liq"]}</b></span>
<span class="chip">全球锚 <b>{gl_now["growth"]} · 通胀{gl_now["infl"]} · 流动{gl_now["liq"]}</b></span>
<span class="chip">锚归属 <b>中国 {len(CN_KEYS)} 腿 · 全球 {len(GL_KEYS)} 腿 · CTA 未覆盖</b></span>
<span class="chip">假设方向命中 <b>{n_hit} / {n_total}（{hit_rate:.0f}%）</b></span>
<span class="chip">阶段 <b>中国 {len(D["cn_stages"])} 段 / 全球 {len(D["gl_stages"])} 段</b></span>
</div>

<div class="card">
<div class="subh"><span class="anch cn">中国锚</span> 判 A股、长期国债 —— 增长 / 通胀 / 流动性</div>
<div class="grid3">{cn_cards}</div>
<div class="subh"><span class="anch gl">全球锚</span> 判 商品、黄金、美股 —— 增长 / 通胀 / 流动性</div>
<div class="grid3">{gl_cards}</div>
</div>

<div class="card"><h2>一、两条锚的三维状态定义（六条规则，全部可复算）</h2>
<div class="grid2">
<div><div class="subh"><span class="anch cn">中国锚</span> 判 A股 · 长期国债</div>
<div class="note">
<b>增长</b>　= 中国制造业 PMI 的 3 个月均值，对 50：≥50 扩张，&lt;50 收缩（当月最后一天起可得；年内区间 {aux["pmi3_min"]:.2f}～{aux["pmi3_max"]:.2f}）。<br>
<b>通胀</b>　= PPI 同比 3 个月均值 − 前 3 个月均值：&gt; +0.1pp 上行，&lt; −0.1pp 下行，其余走平（次月 9 日起可得）。用 PPI 不用 CPI：{YEAR} 年再通胀集中在上游（PPI {aux["ppi_min"]:.1f}% → {aux["ppi_max"]:.1f}%），CPI 只有 {aux["cpi_min"]:.1f}～{aux["cpi_max"]:.1f}%。<br>
<b>流动性</b>　= SHIBOR 隔夜 20 日均值 vs 250 日均值：20D &lt; 250D 宽松，反之收紧。
</div></div>
<div><div class="subh"><span class="anch gl">全球锚</span> 判 商品 · 黄金 · 美股</div>
<div class="note">
<b>增长</b>　= 美国 ISM 制造业 PMI 的 3 个月均值，对 50：≥50 扩张（次月 1 日起可得；年内区间 {f2(aux["ism3_min"])}～{f2(aux["ism3_max"])}，全年未跌破 50）。<br>
<b>通胀</b>　= 5y5y 通胀预期 20 日均值 vs 250 日均值：20D &gt; 250D 上行，反之下行（无死区）。用市场定价的 5y5y 而非 CPI 同比：CPI 同比滞后、且本地序列缺 1 个月，而资产定价的是预期。<br>
<b>流动性</b>　= 10Y TIPS 实际利率 20 日均值 vs 250 日均值：20D &lt; 250D 宽松，反之收紧。它同时是黄金、商品、美股的共同贴现率锚。
</div></div>
</div>
<div class="note" style="margin-top:10px">两条锚各自切阶段：每周取当周最后一个交易日的可得数据定状态，状态连续相同的周合并为一个「阶段」；阶段收益 = 阶段末收盘 ÷ 上一阶段末收盘 − 1（两锚共用同一交易日历、同一年初起点）。</div></div>

<div class="card"><h2>二、锚归属：哪条腿按哪个宏观定价</h2>
<table><tr><th>资产腿</th><th>定价锚</th><th>判定用的状态</th><th>为什么</th></tr>{anchor_rows}</table>
<div class="note" style="margin-top:8px">这张表是本次改版的核心：<b>不再用中国三因子去判商品、黄金、美股</b>。它们由美元计价、全球供需、美国实际利率与美元流动性定价，套中国 PPI/PMI 会把「全球流动性的锅」写成「中国通胀的错」。</div></div>

<div class="card"><h2>三、最初的宏观假设（增长 × 通胀四象限，两个锚各套一次）</h2>
{quad_html}
<div class="note" style="margin-top:8px">来自产品宣传材料 P5：增长高于/低于预期 × 通胀高于/低于预期。同一张表按锚各用一次：
<b>中国锚</b>下「股票」= A股、「长期国债」= 中债；<b>全球锚</b>下「股票」= 美股，而「长期国债 / 现金」类本产品不持有，不参与判定。
四象限只给方向（受益 / 不受益），不给幅度；「高于 / 低于预期」在页面上用各锚三因子代理：中国锚 = PMI 3M 对 50 × PPI 3M 动量，全球锚 = ISM 3M 对 50 × 5y5y 方向。
流动性是第三维：不改变四象限的基准方向，只在不符合项的解释里作为修正因子引用（宽松利好债与成长，收紧反之）。</div></div>

<div class="card"><h2>四、中国锚复盘 · 中国三因子判 A股 / 长期国债（按时间从年初到现在）</h2>
<div class="note" style="margin-bottom:8px">判定按<b>方向</b>：假设「受益」且实际 &gt; 0 → 符合；假设「不受益」且实际 &lt; 0 → 符合；符号相反 → 不符。命中 <b>{ax_cn["hit"]} / {ax_cn["n"]}</b>。</div>
{timeline_html(D["cn_stages"])}
<div style="margin-top:10px">{cn_blocks}</div></div>

<div class="card"><h2>五、全球锚复盘 · 全球三因子判 商品 / 黄金 / 美股（按时间从年初到现在）</h2>
<div class="note" style="margin-bottom:8px">判定按<b>方向</b>，同上。命中 <b>{ax_gl["hit"]} / {ax_gl["n"]}</b>。</div>
{timeline_html(D["gl_stages"])}
<div style="margin-top:10px">{gl_blocks}</div></div>

<div class="card"><h2>六、全年汇总 · 命中率与资产表现（按锚分列）</h2>
<div class="grid2">
<div><table><tr><th>资产腿</th><th>锚</th><th class="v">方向命中</th><th class="v">年初至今</th><th>说明</th></tr>{sum_rows}</table>
<div class="note" style="margin-top:8px">合计方向命中 <b>{n_hit} / {n_total}（{hit_rate:.0f}%）</b>：中国锚 {ax_cn["hit"]}/{ax_cn["n"]}、全球锚 {ax_gl["hit"]}/{ax_gl["n"]}。CTA 无可用公开日序列，不参与判定。</div></div>
<div><div class="note" style="margin-bottom:4px"><b>同期估值锚（年初 → 期末）</b></div>{aux_rows}</div>
</div>
<div class="note" style="margin-top:10px"><b>商品腿（南华综合剔贵金属·复刻）年内拆解：</b>
拖累 {cc_neg}；贡献 {cc_pos}。固定 2026 官方权重、按品种线性加总，不含展期收益。</div>
</div>

<div class="card"><h2>七、这一年的读数</h2><div class="note">
1. <b>先分锚，再谈象限</b>：中国锚（A股、国债）方向命中 <b>{ax_cn["hit"]}/{ax_cn["n"]}</b>，全球锚（商品、黄金、美股）<b>{ax_gl["hit"]}/{ax_gl["n"]}</b>。全球锚命中低不是模型坏了，而是说明：<b>四象限解释不了 2026 年的全球资产，真正的主因是第三维——美元实际利率与美元</b>。<br>
2. <b>中国锚：通胀维度全年只判出「上行」</b>（PPI {aux["ppi_min"]:.1f}% → {aux["ppi_max"]:.1f}%）。国债 5 段里 4 段背离「通胀上行→债不利」——债定价的是增长与资金面（10Y {aux["cn10_start"]:.2f}% → {aux["cn10_end"]:.2f}%，{aux["cn10_chg_bp"]:+.0f}bp），不是 PPI 同比。A股命中的 4 段都是「假设不受益 → 实际下跌」，唯一失手的是年初那段流动性宽松 + 估值修复（+10.7%）。<br>
3. <b>全球锚：增长全年扩张（ISM 3M {f2(aux["ism3_min"])}～{f2(aux["ism3_max"])}），但资产由实际利率与美元定价</b>：10Y TIPS {aux["tips_start"]:.2f}% → {aux["tips_end"]:.2f}%（{aux["tips_chg_bp"]:+.0f}bp，美联储 9/17、12/10 各加息 25bp）、美元指数 {aux["dxy_start"]:.1f} → {aux["dxy_end"]:.1f}（{aux["dxy_chg_pct"]:+.1f}%）。5y5y 通胀预期全年 {aux["t5_start"]:.2f}% → {aux["t5_end"]:.2f}%（{aux["t5_chg_bp"]:+.0f}bp）反而回落——所以「通胀预期上行→商品/黄金受益」被证伪：商品、黄金的每一段反弹都对应 TIPS 回落或美元走弱（4–5 月、7 月），而不是通胀预期抬头。<br>
4. <b>一句话</b>：四象限是坐标，不是收益解释。每条腿要先认自己的定价锚——中国腿看「增长 × 通胀」+ SHIBOR；全球腿看「TIPS × 美元」× 增长。下一步若要让全球锚的判定更有解释力，应把判定式从「增长×通胀」换成以实际利率与美元为主轴的二维象限。
</div></div>

<div class="card"><h2>口径与来源</h2><div class="note">
<b>数据源</b>：中国 PMI / PPI / CPI / 中债 10Y 来自东方财富（国家统计局、中债）；SHIBOR 隔夜来自中国货币网；中证1000、沪金ETF、20 个 NHCI 成分主力连续来自新浪财经；美国 ISM 制造业 PMI、5y5y 通胀预期、10Y TIPS、美元指数、纳指来自 scripts/raw_series.json（CI 每日刷新）。<br>
<b>资产腿口径</b>：A股 = 中证1000 指数（产品为指增，指数不含超额）；长期国债 = 中债 10Y 收益率变动 × 久期 {BOND_DUR:.0f} 折成价格收益（不含票息与基差）；商品 = 南华综合指数剔除贵金属（AU/AG）后按 2026 官方权重线性复刻，<b>非官方指数点位</b>，不含展期收益；黄金 = 沪金ETF 518880 收盘；美股 = 纳斯达克综合指数（raw_series 的 ndx_comp）。<br>
<b>时点</b>：周度取当周最后交易日；月度数据按发布时点滞后使用（中国 PMI 月末、PPI 次月 9 日；美国 ISM 次月 1 日）。<br>
<b>局限</b>：① 方向判定只看符号不看幅度；② 商品复刻为主力连续价格、未做移仓调整，个别品种存在跳空偏差，故黄金/白银不进商品腿；③ 全球通胀用 5y5y 20D vs 250D，<b>无死区</b>，5/15–6/18 等边缘阶段由 0.3～2.5bp 之差判为「上行」，这类阶段的方向判定要打折看；④ 人工解释按 2026-12-17 数据快照撰写，为复核后的归因、不是唯一因果；⑤ 本页是公开数据与产品最初宏观假设的对照复盘，<b>不是产品净值、不构成投资建议</b>。
</div></div>
<div class="foot">生成于 {D["generatedAt"]}　·　数据截至 {D["asof"]}　·　无方向 / 无仓位建议</div>
</div></body></html>
"""
    return html


def main():
    snap_path = os.path.join(HERE, "allweather_annual.json")
    old = load_json(snap_path, None)
    try:
        raw = fetch_all()
        if not raw.get("pmi") or not raw.get("cn10") or not raw.get("cn_eq1000"):
            raise RuntimeError("关键序列为空")
        if not raw.get("ism") or not raw.get("t5y5y") or not raw.get("tips"):
            raise RuntimeError("全球锚序列为空")
    except Exception as e:
        print("[annual] 取数失败，回退上一版快照:", str(e)[:120])
        if not old or not old.get("raw") or not old["raw"].get("ism"):
            raise SystemExit("[annual] 无可用快照")
        raw = old["raw"]

    wdoc = load_json(os.path.join(HERE, "nanhua_nhci_2026.json"), None)
    if not wdoc:
        raise SystemExit("missing nanhua_nhci_2026.json")
    weights = {m["code"]: m["weight"] / 100.0 for m in wdoc["members"]}

    D = analyze(raw, weights)

    snap = {"generatedAt": D["generatedAt"], "asof": D["asof"], "year": YEAR, "raw": raw,
            "result": {k: D[k] for k in ("cn_stages", "gl_stages", "ytd", "hits", "axis", "n_hit", "n_total",
                                        "aux", "cn_now", "gl_now", "start")}}
    with open(snap_path, "w", encoding="utf-8") as f:
        json.dump(snap, f, ensure_ascii=False, indent=1)
    with open(os.path.join(REPO, "allweather-annual.html"), "w", encoding="utf-8") as f:
        f.write(render(D))

    print(f"[annual] {YEAR} asof={D['asof']} cn_stages={len(D['cn_stages'])} gl_stages={len(D['gl_stages'])} "
          f"hit={D['n_hit']}/{D['n_total']} (cn {D['axis']['cn']['hit']}/{D['axis']['cn']['n']}, "
          f"gl {D['axis']['gl']['hit']}/{D['axis']['gl']['n']})")
    for tag, stages in (("CN", D["cn_stages"]), ("GL", D["gl_stages"])):
        for s in stages:
            rr = " ".join(f"{k}:{s['rets'][k]:+.2f}" if s["rets"][k] is not None else f"{k}:—" for k in s["rets"])
            vv = " ".join(f"{k}={v}" for k, v in s["verdict"].items())
            print(f"  [{tag}] {s['start']}~{s['end']} {s['weeks_n']}w {s['code']} | {rr} | {vv} | occ={s['occ']}")
    print("[annual] ytd:", D["ytd"])
    print("[annual] aux:", D["aux"])
    print("[annual] DONE — allweather-annual.html generated")


if __name__ == "__main__":
    main()
