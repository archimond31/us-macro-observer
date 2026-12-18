#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
全天候年度追踪（2026）
========================
以《前锋玉衡多资产量化中波1号》最初的宏观假设（增长 × 通胀四象限 → 受益/不受益资产）为标尺，
把 2026 年从年初到目前切成若干「三维状态阶段」：

  增长  = 中国制造业 PMI 3 个月均值   vs 50        → 扩张 / 收缩
  通胀  = PPI 同比 3 个月均值 vs 前 3 个月均值      → 上行 / 下行（±0.1pp 以内为走平）
  流动性 = SHIBOR 隔夜 20 日均值 vs 250 日均值      → 宽松 / 收紧

每个阶段：
  1) 按最初的宏观假设，哪些资产应该受益、哪些不受益
  2) 各资产在该阶段的实际表现
  3) 符合 / 不符合 判定（方向判定；幅度见数值）
  4) 对不符合的资产给出经济逻辑解释（人工撰写、可复核，见 EXPLAIN）

数据源
  - 国家统计局 / 东方财富：PMI、CPI、PPI（月度），中债 10Y 到期收益率（日）
  - 中国货币网：SHIBOR 隔夜（日）
  - 新浪财经：中证1000、沪金ETF(518880) 日收盘；20 个南华 NHCI 成分主力连续（日）
  - 本地 raw_series.json：纳指100、10Y TIPS、美元指数（CI 每日刷新）
  - scripts/nanhua_nhci_2026.json：南华综合指数 2026 年官方权重（20 个成分）

输出
  scripts/allweather_annual.json   机器可读快照（含原始序列，抓取失败时可回退重建）
  allweather-annual.html           自包含页面（无 JS / 无外链）

口径说明
  - 这是公开数据与产品最初宏观假设的对照复盘，不是产品净值/持仓，不构成投资建议。
  - 商品腿用「南华综合指数剔除贵金属（AU/AG）后的固定权重线性复刻」（权重取 2026 官方表）。
    南华指数不含展期收益的官方逐日点位无公开接口，故为复刻口径，非官方指数本身。
  - 美股（纳指）与 CTA 不在「中国三因子→资产」的原始假设覆盖范围内，只列实际表现、不做判定。
  - 阶段收益 = 该阶段末收盘 / 上一阶段末收盘 − 1；首阶段起点为 2025 年最后一个交易日。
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
    raw["ndx"] = [x for x in (rs.get("ndx_comp") or []) if str(x[0]) >= f"{YEAR - 1}-11-01"]
    raw["tips"] = [x for x in (rs.get("tips10") or []) if str(x[0]) >= f"{YEAR - 1}-11-01"]
    raw["dxy"] = [x for x in (rs.get("dxy") or []) if str(x[0]) >= f"{YEAR - 1}-11-01"]
    raw["src"] = {
        "pmi": "国家统计局 / 东方财富（制造业 PMI）",
        "cpi": "国家统计局 / 东方财富（CPI 当月同比）",
        "ppi": "国家统计局 / 东方财富（PPI 当月同比）",
        "cn10": "东方财富 · 中债国债到期收益率(10Y)",
        "shibor": "中国货币网 · SHIBOR 隔夜",
        "cn_eq1000": "新浪财经 · 中证1000 (sh000852) 日收盘",
        "cn_gold": "新浪财经 · 沪金ETF (sh518880) 日收盘",
        "futs": "新浪财经 · 20 个南华 NHCI 成分主力连续日收盘",
        "ndx": "scripts/raw_series.json · 纳指100（CI 每日刷新）",
        "tips": "scripts/raw_series.json · 10Y TIPS",
        "dxy": "scripts/raw_series.json · 美元指数",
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
    return {
        "date": d, "growth": g, "pmi3": round(p, 2) if p is not None else None, "pmi_months": m3,
        "infl": ist or "数据不足", "ppi_diff": round(diff, 2), "ppi_months": im,
        "liq": l or "数据不足", "sh20": round(m20, 3) if m20 is not None else None,
        "sh250": round(m250, 3) if m250 is not None else None,
        "code": f"{g}·通胀{ist}·流动{l}",
    }


# ---------------------------------------------------------------- 宏观假设（最初的）
QUAD = {
    ("扩张", "上行"): {"name": "增长扩张 · 通胀上行（过热）", "good": ["商品", "黄金"], "bad": ["股票", "长期国债"]},
    ("扩张", "下行"): {"name": "增长扩张 · 通胀下行（金发姑娘）", "good": ["股票", "长期国债"], "bad": ["商品", "黄金"]},
    ("收缩", "上行"): {"name": "增长收缩 · 通胀上行（滞胀）", "good": ["黄金", "商品"], "bad": ["股票", "长期国债"]},
    ("收缩", "下行"): {"name": "增长收缩 · 通胀下行（衰退）", "good": ["长期国债", "现金"], "bad": ["股票", "商品"]},
}

# 资产键 → 在四象限假设里的类别（None = 假设未覆盖）
ASSETS = [
    {"key": "cn_equity", "name": "A股", "detail": "中证1000"},
    {"key": "cn_rates", "name": "长期国债", "detail": "中债10Y × 久期8"},
    {"key": "commodity", "name": "商品", "detail": "南华综合剔贵金属（复刻）"},
    {"key": "gold", "name": "黄金", "detail": "沪金ETF 518880"},
    {"key": "us_equity", "name": "美股", "detail": "纳指100（未覆盖）"},
    {"key": "cta", "name": "CTA", "detail": "无公开序列（未覆盖）"},
]
EXPECT_CLASS = {"cn_equity": "股票", "cn_rates": "长期国债", "commodity": "商品", "gold": "黄金",
                "us_equity": None, "cta": None}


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


# ---------------------------------------------------------------- 人工解释（2026）
# key = (状态代码, 该状态在当年的第几次出现) -> {资产 key: 文本}
EXPLAIN = {
    ("收缩·通胀上行·流动宽松", 1): {
        "cn_equity": "增长「收缩」是浅收缩——PMI 3 个月均值 49.4～49.9，贴着 50 下方运行，并非失速；"
                     "同时银行间流动性宽松（SHIBOR 隔夜 20 日均值 1.27% 对 250 日均值 1.49%），"
                     "叠加海外风险偏好回暖（标普 500 由 6846 升至 7580，+10.7%），A 股由流动性与估值修复驱动，"
                     "不是盈利驱动。四象限判的是水平，市场交易的是边际与流动性。",
        "cn_rates": "预期说「通胀上行→长期国债不利」，实际 10Y 收益率从 1.85% 降到 1.71%（约 −14bp）。"
                    "因为 PPI 上行是上游成本推动（CPI 全年 0.2～1.3，下游不跟），对长端利率的传导弱；"
                    "宽松资金面与配置盘把 10Y 压了下来——债券定价的是增长与资金面，不是 PPI 同比。",
    },
    ("扩张·通胀上行·流动宽松", 1): {
        "commodity": "PPI 同比转正、通胀上行在 5 月底「确认」时，南华商品指数在 3 月 16 日就已见顶。"
                     "市场 2～3 月交易完再通胀预期，数据确认是滞后信号，确认之后反而是兑现回落。",
        "gold": "沪金 1 月 29 日见顶后、2 月 2 日单日约 −13%，自高点最大回撤约 39.4%（第三方复盘口径），"
                "6 月仍在去杠杆阶段；同期 10Y TIPS 实际利率由 2.07% 升到 2.17%、美元 98.9→99.8 走强。"
                "实际利率与美元是黄金的直接定价锚，压过了「通胀上行」的标签。",
    },
    ("扩张·通胀上行·流动收紧", 1): {
        "commodity": "6 月中旬 SHIBOR 隔夜 20 日均值上穿 250 日均值，银行间流动性转紧；"
                     "增长「扩张」只是 PMI 3 个月均值 50.2 的薄扩张，7 月单月 PMI 已回落到 49.2。"
                     "上游涨价而下游 CPI（1.0%）不跟 → 成本推不动需求，涨价的持续性被否。",
        "gold": "10Y TIPS 实际利率由 2.17% 升到 2.43%（+26bp），持有无息资产的机会成本快速上升；"
                "美元同期由 99.8 升到 101.5，同向压制黄金——两者叠加，金价两月不到再跌约 3%。",
        "cn_rates": "名义上「扩张 + 通胀上行」该利空债，实际幅度≈0（10Y 1.74%→1.73%，+0.12%）。"
                    "紧货币先抬的是短端（SHIBOR 隔夜 20 日均值约 1.38%，高于 250 日均值约 4bp），长端则被 7 月 PMI 回落到 49.2 的增长预期按住。",
    },
    ("收缩·通胀上行·流动收紧", 1): {
        "cn_rates": "增长已确认收缩（PMI 3 个月均值 49.8 以下），长端交易增长下行与避险；"
                    "PPI 上行来自供给端（能源化工）而非需求端，未传导到 CPI，长端通胀预期没有被撬动，"
                    "10Y 收益率 1.73%→1.65%，债券反而赚钱（+0.64%）。",
    },
    ("收缩·通胀上行·流动宽松", 2): {
        "gold": "10Y TIPS 实际利率 2.74%→2.77%，处于近 756 个观测的 99 分位高位；美元指数 101.8→106.5（+4.6%）走强，"
                "双杀。同时通胀上行已被充分定价——PPI 同比 10 月 5.7% 见顶、11 月回落到 5.3%，"
                "避险买盘被强美元吸收。",
        "commodity": "上游再通胀交易退潮：PPI 同比仍在高位但边际转弱（5.7%→5.3%），CPI 0.6% 不跟，"
                     "涨价无法向下游传导；美元走强与实际利率高企共同压制以美元计价的大宗商品。",
        "cn_rates": "这一条其实符合「流动性宽松→债受益」：10 月 22 日 SHIBOR 隔夜 20 日均值下穿 250 日均值转松，"
                    "叠加增长收缩，10Y 收益率 1.64%→1.49%。说明第三维（流动性）对债券的解释力强于「通胀上行→债不利」。",
    },
}


# ---------------------------------------------------------------- 计算
def analyze(raw, weights):
    pmi3, ppi_dir, liq = funcs = build_state_funcs(raw)
    eq = to_map(raw["cn_eq1000"])
    gold = to_map(raw["cn_gold"])
    cn10 = to_map(raw["cn10"])
    ndx = to_map(raw.get("ndx") or [])
    futs_map = {c: to_map(raw["futs"].get(c) or []) for c in FUT_CODES}
    # 商品腿权重：剔除贵金属后重新归一
    w_comm = {}
    w_all = weights if isinstance(weights, dict) else {m["code"]: m["weight"] / 100.0 for m in weights["members"]}
    base_sum = sum(w for c, w in w_all.items() if c not in ("AU", "AG"))
    for c, w in w_all.items():
        if c not in ("AU", "AG"):
            w_comm[c] = w / base_sum

    # 周度网格：以中证1000 交易日历为准，每周最后一个交易日
    days = sorted(d for d in eq if d[:4] == str(YEAR))
    weeks = {}
    for d in days:
        iso = dt.date.fromisoformat(d).isocalendar()
        weeks.setdefault((iso[0], iso[1]), []).append(d)
    wends = [max(v) for _, v in sorted(weeks.items())]

    # 起点：上一年最后一个交易日
    prev_days = sorted(d for d in eq if d[:4] == str(YEAR - 1))
    start0 = prev_days[-1] if prev_days else None

    states = [state_at(d, funcs) for d in wends]

    stages = []
    for st in states:
        if not stages or stages[-1]["code"] != st["code"]:
            stages.append({"code": st["code"], "growth": st["growth"], "infl": st["infl"], "liq": st["liq"],
                           "weeks": [st["date"]], "start": st["date"], "end": st["date"], "state": st})
        else:
            stages[-1]["weeks"].append(st["date"])
            stages[-1]["end"] = st["date"]
            stages[-1]["state"] = st

    # 同状态第几次出现
    occ = {}
    for st in stages:
        occ[st["code"]] = occ.get(st["code"], 0) + 1
        st["occ"] = occ[st["code"]]

    prev_end = start0
    for st in stages:
        d0, d1 = prev_end, st["end"]
        st["d0"], st["d1"] = d0, d1
        st["weeks_n"] = len(st["weeks"])
        rets = {
            "cn_equity": ret_simple(eq, d0, d1),
            "cn_rates": bond_ret(cn10, d0, d1),
            "gold": ret_simple(gold, d0, d1),
            "us_equity": ret_simple(ndx, d0, d1),
        }
        comm, comm_contrib = commodity_ret(futs_map, w_comm, d0, d1)
        rets["commodity"] = comm
        rets["cta"] = None
        st["rets"] = {k: (round(v, 2) if v is not None else None) for k, v in rets.items()}
        st["commContrib"] = comm_contrib
        st["yield"] = {"d0": at_or_before(cn10, d0)[1], "d1": at_or_before(cn10, d1)[1]}
        # apex 判定
        verdict = {}
        for a in ASSETS:
            k = a["key"]
            e = expected(k, st["growth"], st["infl"])
            r = rets.get(k)
            if e == 0:
                verdict[k] = "未覆盖"
            elif r is None:
                verdict[k] = "无数据"
            else:
                ok = (r > 0) if e > 0 else (r < 0)
                verdict[k] = "符合" if ok else "不符"
        st["verdict"] = verdict
        # 合规统计
        prev_end = d1

    # 全年汇总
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
    ytd_comm_contrib = yc_contrib

    hits = {a["key"]: {"n": 0, "hit": 0} for a in ASSETS}
    for st in stages:
        for a in ASSETS:
            v = st["verdict"][a["key"]]
            if v in ("符合", "不符"):
                hits[a["key"]]["n"] += 1
                if v == "符合":
                    hits[a["key"]]["hit"] += 1
    n_total = sum(1 for st in stages for a in ASSETS if st["verdict"][a["key"]] in ("符合", "不符"))
    n_hit = sum(1 for st in stages for a in ASSETS if st["verdict"][a["key"]] == "符合")

    # 佐证指标（年内变化）
    tips = to_map(raw.get("tips") or [])
    dxy = to_map(raw.get("dxy") or [])
    _, y_0 = at_or_before(cn10, start0)
    _, y_1 = at_or_before(cn10, last)
    _, t_0 = at_or_before(tips, start0) if tips else (None, None)
    _, t_1 = at_or_before(tips, last) if tips else (None, None)
    _, x_0 = at_or_before(dxy, start0) if dxy else (None, None)
    _, x_1 = at_or_before(dxy, last) if dxy else (None, None)
    ppi_m = {d: v for d, v in raw["ppi"] if v is not None}
    cpi_m = {d: v for d, v in raw["cpi"] if v is not None}
    ppi_year = [ppi_m[m] for m in sorted(ppi_m) if m[:4] == str(YEAR)]
    cpi_year = [cpi_m[m] for m in sorted(cpi_m) if m[:4] == str(YEAR)]
    aux = {
        "cn10_start": y_0, "cn10_end": y_1, "cn10_chg_bp": round((y_1 - y_0) * 100, 1) if (y_0 is not None and y_1 is not None) else None,
        "tips_start": t_0, "tips_end": t_1,
        "tips_chg_bp": round((t_1 - t_0) * 100, 1) if (t_0 is not None and t_1 is not None) else None,
        "dxy_start": x_0, "dxy_end": x_1,
        "dxy_chg_pct": round((x_1 / x_0 - 1) * 100, 1) if (x_0 and x_1) else None,
        "ppi_min": min(ppi_year) if ppi_year else None, "ppi_max": max(ppi_year) if ppi_year else None,
        "cpi_min": min(cpi_year) if cpi_year else None, "cpi_max": max(cpi_year) if cpi_year else None,
        "pmi3_min": min(s["pmi3"] for s in states if s["pmi3"] is not None) if states else None,
        "pmi3_max": max(s["pmi3"] for s in states if s["pmi3"] is not None) if states else None,
    }

    return {
        "year": YEAR, "generatedAt": dt.datetime.now().strftime("%Y-%m-%d %H:%M"),
        "asof": last, "start": start0, "stages": stages, "ytd": ytd, "ytdCommContrib": ytd_comm_contrib,
        "hits": {k: {"n": v["n"], "hit": v["hit"]} for k, v in hits.items()},
        "n_total": n_total, "n_hit": n_hit, "aux": aux,
        "now": states[-1] if states else None,
        "state_now": state_at(last, funcs),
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
.tl b{display:block;font-size:11.5px;font-weight:600;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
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


def esc(s):
    return str(s).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def signed(v, digits=2, suffix="%"):
    if v is None:
        return "—"
    return f'{"+" if v > 0 else ""}{v:.{digits}f}{suffix}'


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


def render(D):
    st_now = D["state_now"]
    aux = D["aux"]
    n_hit, n_total = D["n_hit"], D["n_total"]
    hit_rate = (n_hit / n_total * 100) if n_total else 0
    gcolors = ["g1", "g2", "g3", "g4", "g5", "g1", "g2", "g3", "g4", "g5"]

    # 当前状态卡
    cur = (f'<div class="grid3">'
           f'<div class="card" style="margin:0"><div class="note">增长 · PMI 3个月均值</div>'
           f'<div class="big" style="color:{STATE_DOT[st_now["growth"]]}">{st_now["growth"]}</div>'
           f'<div class="note">PMI 3M <b>{st_now["pmi3"]:.2f}</b> ·（{" ".join(st_now["pmi_months"])}）· 阈值 50</div></div>'
           f'<div class="card" style="margin:0"><div class="note">通胀 · PPI 同比 3个月均值（对前3个月）</div>'
           f'<div class="big" style="color:{STATE_DOT[st_now["infl"]]}">{st_now["infl"]}</div>'
           f'<div class="note">PPI 3M 均值差 <b>{st_now["ppi_diff"]:+.2f}pp</b> ·（{" ".join(st_now["ppi_months"])}）· 阈值 ±0.1pp</div></div>'
           f'<div class="card" style="margin:0"><div class="note">流动性 · SHIBOR 隔夜 20 日均值 vs 250 日均值</div>'
           f'<div class="big" style="color:{STATE_DOT[st_now["liq"]]}">{st_now["liq"]}</div>'
           f'<div class="note">20D <b>{st_now["sh20"]:.3f}%</b> · 250D <b>{st_now["sh250"]:.3f}%</b> · 20D&lt;250D 为宽松</div></div>'
           f'</div>')

    # 时间轴
    tl_items = []
    for i, s in enumerate(D["stages"]):
        wks = s["weeks_n"]
        tl_items.append(
            f'<div class="tl {gcolors[i % len(gcolors)]}" style="flex:{wks} 1 0" '
            f'title="{esc(s["code"])}">'
            f'<b>{s["growth"]}·{s["infl"]}·{s["liq"]}</b>'
            f'<div class="d">{s["start"][5:]} ~ {s["end"][5:]} · {wks}周</div></div>')
    timeline = (
        f'<div class="timeline">{"".join(tl_items)}</div>'
        f'<div class="note">宽度 = 该状态持续的周数（每周取当周最后一个交易日的状态）。'
        f'年初 {D["start"]} 至 {D["asof"]} 共 {sum(s["weeks_n"] for s in D["stages"])} 周，切换 {len(D["stages"]) - 1} 次。</div>'
    )

    # 原始假设矩阵
    qcards = []
    now_key = (st_now["growth"], st_now["infl"])
    for key in [("扩张", "上行"), ("扩张", "下行"), ("收缩", "下行"), ("收缩", "上行")]:
        q = QUAD[key]
        on = " on" if key == now_key else ""
        qcards.append(
            f'<div class="q{on}"><div class="qt">{q["name"]} {"◉ 当前" if key == now_key else ""}</div>'
            f'<div class="qa"><b>受益</b>：{"、".join(q["good"])}</div>'
            f'<div class="qa"><b>不受益</b>：{"、".join(q["bad"])}</div></div>')
    quad_html = f'<div class="q4">{"".join(qcards)}</div>'

    # 阶段卡
    stage_blocks = []
    for i, s in enumerate(D["stages"]):
        st = s["state"]
        rows = ""
        for a in ASSETS:
            k = a["key"]
            e = expected(k, s["growth"], s["infl"])
            r = s["rets"].get(k)
            v = s["verdict"][k]
            rows += (
                f'<tr><td><b>{a["name"]}</b><span class="dim">（{a["detail"]}）</span></td>'
                f'<td>{exp_label(e)}</td>'
                f'<td class="v {cls_ret(r)}">{signed(r)}</td>'
                f'<td>{verdict_pill(v)}</td></tr>')
        ex = []
        for a in ASSETS:
            k = a["key"]
            if s["verdict"][k] != "不符":
                continue
            txt = (EXPLAIN.get((s["code"], s["occ"])) or {}).get(k)
            if not txt:
                txt = "该阶段的方向与假设相反，尚无人工复核过的解释，保留分歧待补充。"
            ex.append(f'<div class="ex"><span class="a">{a["name"]}</span>（假设{("受益" if expected(k, s["growth"], s["infl"]) > 0 else "不受益")}，实际 {signed(s["rets"].get(k))}）：{esc(txt)}</div>')
        ex_html = (f'<div class="explain"><div class="dim" style="font-size:11.5px;margin-bottom:2px">不符合假设的资产 · 经济逻辑解释</div>{"".join(ex)}</div>'
                   if ex else '<div class="note" style="margin-top:8px">本阶段所有被覆盖的资产均符合假设，无需解释。</div>')
        y0, y1 = s["yield"]["d0"], s["yield"]["d1"]
        ys = f'{y0:.2f}% → {y1:.2f}%（{round((y1 - y0) * 100)}bp）' if (y0 is not None and y1 is not None) else "—"
        stage_blocks.append(
            f'<div class="stage"><div class="sh">'
            f'<div><span class="pill">{("阶段 " + str(i + 1))}</span> <span class="t">{s["start"]} ~ {s["end"]}</span>'
            f'<span class="r">（{s["weeks_n"]} 周）</span></div>'
            f'<div class="r">增长 <b>{s["growth"]}</b> · 通胀 <b>{s["infl"]}</b> · 流动性 <b>{s["liq"]}</b></div></div>'
            f'<div class="read">阶段末读数：PMI 3M <b>{st["pmi3"]:.2f}</b>　·　PPI 3M 均值差 <b>{st["ppi_diff"]:+.2f}pp</b>'
            f'　·　SHIBOR 隔夜 20D <b>{st["sh20"]:.3f}%</b> / 250D <b>{st["sh250"]:.3f}%</b>'
            f'　·　10Y 中债收益率 {ys}</div>'
            f'<table><tr><th>资产</th><th>最初的假设</th><th class="v">阶段实际</th><th>判定</th></tr>{rows}</table>'
            f'{ex_html}</div>')

    # 全年汇总
    sum_rows = ""
    for a in ASSETS:
        k = a["key"]
        h = D["hits"][k]
        y = D["ytd"].get(k)
        sum_rows += (
            f'<tr><td><b>{a["name"]}</b> <span class="dim">{a["detail"]}</span></td>'
            f'<td class="v">{h["hit"]} / {h["n"]}</td>'
            f'<td class="v {cls_ret(y)}">{signed(y)}</td>'
            f'<td class="dim">{("方向符合率 " + f"{h['hit'] / h['n'] * 100:.0f}%") if h["n"] else "未纳入判定"}</td></tr>')
    aux_rows = (
        f'<div class="kv"><span class="k">10Y 中债收益率</span><span class="val">{aux["cn10_start"]:.2f}% → {aux["cn10_end"]:.2f}%（{aux["cn10_chg_bp"]:+.0f}bp）</span></div>'
        f'<div class="kv"><span class="k">10Y TIPS 实际利率</span><span class="val">{aux["tips_start"]:.2f}% → {aux["tips_end"]:.2f}%（{aux["tips_chg_bp"]:+.0f}bp）</span></div>'
        f'<div class="kv"><span class="k">美元指数</span><span class="val">{aux["dxy_start"]:.1f} → {aux["dxy_end"]:.1f}（{aux["dxy_chg_pct"]:+.1f}%）</span></div>'
        f'<div class="kv"><span class="k">PPI 同比（年内区间）</span><span class="val">{aux["ppi_min"]:.1f}% ～ {aux["ppi_max"]:.1f}%</span></div>'
        f'<div class="kv"><span class="k">CPI 同比（年内区间）</span><span class="val">{aux["cpi_min"]:.1f}% ～ {aux["cpi_max"]:.1f}%</span></div>'
        f'<div class="kv"><span class="k">PMI 3 个月均值（年内区间）</span><span class="val">{aux["pmi3_min"]:.2f} ～ {aux["pmi3_max"]:.2f}</span></div>'
    )
    # 商品腿拆解（按品种贡献）
    cc = sorted(D["ytdCommContrib"].items(), key=lambda x: x[1])
    cc_neg = "、".join(f"{FUT_NAME.get(c, c)}{v:+.1f}pp" for c, v in cc if v < 0)[:400]
    cc_pos = "、".join(f"{FUT_NAME.get(c, c)}{v:+.1f}pp" for c, v in reversed(cc) if v > 0)[:400]

    html = f"""<!DOCTYPE html>
<html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>全天候年度追踪 · {YEAR}</title><style>{CSS}</style></head><body><div class="wrap">
<div class="hd"><div><h1>全天候年度追踪 · {YEAR}</h1>
<div class="sub">三因子状态 → 最初宏观假设 → 各资产实际表现 → 符合 / 不符合 → 经济逻辑解释</div></div>
<div class="sub">数据截至 {D["asof"]}　·　生成 {D["generatedAt"]}</div></div>
<div class="chips">
<span class="chip">当前状态 <b>{st_now["growth"]} · 通胀{st_now["infl"]} · 流动性{st_now["liq"]}</b></span>
<span class="chip">状态阶段 <b>{len(D["stages"])} 段 / 切换 {len(D["stages"]) - 1} 次</b></span>
<span class="chip">假设方向命中 <b>{n_hit} / {n_total}（{hit_rate:.0f}%）</b></span>
<span class="chip">口径 <b>中国三因子 · 日/周度</b></span>
</div>

{cur}

<div class="card"><h2>一、三维状态定义（三条规则，全部可复算）</h2>
<div class="note">
<b>增长</b>　= 中国制造业 PMI 的 3 个月均值，对 50 判定：≥50 扩张，&lt;50 收缩（月末发布，当月最后一天起可得）。<br>
<b>通胀</b>　= PPI 同比的 3 个月均值，对前 3 个月均值之差：&gt; +0.1pp 上行，&lt; −0.1pp 下行，其余走平（次月 9 日起可得）。用 PPI 而非 CPI：{YEAR} 年再通胀集中在上游（PPI {aux["ppi_min"]:.1f}%→{aux["ppi_max"]:.1f}%），CPI 全年 {aux["cpi_min"]:.1f}～{aux["cpi_max"]:.1f}% 几乎不动，CPI 会把「上游通胀」读成「没有通胀」。<br>
<b>流动性</b>　= SHIBOR 隔夜均值的 20 日均值 对 250 日均值：20D &lt; 250D 宽松，20D &gt; 250D 收紧。<br>
每周取当周最后一个交易日的可得数据定状态；状态连续相同的周合并为一个「阶段」；阶段收益 = 阶段末收盘 ÷ 上一阶段末收盘 − 1。
</div></div>

<div class="card"><h2>二、{YEAR} 年时间轴（从年初到现在）</h2>{timeline}</div>

<div class="card"><h2>三、最初的宏观假设（增长 × 通胀四象限 → 受益 / 不受益）</h2>{quad_html}
<div class="note" style="margin-top:8px">来自产品宣传材料 P5：增长高于/低于预期 × 通胀高于/低于预期。
本表把它落到本页的中文口径：增长用 PMI 3M 对 50，通胀用 PPI 3M 方向。<b>美股（纳指）、CTA 不在该假设的覆盖范围内</b>——
纳指由美国自身增长/通胀与美元定价，CTA 是趋势策略（全象限），本页只列实际表现、不做方向判定。
流动性是第三维：不改变四象限的基准方向，只在不符合项的解释里作为修正因子引用（宽松利好债与成长，收紧反之）。</div></div>

<div class="card"><h2>四、逐阶段复盘 · 假设 vs 实际（按时间从年初到现在）</h2>
<div class="note" style="margin-bottom:10px">判定按<b>方向</b>：假设「受益」且实际 &gt; 0 → 符合；假设「不受益」且实际 &lt; 0 → 符合；符号相反 → 不符。
幅度见数值列（正红负绿）。不符合的每一项都在下方给出经济逻辑解释。</div>
{"".join(stage_blocks)}</div>

<div class="card"><h2>五、全年汇总 · 假设命中率与资产表现</h2>
<div class="grid2">
<div><table><tr><th>资产</th><th class="v">方向命中</th><th class="v">年初至今</th><th>说明</th></tr>{sum_rows}</table>
<div class="note" style="margin-top:8px">合计方向命中 <b>{n_hit} / {n_total}（{hit_rate:.0f}%）</b>。CTA 无可用公开日序列，不参与判定。</div></div>
<div><div class="note" style="margin-bottom:4px"><b>同期估值锚（年初 → 期末）</b></div>{aux_rows}</div>
</div>
<div class="note" style="margin-top:10px"><b>商品腿（南华综合剔贵金属·复刻）年内拆解：</b>
拖累 {cc_neg}；贡献 {cc_pos}。固定 2026 官方权重、按品种线性加总，不含展期收益。</div>
</div>

<div class="card"><h2>六、这一年的三条读数</h2><div class="note">
1. <b>全年通胀维度只判出「上行」一个状态</b>（PPI 同比从 {aux["ppi_min"]:.1f}% 一路抬到 {aux["ppi_max"]:.1f}%），于是五个阶段拿到的是同一套预期：商品/黄金受益、股/债不受益。但资产交易的是<b>边际与预期</b>：南华商品 3 月 16 日已见顶、沪金 1 月 29 日已见顶、10Y 中债收益率全年从 {aux["cn10_start"]:.2f}% 下行到 {aux["cn10_end"]:.2f}%——慢变量（PPI 同比）确认时，价格已经把故事讲完。<br>
2. <b>「通胀上行 → 长期国债不利」这条全年 0 次兑现</b>：五个阶段 10Y 国债全部正收益。原因是 PPI 上行是成本推动、CPI 不跟，长端定价的是增长下行与资金面（{aux["cn10_chg_bp"]:+.0f}bp），不是 PPI。<br>
3. <b>「不受益」的判断比「受益」更耐用</b>：股票在五个阶段里 4 次符合「不受益」（只有年初至 5 月底的流动性宽松 + 估值修复行情除外）；而黄金 / 商品各 5 次里只对 2 次——
直接定价锚是 10Y TIPS（{aux["tips_start"]:.2f}% → {aux["tips_end"]:.2f}%，{aux["tips_chg_bp"]:+.0f}bp）和美元（{aux["dxy_chg_pct"]:+.1f}%），不是「通胀上行」这个标签。
</div></div>

<div class="card"><h2>口径与来源</h2><div class="note">
<b>数据源</b>：PMI / CPI / PPI / 中债 10Y 来自东方财富（国家统计局、中债）；SHIBOR 隔夜来自中国货币网；中证1000、沪金ETF、20 个 NHCI 成分主力连续来自新浪财经；纳指100、10Y TIPS、美元指数来自 scripts/raw_series.json（CI 每日刷新）。<br>
<b>资产腿口径</b>：A股 = 中证1000 指数（产品为指增，指数不含超额）；长期国债 = 中债 10Y 收益率变动 × 久期 {BOND_DUR:.0f} 折成价格收益（不含票息与基差）；商品 = 南华综合指数剔除贵金属（AU/AG）后按 2026 官方权重线性复刻，<b>非官方指数点位</b>，不含展期收益；黄金 = 沪金ETF 518880 收盘；美股 = 纳指100。<br>
<b>时点</b>：周度取当周最后交易日；月度数据按发布时点滞后使用（PMI 月末、PPI 次月 9 日）。<br>
<b>局限</b>：① 方向判定只看符号不看幅度；② 商品复刻为主力连续价格、未做移仓调整，个别品种（如白银）存在跳空偏差，故黄金/白银不进商品腿；③ 人工解释按 2026-12-17 数据快照撰写，为复核后的归因、不是唯一因果；④ 本页是公开数据与产品最初宏观假设的对照复盘，<b>不是产品净值、不构成投资建议</b>。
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
    except Exception as e:
        print("[annual] 取数失败，回退上一版快照:", str(e)[:120])
        if not old or not old.get("raw"):
            raise SystemExit("[annual] 无可用快照")
        raw = old["raw"]

    wdoc = load_json(os.path.join(HERE, "nanhua_nhci_2026.json"), None)
    if not wdoc:
        raise SystemExit("missing nanhua_nhci_2026.json")
    weights = {m["code"]: m["weight"] / 100.0 for m in wdoc["members"]}

    D = analyze(raw, weights)

    snap = {"generatedAt": D["generatedAt"], "asof": D["asof"], "year": YEAR, "raw": raw,
            "result": {k: D[k] for k in ("stages", "ytd", "hits", "n_hit", "n_total", "aux", "state_now", "start")}}
    with open(snap_path, "w", encoding="utf-8") as f:
        json.dump(snap, f, ensure_ascii=False, indent=1)
    with open(os.path.join(REPO, "allweather-annual.html"), "w", encoding="utf-8") as f:
        f.write(render(D))

    print(f"[annual] {YEAR} asof={D['asof']} stages={len(D['stages'])} hit={D['n_hit']}/{D['n_total']}")
    for s in D["stages"]:
        print(f"  {s['start']}~{s['end']} {s['code']} ({s['weeks_n']}w) "
              + " ".join(f"{k}:{s['rets'][k]:+.2f}" if s['rets'][k] is not None else f"{k}:—" for k in
                         ("cn_equity", "cn_rates", "commodity", "gold", "us_equity"))
              + " | " + " ".join(f"{k}={v}" for k, v in s["verdict"].items()))
    print("[annual] DONE — allweather-annual.html generated")


if __name__ == "__main__":
    main()
