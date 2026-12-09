#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
中美周期同步 / 分化监控
========================
纯标准库实现（CI 与本地都不需要 pandas）。

数据源
  CN 10Y 国债收益率   : 东方财富 datacenter  RPTA_WEB_TREASURYYIELD  (字段 EMM00166466，已用 2026-11-24 公开值 1.59% 校验)
  CN 制造业 PMI       : 东方财富 RPT_ECONOMY_PMI   (MAKE_INDEX)
  CN CPI / PPI 同比    : 东方财富 RPT_ECONOMY_CPI / RPT_ECONOMY_PPI
  CN LPR 1Y/5Y        : 中国货币网 LprHis
  人民币中间价          : 中国货币网 CcprHisNew（分页 15 条/页）
  美国一侧             : scripts/raw_series.json（由现有 daily-update 流水线每日刷新）

输出
  scripts/china_us_sync.json    机器可读快照
  china-us-sync.html            自包含页面（无 JS / 无外部请求，可离线打开）
"""

import json, math, os, ssl, sys, time, datetime as dt, statistics as st, urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
CTX = ssl.create_default_context(); CTX.check_hostname = False; CTX.verify_mode = ssl.CERT_NONE
UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)", "Referer": "https://data.eastmoney.com/"}


# ---------------------------------------------------------------- 规则阈值
# 全部为固定阈值，写在页面「口径」一节，改动必须留档
D_SYNC_MAX   = 40.0   # 分化度 < 40  → 同步区
D_DIVERGE_MIN = 70.0  # 分化度 > 70  → 分化区
CORR_WARN     = 0.20  # 股债 60d 相关性 > 0.20 → 四象限开始被压缩
CORR_PINCH    = 0.40  # > 0.40 → 已明显压缩，分散效果接近失效
FX_WARN       = 2.0   # 人民币 3 个月升值 > 2% → 美元资产腿被汇率拖累

STALE_DAYS = {"us10": 5, "cn10": 5, "fx": 7, "pmi": 45, "cpi": 45, "pce": 60}


def get(url, ref=None, tries=4):
    h = dict(UA)
    if ref: h["Referer"] = ref
    err = None
    for i in range(tries):
        try:
            r = urllib.request.Request(url, headers=h)
            return urllib.request.urlopen(r, timeout=30, context=CTX).read().decode("utf-8", "ignore")
        except Exception as e:
            err = e
            time.sleep(1.2 * (i + 1))
    raise err


def em(report, sort_col, page_size=500, page=1):
    u = ("https://datacenter-web.eastmoney.com/api/data/v1/get?"
         f"reportName={report}&columns=ALL&pageSize={page_size}&pageNumber={page}"
         f"&sortColumns={sort_col}&sortTypes=-1")
    j = json.loads(get(u))
    r = j.get("result") or {}
    return r.get("data") or [], int(r.get("pages") or 1)


def num(x):
    try:
        v = float(x)
        return v if v == v else None
    except Exception:
        return None


# ---------------------------------------------------------------- 取数：中国
def fetch_cn():
    out = {"src": {}}
    c10 = []
    for p in range(1, 4):
        d, pages = em("RPTA_WEB_TREASURYYIELD", "SOLAR_DATE", 500, p)
        if not d: break
        c10 += [(r["SOLAR_DATE"][:10], num(r["EMM00166466"])) for r in d]
        if p >= pages: break
    out["cn10"] = sorted([x for x in c10 if x[1] is not None])
    out["src"]["cn10"] = "东方财富 · 中债国债到期收益率(10Y)"

    for key, report, field in (("cn_pmi", "RPT_ECONOMY_PMI", "MAKE_INDEX"),
                               ("cn_cpi", "RPT_ECONOMY_CPI", "NATIONAL_SAME"),
                               ("cn_ppi", "RPT_ECONOMY_PPI", "BASE_SAME")):
        d, _ = em(report, "REPORT_DATE", 120)
        out[key] = sorted([(r["REPORT_DATE"][:7], num(r[field])) for r in d if num(r[field]) is not None])
    out["src"]["cn_pmi"] = "国家统计局 / 东方财富"
    out["src"]["cn_cpi"] = "国家统计局 / 东方财富"
    out["src"]["cn_ppi"] = "国家统计局 / 东方财富"

    try:
        j = json.loads(get("https://www.chinamoney.com.cn/ags/ms/cm-u-bk-currency/LprHis"
                           "?lang=CN&startDate=2024-12-01&endDate=" + dt.date.today().isoformat(),
                           ref="https://www.chinamoney.com.cn/"))
        out["lpr"] = sorted([(r["showDateCN"], num(r["1Y"]), num(r["5Y"])) for r in j.get("records") or []])
    except Exception as e:
        out["lpr"] = []
        print("  ! LPR 失败:", str(e)[:70])
    out["src"]["lpr"] = "中国货币网 · 贷款市场报价利率"

    fx, pn = [], 1
    end = dt.date.today().isoformat()
    start = (dt.date.today() - dt.timedelta(days=350)).isoformat()
    base = ("https://www.chinamoney.com.cn/ags/ms/cm-u-bk-ccpr/CcprHisNew"
            f"?startDate={start}&endDate={end}&currency=USD/CNY")
    try:
        while pn <= 28:
            j = json.loads(get(base + f"&pageNum={pn}", ref="https://www.chinamoney.com.cn/"))
            rec = j.get("records") or []
            if not rec: break
            fx += [(r["date"], num((r.get("values") or [None])[0])) for r in rec]
            if pn >= int((j.get("data") or {}).get("pageTotal") or 1): break
            pn += 1
            time.sleep(0.35)
    except Exception as e:
        print("  ! 汇率失败:", str(e)[:70])
    out["fx"] = sorted([x for x in fx if x[1] is not None])
    out["src"]["fx"] = "中国货币网 · 人民币兑美元中间价"

    # 资产腿行情（新浪财经日线，用于实际利率传导分析）
    legs = (("cn_eq300", "sh000300"), ("cn_eq1000", "sh000852"), ("cn_gold", "sh518880"))
    for key, sym in legs:
        ser = []
        try:
            u = ("https://money.finance.sina.com.cn/quotes_service/api/json_v2.php/"
                 f"CN_MarketData.getKLineData?symbol={sym}&scale=240&ma=no&datalen=1300")
            rows = json.loads(get(u, ref="https://finance.sina.com.cn/"))
            ser = sorted([(r["day"], num(r["close"])) for r in rows if num(r.get("close")) is not None])
        except Exception as e:
            print(f"  ! {sym} 失败:", str(e)[:70])
        out[key] = ser
    out["src"]["legs"] = ("新浪财经 · 中证1000 / 黄金ETF(518880) 日收盘；"
                          "美国侧纳指、铜、标普500 来自本地多源序列；中债 10Y 为收益率久期折价")
    return out


# ---------------------------------------------------------------- 序列工具
def to_dict(pairs): return {str(d): v for d, v in (pairs or []) if v is not None}
def mon(pairs): return {str(d)[:7]: v for d, v in (pairs or []) if v is not None}

def monthly_avg(d):
    t = {}
    for k, v in d.items(): t.setdefault(k[:7], []).append(v)
    return {m: sum(a) / len(a) for m, a in t.items()}

def ffill(series, grid):
    out, cur, asof = {}, None, None
    for m in grid:
        if m in series: cur, asof = series[m], m
        out[m] = (cur, asof)
    return out

def pct_rank(vals, x):
    a = [v for v in vals if v is not None]
    if not a or x is None or len(a) < 6: return None
    return 100.0 * sum(1 for v in a if v < x) / len(a)

def pstdev(a): return st.pstdev(a) if len(a) > 1 else 0.0


# ---------------------------------------------------------------- 计算
QUAD_LABEL = {
    "growth_up_infl_up": "增长高于预期 · 通胀高于预期",
    "growth_up_infl_down": "增长高于预期 · 通胀低于预期",
    "growth_down_infl_up": "增长低于预期 · 通胀高于预期",
    "growth_down_infl_down": "增长低于预期 · 通胀低于预期",
}


def quadrant_pack(raw, asof):
    """四象限水平判定：唯一计算源，全天候页直接读取，不再各算一遍。"""
    def side(v, thr):
        return None if v is None else ("up" if v >= thr else "down")

    def date_for(key):
        # 历史别名 pmi 实为美国 ISM 日期；中国 PMI 用 cn_pmi，
        # PCE/CPI 优先取 raw 内自带的实际期次，避免跨月错配。
        if key == "pce_yoy":
            return raw.get("pce_asof") or asof.get("core_pce")
        if key == "cn_cpi":
            return raw.get("cpi_asof") or asof.get("cn_cpi")
        if key == "pmi":  # 旧缓存里 pmi 是历史别名，实为美国 ISM 期次
            return asof.get("cn_pmi") or asof.get("cnpmi")
        if key == "ism":
            return asof.get("ism") or asof.get("pmi")
        return asof.get(key)

    out = {}
    for eco, gk, ik, gthr, ithr, grule, irule in (
        ("CN", "pmi", "cn_cpi", 50.0, 2.0, "PMI≥50", "CPI≥2%"),
        ("US", "ism", "pce_yoy", 50.0, 2.5, "ISM≥50", "PCE≥2.5%"),
    ):
        g, i = side(num(raw.get(gk)), gthr), side(num(raw.get(ik)), ithr)
        qid = f"growth_{g}_infl_{i}" if g and i else None
        out[eco] = {
            "growth": g, "infl": i, "id": qid,
            "label": QUAD_LABEL.get(qid, "数据不足"),
            "inputs": {gk: num(raw.get(gk)), ik: num(raw.get(ik))},
            "asof": {"growth": date_for(gk), "infl": date_for(ik)},
            "rule": f"{grule} / {ithr:g}%\uFF08水平判定，非方向预测\uFF09",
        }
    return out


def leg_series(cn, rs):
    """国内两条真实腿：新浪抓不到时回退到代理序列，并标记回退状态。
    回退只在真实腿样本不足 60 个交易日时触发，代理口径与全天候页一致。"""
    eq = to_dict(cn.get("cn_eq1000") or [])
    gd = to_dict(cn.get("cn_gold") or [])
    fallback = {}
    if len(eq) < 60:
        eq = to_dict(rs.get("spx") or [])
        fallback["cn_equity"] = "标普500（真实腿不可达，代理回退）"
    if len(gd) < 60:
        gd = to_dict(rs.get("gold") or [])
        fallback["gold"] = "黄金（真实腿不可达，代理回退）"
    return eq, gd, fallback


def asset_returns(cn, rs, days=20):
    """六条资产腿近 N 个交易日的收益，供全天候页做「锚 vs 实际表现」对照。

    key 与全天候六资产完全一致：cn_equity / cn_rates / commodity / cta / us_equity / gold。
    四条真实腿取日收盘（中债走久期折价）；商品、CTA 用代理并明确标注。
    各腿按自己的交易日序列回溯，避免短历史代理腿把全表拖回旧日期。
    失败返回空 dict，调用方回退代理序列。"""
    try:
        eq, gd, fallback = leg_series(cn, rs)
        d = {
            "cn_equity": eq,
            "gold": gd,
            "us_equity": to_dict(rs.get("ndx_comp")),
            "commodity": to_dict(rs.get("copper")),
            "cta": to_dict(rs.get("spx")),
        }
        src_map = {
            "cn_equity": fallback.get("cn_equity", "中证1000 真实日收盘"),
            "gold": fallback.get("gold", "沪金ETF 真实日收盘"),
            "us_equity": "纳指 真实日收盘",
            "commodity": "铜（商品代理）",
            "cta": "标普500（CTA 趋势代理）",
        }
        cn10 = to_dict(cn.get("cn10"))
        out = {}
        for k, px in d.items():
            ds = sorted(px)
            if len(ds) <= days:
                continue
            a, b = ds[-days - 1], ds[-1]
            if px[a]:
                out[k] = {"v": (px[b] / px[a] - 1) * 100, "asof": b, "src": src_map[k]}
        ds10 = sorted(cn10)
        if len(ds10) > days:
            a, b = ds10[-days - 1], ds10[-1]
            out["cn_rates"] = {"v": -(cn10[b] - cn10[a]) * BOND_DUR,
                               "asof": b, "src": "中债10Y收益率 × 久期8折价"}
        return out
    except Exception:
        return {}


def compute(cn):
    rs = json.load(open(os.path.join(HERE, "raw_series.json"), encoding="utf-8"))
    us10 = to_dict(rs["dgs10"]); spx = to_dict(rs["spx"])
    cn10 = to_dict(cn["cn10"])
    cnpmi, cncpi = mon(cn["cn_pmi"]), mon(cn["cn_cpi"])
    usism, usffr, pce = mon(rs["mfg_pmi"]), mon(rs["ffr_eff"]), mon(rs["core_pce"])

    us10m, cn10m = monthly_avg(us10), monthly_avg(cn10)

    ps = sorted(pce.items()); pce_yoy = {}
    for i in range(12, len(ps)):
        m, v = ps[i]; pv = ps[i - 12][1]
        if pv: pce_yoy[m] = (v / pv - 1) * 100

    grid = [m for m in sorted(set(us10m) & set(cn10m)) if m >= "2021-07"]
    g_ism, g_pmi = ffill(usism, grid), ffill(cnpmi, grid)
    g_cpi, g_pce = ffill(cncpi, grid), ffill(pce_yoy, grid)

    spread, growth, infl = [], [], []
    for m in grid:
        spread.append((us10m[m] - cn10m[m]) * 100)
        growth.append(g_ism[m][0] - g_pmi[m][0] if g_ism[m][0] is not None and g_pmi[m][0] is not None else None)
        infl.append(g_pce[m][0] - g_cpi[m][0] if g_pce[m][0] is not None and g_cpi[m][0] is not None else None)

    def comp(vals, unit, label):
        cur = vals[-1]
        valid = [v for v in vals if v is not None]
        prev3 = [v for v in vals[-4:-1] if v is not None]
        return {
            "label": label, "unit": unit, "v": cur, "n": len(valid),
            "med": st.median(valid) if valid else None,
            "sd": pstdev(valid),
            "pct": pct_rank([abs(v) for v in valid], abs(cur) if cur is not None else None),
            "d3": (cur - prev3[-1]) if (cur is not None and prev3) else None,
            "hist": [[m, v] for m, v in zip(grid, vals)],
        }

    C = {
        "spread": comp(spread, "bp", "10Y 利差"),
        "growth": comp(growth, "pts", "增长差"),
        "infl":   comp(infl, "pp", "通胀差"),
    }
    ps_ = [C[k]["pct"] for k in C if C[k]["pct"] is not None]
    D = sum(ps_) / len(ps_) if ps_ else None

    # 政策方向（12 个月变化，符号判定）
    ffr_now = usffr[grid[-1]][0] if grid[-1] in usffr else (sorted(usffr.items())[-1][1] if usffr else None)
    fm = sorted(usffr)
    cutoff = (dt.date.today() - dt.timedelta(days=365)).isoformat()[:7]
    cands = [m for m in fm if m <= cutoff]
    ffr_base = usffr[max(cands)] if cands else (usffr[fm[0]] if fm else None)
    lpr = cn.get("lpr") or []
    lpr_now = lpr[-1][1] if lpr else None
    lpr_base = None
    if lpr:
        cut = (dt.date.today() - dt.timedelta(days=365)).isoformat()
        lpr_base = next((x[1] for x in lpr if x[0] >= cut), lpr[0][1])
    d_ffr = (ffr_now - ffr_base) if (ffr_now is not None and ffr_base is not None) else None
    d_lpr = (lpr_now - lpr_base) if (lpr_now is not None and lpr_base is not None) else None

    def pol_state(a, b):
        if a is None or b is None: return "na"
        if abs(a) < 0.125 and abs(b) < 0.125: return "both_hold"
        if abs(a) < 0.125 or abs(b) < 0.125: return "one_side"
        if a > 0 and b > 0: return "sync_tight"
        if a < 0 and b < 0: return "sync_easy"
        return "divergent"

    stt = pol_state(d_ffr, d_lpr)

    # 汇率通道（按日历日回溯，避免交易日数错位）
    fx = cn.get("fx") or []
    fxd = [v for _, v in fx]
    fx_pack = {"last": fxd[-1] if fxd else None, "asof": fx[-1][0] if fx else None,
               "d3m": None, "d12m": None, "vol60": None}
    if fx:
        d0 = dt.date.fromisoformat(fx[-1][0])
        def back(days):
            t = (d0 - dt.timedelta(days=days)).isoformat()
            return next((v for d, v in fx if d >= t), None)
        p3, p12 = back(92), back(365)
        if p3: fx_pack["d3m"] = (fxd[-1] / p3 - 1) * 100
        if p12: fx_pack["d12m"] = (fxd[-1] / p12 - 1) * 100
    if len(fxd) > 61:
        fx_pack["vol60"] = pstdev([math.log(fxd[i] / fxd[i - 1]) for i in range(1, len(fxd))][-60:]) * math.sqrt(252) * 100

    # 股债 60d 相关性（收益口径：标普日收益 vs 10Y 日变动）
    def sb_corr(win=60):
        ds = sorted(set(spx) & set(us10))
        a = [spx[ds[i]] / spx[ds[i - 1]] - 1 for i in range(1, len(ds))]
        b = [us10[ds[i]] - us10[ds[i - 1]] for i in range(1, len(ds))]
        dts = ds[1:]; out = []
        for i in range(win - 1, len(a)):
            xa, xb = a[i - win + 1:i + 1], b[i - win + 1:i + 1]
            n = len(xa); ma, mb = sum(xa) / n, sum(xb) / n
            cov = sum((p - ma) * (q - mb) for p, q in zip(xa, xb)) / n
            sa = math.sqrt(sum((p - ma) ** 2 for p in xa) / n)
            sb = math.sqrt(sum((q - mb) ** 2 for q in xb) / n)
            out.append([dts[i], cov / (sa * sb) if sa * sb else 0.0])
        return out

    cser = sb_corr()
    corr = {"last": cser[-1][1] if cser else None, "asof": cser[-1][0] if cser else None,
            "max": max(x[1] for x in cser) if cser else None,
            "min": min(x[1] for x in cser) if cser else None,
            "series": cser[-400:]}
    cut6 = (dt.date.today() - dt.timedelta(days=182)).isoformat()
    corr["d6m"] = next((v for d, v in cser if d >= cut6), None)

    RR = real_rate_block(rs, cn, cn10, cn10m, cncpi, us10, us10m)
    AS = {"us10": sorted(us10m)[-1], "cn10": sorted(cn10m)[-1],
          "pmi": sorted(usism)[-1] if usism else None,
          "cnpmi": sorted(cnpmi)[-1] if cnpmi else None,
          "ism": sorted(usism)[-1] if usism else None,
          "cn_pmi": sorted(cnpmi)[-1] if cnpmi else None,
          "core_pce": sorted(pce_yoy)[-1] if pce_yoy else None,
          "cn_cpi": sorted(cncpi)[-1] if cncpi else None,
          "lpr": lpr[-1][0] if lpr else None,
          "fx": fx_pack["asof"], "corr": corr["asof"]}
    _raw_now = {
        "pmi": g_pmi[grid[-1]][0], "cn_cpi": g_cpi[grid[-1]][0],
        "ism": g_ism[grid[-1]][0], "pce_yoy": g_pce[grid[-1]][0],
    }
    tip = (RR.get("tips") or {}) if isinstance(RR, dict) else {}
    DR = {
        "quadrants": quadrant_pack(_raw_now, AS),
        "realRate": {"value": tip.get("v"), "pct": tip.get("pct"),
                     "date": tip.get("asof"), "basis": "近 756 观测",
                     "window": 756, "source": "sync.rr.tips（唯一计算源）"},
    }

    return {
        "generated_at": dt.datetime.now().strftime("%Y-%m-%d %H:%M"),
        "grid": grid,
        "components": C, "D": D,
        "raw": {"us10": us10m.get(grid[-1]), "cn10": cn10m.get(grid[-1]),
                "ism": g_ism[grid[-1]][0], "pmi": g_pmi[grid[-1]][0],
                "pce_yoy": g_pce[grid[-1]][0], "cn_cpi": g_cpi[grid[-1]][0],
                "pce_asof": g_pce[grid[-1]][1], "cpi_asof": g_cpi[grid[-1]][1]},
        "policy": {"ffr": ffr_now, "ffr_base": ffr_base, "d_ffr": d_ffr,
                   "lpr": lpr_now, "lpr_base": lpr_base, "d_lpr": d_lpr, "state": stt},
        "fx": fx_pack, "corr": corr,
        "rr": RR,
        "derived": DR,
        "assetReturns": asset_returns(cn, rs),
        "as_of": AS,
        "src": {**cn.get("src", {}), "us": "FRED / Treasury（raw_series.json，CI 每日刷新）",
                "corr": "标普 500 日收益 vs 10Y 美债日变动，60 日窗口"},
    }


# ---------------------------------------------------------------- 实际利率传导
RR_WIN   = 20    # 观察窗口（交易日）
RR_THR   = 8.0   # 实际利率 20 日变动阈值（bp），超过才算「上行 / 下行」
RATE_THR = 8.0   # 中美 10Y 20 日变动阈值（bp），用于区分「同步 / 分化 / 其中一国按住」
BOND_DUR = 8.0   # 中债久期假设（用于把收益率变动折成价格收益）


def real_rate_block(rs, cn, cn10, cn10m, cncpi, us10, us10m):
    """全球实际利率（10Y TIPS）对六条资产腿的传导：水平、变化、beta、情形矩阵。

    六腿 key 与全天候六资产完全一致：cn_equity / cn_rates / commodity / cta / us_equity / gold。
    商品用铜代理、CTA 用标普500趋势代理（与全天候页代理口径相同），并在页面标注。
    全部为实测计算，无拟合参数；假设只有两项（窗口 20 日、久期 8），写在页面口径里。
    """
    tips = to_dict(rs.get("tips10"))
    ndx = to_dict(rs.get("ndx_comp"))
    copper = to_dict(rs.get("copper"))
    spx = to_dict(rs.get("spx"))
    eq1000, cgold, fallback = leg_series(cn, rs)

    if not tips or not eq1000 or not cgold:
        return {"ok": False}

    W = RR_WIN
    # 两条时间轴，区别很重要：
    #   dates_all — 除商品外七条序列的交集（约 4 年）。各腿 beta 用这条轴，
    #               因为敏感度是"单腿 vs 实际利率"，没有理由要求商品同时在场。
    #   dates     — 六条腿同时在场（受铜序列所限仅约 2 年），只用于四情形矩阵，
    #               因为矩阵要求同一窗口里六条腿都可观测。
    # 混用这两条轴会把铜的历史不足传染给全部腿，让 β 被单一行情放大数倍。
    dates_all = sorted(set(tips) & set(ndx) & set(spx) & set(eq1000) & set(cgold)
                       & set(cn10) & set(us10))
    dates = sorted(set(dates_all) & set(copper))
    if len(dates_all) < W * 8 or len(dates) < W * 4:
        return {"ok": False}

    def leg_ret(k, px, i, j, ax):
        """腿在 ax[i] → ax[j] 的百分比收益。中债走收益率-久期折价。"""
        if i is None or j is None or j >= len(ax) or i < 0:
            return None
        if k == "cn_rates":
            a, b = cn10.get(ax[i]), cn10.get(ax[j])
            return None if (a is None or b is None) else -(b - a) * 100 * BOND_DUR / 100
        a, b = px.get(ax[i]), px.get(ax[j])
        return (b / a - 1) * 100 if (a and b) else None

    def rr_move_bp(ax, i):
        if i - W < 0:
            return None
        a, b = tips.get(ax[i - W]), tips.get(ax[i])
        return None if (a is None or b is None) else (b - a) * 100

    # 与全天候六资产一一对应：前两条为国内腿，后四条与全天候同名同序
    LEGS = (("cn_equity", "中国权益", eq1000, fallback.get("cn_equity", "中证1000 · 真实日收盘")),
            ("cn_rates", "利率债", cn10, "中债10Y · 久期8折价"),
            ("commodity", "商品", copper, "铜 · 商品代理"),
            ("cta", "CTA", spx, "标普500 · 趋势代理"),
            ("us_equity", "海外权益", ndx, "纳指 · 真实日收盘"),
            ("gold", "黄金", cgold, fallback.get("gold", "沪金ETF · 真实日收盘")))

    # ---------- beta：实际利率变动 100bp 对应的腿收益（%），每腿用自身最长样本 ----------
    def ols(xa, ya, lag=W):
        """OLS 斜率 + Newey-West 标准误。

        必须用 NW 标准误：窗口重叠（相邻两期共享 19 天）会让朴素标准误严重偏小，
        看起来"显著"其实未必。滞后阶取 W（窗口长度）。
        """
        n = len(xa)
        if n < 60:
            return None
        mx, my = sum(xa) / n, sum(ya) / n
        sxx = sum((v - mx) ** 2 for v in xa)
        sxy = sum((p - mx) * (q - my) for p, q in zip(xa, ya))
        syy = sum((q - my) ** 2 for q in ya)
        if not sxx or not syy:
            return None
        b = sxy / sxx
        a = my - b * mx
        res = [q - (a + b * p) for p, q in zip(xa, ya)]
        se = math.sqrt((sum(r * r for r in res) / (n - 2)) / sxx)
        u = [r * p for r, p in zip(res, xa)]
        S = sum(v * v for v in u)
        for L in range(1, lag + 1):
            w = 1 - L / (lag + 1)
            for i in range(L, n):
                S += 2 * w * u[i] * u[i - L]
        se_nw = math.sqrt(S / sxx ** 2) if S > 0 else se
        return {"b": b * 100, "se": se_nw * 100,
                "t": (b / se_nw) if se_nw else None,
                "r2": 1 - sum(r * r for r in res) / syy, "n": n}

    def beta_one(k, px):
        """单腿 beta。商品用 dates（铜序列只有 2 年），其余腿用 dates_all（约 4 年）。"""
        ax = dates if k == "commodity" else dates_all
        xa, ya = [], []
        for i in range(W, len(ax)):
            x = rr_move_bp(ax, i)
            if x is None:
                continue
            y = leg_ret(k, px, i - W, i, ax)
            if y is None:
                continue
            xa.append(x)
            ya.append(y)
        st = ols(xa, ya)
        if st:
            st["from"], st["to"] = ax[W], ax[-1]
        return st

    # ---------- 全样本基准（用于把趋势漂移从情形收益里剥掉） ----------
    base_ret = {k: [] for k, *_ in LEGS}
    for i in range(W, len(dates)):
        row = {k: leg_ret(k, px, i - W, i, dates) for k, _, px, _ in LEGS}
        if any(v is None for v in row.values()):
            continue
        for k in base_ret:
            base_ret[k].append(row[k])
    baseline = {k: (sum(v) / len(v) if v else None) for k, v in base_ret.items()}

    # ---------- 情形矩阵：实际利率方向 × 中美是否同步（同期 20 日收益） ----------
    def regime_at(i):
        rr = rr_move_bp(dates, i)
        if rr is None or i - W < 0:
            return None, None
        if rr > RR_THR:
            d = "up"
        elif rr < -RR_THR:
            d = "down"
        else:
            d = "flat"
        dc = (cn10.get(dates[i]) - cn10.get(dates[i - W])) * 100
        du = (us10.get(dates[i]) - us10.get(dates[i - W])) * 100
        if dc is None or du is None:
            return d, None
        if abs(dc) < RATE_THR and abs(du) < RATE_THR:
            s = "hold"
        elif dc * du > 0:
            s = "sync"
        else:
            s = "div"
        return d, s

    CELLS = [("up", "sync", "实际利率上行 · 中美同步"),
             ("up", "div", "实际利率上行 · 中美分化"),
             ("down", "sync", "实际利率下行 · 中美同步"),
             ("down", "div", "实际利率下行 · 中美分化")]
    agg = {c[:2]: {k: [] for k, *_ in LEGS} for c in CELLS}
    cnt = {c[:2]: 0 for c in CELLS}
    n_win = 0
    for i in range(W, len(dates)):
        d, s = regime_at(i)
        key = (d, s)
        if key not in agg:
            continue
        row = {k: leg_ret(k, px, i - W, i, dates) for k, _, px, _ in LEGS}
        if any(v is None for v in row.values()):
            continue
        n_win += 1
        cnt[key] += 1
        for k in agg[key]:
            agg[key][k].append(row[k])

    matrix = []
    for c in CELLS:
        d = agg[c[:2]]
        avg = {k: (sum(v) / len(v) if v else None) for k, v in d.items()}
        matrix.append({
            "label": c[2], "key": f"{c[0]}_{c[1]}", "n": cnt[c[:2]],
            "legs": avg,
            "excess": {k: (None if (avg[k] is None or baseline.get(k) is None) else avg[k] - baseline[k])
                       for k in avg},
        })

    # ---------- 当前读数 ----------
    def back_idx(days):
        t = (dt.date.fromisoformat(dates[-1]) - dt.timedelta(days=days)).isoformat()
        c = [i for i, x in enumerate(dates) if x >= t]
        return c[0] if c else None

    tv = tips.get(dates[-1])
    i3, i12 = back_idx(92), back_idx(365)

    def dxx(i):
        if i is None:
            return None
        a = tips.get(dates[i])
        return (tv - a) * 100 if a else None

    leg_now = {k: {"beta": beta_one(k, px)} for k, _, px, _ in LEGS}

    # 3M / 12M 收益（按价格回溯，不依赖 W）
    PXMAP = {"cn_equity": eq1000, "commodity": copper, "cta": spx,
             "us_equity": ndx, "gold": cgold}
    for k in leg_now:
        if k == "cn_rates":
            for tag, idx in (("r3m", i3), ("r12m", i12)):
                leg_now[k][tag] = (None if idx is None else -(cn10[dates[-1]] - cn10[dates[idx]]) * BOND_DUR)
        else:
            px = PXMAP[k]
            for tag, idx in (("r3m", i3), ("r12m", i12)):
                leg_now[k][tag] = (None if idx is None
                                   else (px[dates[-1]] / px[dates[idx]] - 1) * 100)

    cd, cs = regime_at(len(dates) - 1)
    cur_key = f"{cd}_{cs}" if cd in ("up", "down") and cs in ("sync", "div") else None

    # 实际利率 vs 名义利率（美元侧）近 12 个月的分化：通胀预期贡献
    us10_now = us10.get(dates[-1])
    be_now = (us10_now - tv) if (us10_now is not None and tv is not None) else None

    # 中国实际利率：10Y 名义 − CPI 同比（月度）
    rp = [(m, cn10m[m] - cncpi[m]) for m in sorted(set(cn10m) & set(cncpi)) if cn10m[m] is not None and cncpi[m] is not None]
    cn_real = {"v": rp[-1][1] if rp else None, "asof": rp[-1][0] if rp else None,
               "d3m": (rp[-1][1] - rp[-4][1]) if len(rp) >= 4 else None}

    # 分位口径与全天候页统一：近 756 个观测（约 3 年），不用全样本，
    # 否则同一 TIPS 读数在两页分别显示 99 与 98.3，团队无法对齐。
    tips_recent = [v for _, v in sorted(tips.items())[-756:] if v is not None]
    return {
        "ok": True,
        "tips": {"v": tv, "asof": dates[-1], "d3m": dxx(i3), "d12m": dxx(i12),
                 "pct": pct_rank(tips_recent, tv),
                 "min": min(tips_recent), "max": max(tips_recent),
                 "series": [(d, tips[d]) for d in dates[-400:] if d in tips]},
        "nominal": {"us10": us10_now, "be": be_now},
        "cn_real": cn_real,
        "legs": [{"key": k, "name": n, "note": note,
                  "beta": (leg_now[k]["beta"] or {}).get("b"),
                  "bt": (leg_now[k]["beta"] or {}).get("t"),
                  "br2": (leg_now[k]["beta"] or {}).get("r2"),
                  "bn": (leg_now[k]["beta"] or {}).get("n"),
                  "bspan": ({ "from": leg_now[k]["beta"].get("from"), "to": leg_now[k]["beta"].get("to")}
                            if leg_now[k]["beta"] else None),
                  "r3m": leg_now[k]["r3m"], "r12m": leg_now[k]["r12m"]}
                 for k, n, _, note in LEGS],
        "matrix": matrix, "cur": cur_key, "baseline": baseline,
        "n": n_win, "win": W, "thr": RR_THR, "rate_thr": RATE_THR, "dur": BOND_DUR,
        "span": {"from": dates[0], "to": dates[-1], "n": len(dates)},
        "span_all": {"from": dates_all[0], "to": dates_all[-1], "n": len(dates_all)},
        "proxyFallback": fallback,
    }


# ---------------------------------------------------------------- 渲染
def esc(s): return str(s).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")

def spark(pts, w, h, color, zero=False, thr=None, thr_color="#f59e0b"):
    vals = [v for _, v in pts if v is not None]
    if len(vals) < 2: return ""
    lo, hi = min(vals), max(vals)
    if zero:
        lo, hi = min(lo, 0.0), max(hi, 0.0)
    if thr is not None:
        lo, hi = min(lo, thr), max(hi, thr)
    rng = (hi - lo) or 1.0
    pad = 6
    n = len(pts)
    def X(i): return pad + (w - 2 * pad) * i / max(1, n - 1)
    def Y(v): return h - pad - (h - 2 * pad) * (v - lo) / rng
    path = " ".join(f"{X(i):.1f},{Y(v):.1f}" for i, (_, v) in enumerate(pts) if v is not None)
    parts = [f'<svg viewBox="0 0 {w} {h}" width="100%" preserveAspectRatio="none" style="display:block">']
    if zero and lo <= 0 <= hi:
        y0 = Y(0)
        parts.append(f'<line x1="{pad}" y1="{y0:.1f}" x2="{w-pad}" y2="{y0:.1f}" stroke="#c9ced6" stroke-width="1" stroke-dasharray="3 3"/>')
    if thr is not None and lo <= thr <= hi:
        yt = Y(thr)
        parts.append(f'<line x1="{pad}" y1="{yt:.1f}" x2="{w-pad}" y2="{yt:.1f}" stroke="{thr_color}" stroke-width="1" stroke-dasharray="4 3" opacity="0.8"/>')
    parts.append(f'<polyline points="{path}" fill="none" stroke="{color}" stroke-width="1.8" stroke-linejoin="round" stroke-linecap="round"/>')
    lx, ly = X(n - 1), Y(pts[-1][1])
    parts.append(f'<circle cx="{lx:.1f}" cy="{ly:.1f}" r="2.6" fill="{color}"/>')
    parts.append("</svg>")
    return "".join(parts)

def gauge(D):
    w, h = 620, 46
    d = 0 if D is None else max(0, min(100, D))
    x = 20 + (w - 40) * d / 100
    segs = [(20, 20 + (w - 40) * D_SYNC_MAX / 100, "#4361ee", "同步区"),
            (20 + (w - 40) * D_SYNC_MAX / 100, 20 + (w - 40) * D_DIVERGE_MIN / 100, "#9ca3af", "过渡"),
            (20 + (w - 40) * D_DIVERGE_MIN / 100, w - 20, "#f59e0b", "分化区")]
    p = [f'<svg viewBox="0 0 {w} {h}" width="100%" style="display:block">']
    for a, b, c, _ in segs:
        p.append(f'<rect x="{a:.1f}" y="18" width="{max(0,b-a):.1f}" height="10" rx="5" fill="{c}" opacity="0.28"/>')
    p.append(f'<line x1="{x:.1f}" y1="10" x2="{x:.1f}" y2="36" stroke="#1a1d29" stroke-width="2"/>')
    p.append(f'<circle cx="{x:.1f}" cy="23" r="4.5" fill="#1a1d29"/>')
    for a, b, c, lab in segs:
        p.append(f'<text x="{(a+b)/2:.1f}" y="44" font-size="11" text-anchor="middle" fill="#6b7280">{lab}</text>')
    p.append("</svg>")
    return "".join(p)


REGIME = {
    "divergent":   ("分化区", "#f59e0b", "两国处于不同周期，对冲结构仍在生效"),
    "mixed":       ("过渡区", "#9ca3af", "部分维度分化、部分收敛，方向未定"),
    "synced":      ("同步区", "#4361ee", "两国周期方向一致，四象限正在被压缩"),
}

POL_LABEL = {
    "sync_tight":  ("同步紧缩", "#ef4444", "两国同时在收紧 —— 全天候最差情形"),
    "sync_easy":   ("同步宽松", "#2a9d8f", "两国同时在放宽 —— 全天候最好情形"),
    "divergent":   ("政策反向", "#f59e0b", "一国收一国放 —— 分化的核心来源"),
    "one_side":    ("单向移动", "#6b7280", "一国在动、一国按住不动"),
    "both_hold":   ("双双按住", "#6b7280", "两国政策均未变动"),
    "na":          ("数据不足", "#9ca3af", "—"),
}


def state_log_table(log, cap=12):
    """状态切换日志表格（倒序，最近 cap 条）。两页共用结构，样式类各自兼容。"""
    if not isinstance(log, dict):
        return '<div class="note">状态日志尚未生成。</div>'
    ev = sorted(log.get("events") or [], key=lambda e: str(e.get("date", "")), reverse=True)[:cap]
    if not ev:
        return '<div class="note">暂无状态变档记录。</div>'
    rows = ""
    for e in ev:
        frm, to = esc(e.get("from", "—")), esc(e.get("to", "—"))
        rows += (f"<tr><td>{esc(e.get('date', '—'))}</td><td>{esc(e.get('dim', '—'))}</td>"
                 f"<td><span class=dim>{frm}</span> → <b>{to}</b></td>"
                 f"<td class=dim>{esc(e.get('detail', ''))}</td></tr>")
    return ('<table><thead><tr><th>日期</th><th>维度</th><th>切换</th><th>依据</th></tr></thead>'
            f'<tbody>{rows}</tbody></table>')


def build_html(S, state_log=None):
    C, D = S["components"], S["D"]
    regime = "divergent" if (D or 0) > D_DIVERGE_MIN else ("synced" if (D or 0) < D_SYNC_MAX else "mixed")
    rname, rcolor, rdesc = REGIME[regime]

    d3s = [C[k]["d3"] for k in C if C[k]["d3"] is not None]
    trend = "扩大" if d3s and sum(d3s) > 0 else ("收敛" if d3s and sum(d3s) < 0 else "持平")

    pol = S["policy"]; pname, pcolor, pdesc = POL_LABEL.get(pol["state"], POL_LABEL["na"])
    if pol["state"] == "one_side":
        af, ac = pol["d_ffr"], pol["d_lpr"]
        if af is not None and abs(af) >= 0.125:
            pname = "单向 —— 美国偏" + ("紧" if af > 0 else "松")
        elif ac is not None:
            pname = "单向 —— 中国偏" + ("紧" if ac > 0 else "松")
        pdesc = "一国在动、一国按住不动。方向不对称本身就是分化的一种形态"
    fxp = S["fx"]; corr = S["corr"]

    def fmt(v, nd=1, suffix="", dash="—"):
        if v is None: return dash
        return f"{v:,.{nd}f}{suffix}"

    def signed(v, nd=1, suffix=""):
        if v is None: return "—"
        if abs(v) < 0.5 * 10 ** (-nd): return f"{0:.{nd}f}{suffix}"
        return f"{v:+.{nd}f}{suffix}"

    def arrow(v, good_when_negative=False):
        if v is None: return '<span class="neu">—</span>'
        if abs(v) < 0.05: return f'<span class="neu">{v:.1f}</span>'
        up = v > 0
        cls = "up" if up else "down"
        mark = "↑" if up else "↓"
        return f'<span class="{cls}">{mark} {abs(v):.1f}</span>'

    cards = []
    for key, label, defn, unit, nd in (
            ("spread", "10Y 利差", "美国 10Y − 中国 10Y", "bp", 1),
            ("growth", "增长差", "美国 ISM − 中国 PMI", "pts", 1),
            ("infl", "通胀差", "美国核心 PCE − 中国 CPI", "pp", 2)):
        c = C[key]
        pct = c["pct"]
        bar_w = 0 if pct is None else max(0, min(100, pct))
        sample_note = f'样本 n={c["n"]}' + ("　⚠ 样本偏短" if c["n"] < 36 else "")
        cards.append(f"""
        <div class="card comp">
          <div class="comp-head"><span class="comp-name">{label}</span><span class="comp-def">{defn}</span></div>
          <div class="comp-val">{fmt(c['v'], nd)}<span class="unit">{unit}</span></div>
          <div class="comp-sub">3 个月变化 {arrow(c['d3'])}　|　历史中位 {fmt(c['med'], nd)}</div>
          <div class="bar"><i style="width:{bar_w:.1f}%"></i></div>
          <div class="comp-foot"><span>绝对水平历史分位 <b>{'—' if pct is None else f'{pct:.0f}'}</b></span><span class="dim">{sample_note}</span></div>
        </div>""")

    fx_cls = "neg" if (fxp["d3m"] is not None and fxp["d3m"] < -FX_WARN) else ""
    fx_note = "人民币升值 → 沪金/纳指折算回本币缩水" if (fxp["d3m"] or 0) < 0 else "人民币贬值 → 沪金/纳指被动增厚"

    corr_v = corr["last"]
    if corr_v is None: corr_tag, corr_color = "—", "#9ca3af"
    elif corr_v > CORR_PINCH: corr_tag, corr_color = "已明显压缩", "#ef4444"
    elif corr_v > CORR_WARN: corr_tag, corr_color = "开始压缩", "#f59e0b"
    else: corr_tag, corr_color = "尚未压缩", "#2a9d8f"

    corr_svg = spark([(d, v) for d, v in corr["series"]], 560, 100, "#4361ee", zero=True, thr=CORR_WARN)
    spread_svg = spark([(m, v) for m, v in C["spread"]["hist"]], 560, 100, "#f59e0b", zero=True)

    a = S["as_of"]
    def chip(label, val, warn=False):
        return f'<span class="chip{" warn" if warn else ""}">{esc(label)} <b>{esc(val or "—")}</b></span>'

    rr0 = S.get("rr") or {}
    tips_chip = chip("10Y TIPS", (fmt(rr0["tips"]["v"], 2, "%") if rr0.get("ok") else "—"))
    chips = "".join([
        chip("中国 10Y", a["cn10"]), chip("美国 10Y", a["us10"]),
        tips_chip,
        chip("ISM", a["pmi"]), chip("中国 PMI", a["cnpmi"]),
        chip("核心 PCE", a["core_pce"]), chip("中国 CPI", a["cn_cpi"]),
        chip("LPR", a["lpr"]), chip("中间价", a["fx"]), chip("股债相关", a["corr"]),
    ])

    # 规则映射表：regime × 政策方向 → 对全天候的含义
    meaning = [
        ("同步宽松", "两国同时放松流动性", "所有资产同向上涨，杠杆放大收益", "最好", "#2a9d8f"),
        ("政策反向", "一国收、一国放", "对冲真实生效，可同时持有两个互斥叙事", "好", "#2a9d8f"),
        ("双双按住", "政策均未变动", "组合靠 carry，波动由市场自己决定", "中性", "#6b7280"),
        ("同步紧缩", "两国同时收紧", "四格同时失效，相关性向 1 靠近", "最差", "#ef4444"),
    ]
    mrows = "".join(
        f'<tr><td><span class="dot" style="background:{c}"></span>{esc(n)}</td>'
        f'<td>{esc(d)}</td><td>{esc(e)}</td><td style="color:{c};font-weight:600">{esc(g)}</td></tr>'
        for n, d, e, g, c in meaning)

    # ---------- 实际利率传导区块 ----------
    rr = S.get("rr") or {}
    if not rr.get("ok"):
        rr_block = ('<div class="card"><h2>全球实际利率 → 资产腿传导</h2>'
                    '<div class="warnbox">本次未取到 10Y TIPS 或资产腿行情（数据源不可达），本区块跳过，'
                    '其余指标不受影响；下一次自动更新会重试。</div></div>')
    else:
        t, nm, cr = rr["tips"], rr["nominal"], rr["cn_real"]
        rr_spark = spark([(d, v) for d, v in t["series"]], 560, 90, "#4361ee")

        kv = [
            ("3 个月变动", signed(t["d3m"], 1, " bp")),
            ("12 个月变动", signed(t["d12m"], 1, " bp")),
            ("近3年分位（756观测）", "—" if t["pct"] is None else "%.0f" % t["pct"]),
            ("近3年区间", fmt(t["min"], 2, "%") + " ~ " + fmt(t["max"], 2, "%")),
            ("名义 10Y / 隐含通胀", fmt(nm["us10"], 2, "%") + " / " + fmt(nm["be"], 2, "%")),
            ("中国实际利率（10Y − CPI）",
             fmt(cr["v"], 2, "%") + ("（" + cr["asof"] + "）" if cr["asof"] else "")),
        ]
        kv_html = "".join('<div class="k">' + k + '</div><div class="v">' + v + "</div>" for k, v in kv)

        leg_rows = ""
        for L in rr["legs"]:
            b = L["beta"]
            bcls = "up" if (b is not None and b > 0) else ("down" if b is not None else "neu")
            tv_ = L.get("bt")
            sig = (tv_ is not None and abs(tv_) >= 1.96)
            leg_rows += ("<tr><td><b>" + L["name"] + '</b><span class="dim">　' + L["note"] + "</span></td>"
                         + '<td class="' + bcls + ' num">' + signed(b, 2, "%") + "</td>"
                         + '<td class="num' + (" dim" if (tv_ is None or not sig) else "") + '">'
                         + (signed(tv_, 2, "") if tv_ is not None else "—")
                         + ("" if (tv_ is None or sig) else '<span class="dim"> 不显著</span>') + "</td>"
                         + '<td class="num dim">' + (str(L["bn"]) if L.get("bn") else "—") + "</td>"
                         + '<td class="num">' + signed(L["r3m"], 1, "%") + "</td>"
                         + '<td class="num">' + signed(L["r12m"], 1, "%") + "</td></tr>")

        # 与全天候六资产同名同序：中国权益 / 利率债 / 商品 / CTA / 海外权益 / 黄金
        LK = [("cn_equity", "中国权益"), ("cn_rates", "利率债"), ("commodity", "商品"),
              ("cta", "CTA"), ("us_equity", "海外权益"), ("gold", "黄金")]
        mrows2 = ""
        cur_label = "当前不落在四格内（实际利率变动未过阈值，或中美均按住）"
        for M in rr["matrix"]:
            iscur = (M["key"] == rr["cur"])
            if iscur:
                cur_label = M["label"] + "（当前）"
            name_html = ("<b>" + M["label"] + "</b>") if iscur else M["label"]
            cells = ""
            for k, _ in LK:
                v = M["excess"].get(k)
                cls = "up" if (v is not None and v > 0) else ("down" if v is not None else "neu")
                cells += '<td class="' + cls + '">' + signed(v, 2, "") + "</td>"
            mrows2 += ("<tr" + (' class="rowcur"' if iscur else "") + "><td>" + name_html
                       + '</td><td class="dim">' + str(M["n"]) + "</td>" + cells + "</tr>")

        base_vals = "　".join(nm2 + " " + signed(rr["baseline"].get(k), 2, "%") for k, nm2 in LK)

        fb = rr.get("proxyFallback") or {}
        fb_html = ('<div class="warnbox">部分真实腿本次未取到，已用代理回退并在明细中标注：'
                   + '；'.join(esc(k) + " ← " + esc(v) for k, v in fb.items()) + '。</div>') if fb else ''
        rr_block = (TEMPLATE_RR
                    .replace("{{RR_FALLBACK}}", fb_html)
                    .replace("{{RR_V}}", fmt(t["v"], 2, "%"))
                    .replace("{{RR_ASOF}}", esc(t["asof"]))
                    .replace("{{RR_KV}}", kv_html)
                    .replace("{{RR_SPARK}}", rr_spark)
                    .replace("{{RR_LEGROWS}}", leg_rows)
                    .replace("{{RR_MROWS}}", mrows2)
                    .replace("{{RR_CUR}}", esc(cur_label))
                    .replace("{{RR_BASE}}", base_vals)
                    .replace("{{RR_N}}", str(rr["n"]))
                    .replace("{{RR_SPAN_N}}", str(rr.get("span", {}).get("n", "—")))
                    .replace("{{RR_SPAN}}", (rr.get("span", {}).get("from", "—") + " ~ "
                                             + rr.get("span", {}).get("to", "—")))
                    .replace("{{RR_SPAN_ALL}}", (rr.get("span_all", {}).get("from", "—") + " ~ "
                                                 + rr.get("span_all", {}).get("to", "—")
                                                 + "（" + str(rr.get("span_all", {}).get("n", "—")) + " 个交易日）"))
                    .replace("{{RR_WIN}}", str(rr["win"]))
                    .replace("{{RR_THR}}", fmt(rr["thr"], 0))
                    .replace("{{RR_DUR}}", fmt(rr["dur"], 0)))

    html = TEMPLATE
    rep = {
        "{{R_NAME}}": rname, "{{R_COLOR}}": rcolor, "{{R_DESC}}": rdesc,
        "{{D_VAL}}": "—" if D is None else f"{D:.0f}",
        "{{TREND}}": trend,
        "{{GAUGE}}": gauge(D),
        "{{CARDS}}": "".join(cards),
        "{{POL_NAME}}": pname, "{{POL_COLOR}}": pcolor, "{{POL_DESC}}": pdesc,
        "{{FFR}}": fmt(pol["ffr"], 2, "%"), "{{FFR_BASE}}": fmt(pol["ffr_base"], 2, "%"),
        "{{D_FFR}}": signed(pol["d_ffr"], 2, " pp"), "{{LPR}}": fmt(pol["lpr"], 2, "%"),
        "{{LPR_BASE}}": fmt(pol["lpr_base"], 2, "%"), "{{D_LPR}}": signed(pol["d_lpr"], 2, " pp"),
        "{{FX_LAST}}": fmt(fxp["last"], 4), "{{FX_D3M}}": signed(fxp["d3m"], 2, "%"),
        "{{FX_D12M}}": signed(fxp["d12m"], 2, "%"), "{{FX_VOL}}": fmt(fxp["vol60"], 2, "%"),
        "{{FX_CLS}}": fx_cls, "{{FX_NOTE}}": fx_note,
        "{{CORR}}": signed(corr_v, 3), "{{CORR_6M}}": signed(corr["d6m"], 3),
        "{{CORR_MAX}}": signed(corr["max"], 2), "{{CORR_MIN}}": signed(corr["min"], 2),
        "{{CORR_TAG}}": corr_tag, "{{CORR_COLOR}}": corr_color,
        "{{CORR_SVG}}": corr_svg, "{{SPREAD_SVG}}": spread_svg,
        "{{RR_BLOCK}}": rr_block,
        "{{RR_DUR}}": fmt((S.get("rr") or {}).get("dur", 8), 0),
        "{{CHIPS}}": chips, "{{MROWS}}": mrows,
        "{{GEN}}": S["generated_at"],
        "{{ASOF_CORR}}": a["corr"] or "—", "{{ASOF_FX}}": a["fx"] or "—",
        "{{D_SYNC_MAX}}": f"{D_SYNC_MAX:.0f}", "{{D_DIVERGE_MIN}}": f"{D_DIVERGE_MIN:.0f}",
        "{{CORR_WARN}}": f"{CORR_WARN:.2f}", "{{CORR_PINCH}}": f"{CORR_PINCH:.2f}",
        "{{FX_WARN}}": f"{FX_WARN:.0f}",
        "{{SRC_CN10}}": esc(S["src"].get("cn10", "")),
        "{{SRC_FX}}": esc(S["src"].get("fx", "")),
        "{{SRC_PMI}}": esc(S["src"].get("cn_pmi", "")),
        "{{SRC_LPR}}": esc(S["src"].get("lpr", "")),
        "{{SRC_LEGS}}": esc(S["src"].get("legs", "")),
        "{{SRC_US}}": esc(S["src"].get("us", "")),
        "{{SPREAD_N}}": str(C["spread"]["n"]), "{{GROWTH_N}}": str(C["growth"]["n"]),
        "{{INFL_N}}": str(C["infl"]["n"]),
        "{{STATELOG}}": state_log_table(state_log),
        "{{STATELOG_FILE}}": STATE_LOG_FILE,
    }
    for k, v in rep.items():
        html = html.replace(k, v)
    return html


TEMPLATE = """<!DOCTYPE html>
<html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>中美周期同步 / 分化监控</title>
<style>
*{margin:0;padding:0;box-sizing:border-box}
body{font-family:-apple-system,BlinkMacSystemFont,"Segoe UI","PingFang SC","Microsoft YaHei",sans-serif;
     background:#f0f2f5;color:#1a1d29;line-height:1.6;font-size:14px}
.wrap{max-width:1080px;margin:0 auto;padding:28px 20px 60px}
.hd{display:flex;justify-content:space-between;align-items:flex-end;gap:16px;flex-wrap:wrap;margin-bottom:6px}
h1{font-size:21px;font-weight:600;letter-spacing:.2px}
.sub{color:#6b7280;font-size:13px}
.chips{display:flex;flex-wrap:wrap;gap:6px;margin:12px 0 18px}
.chip{background:#fff;border:1px solid #e5e7eb;border-radius:6px;padding:3px 8px;font-size:11px;color:#6b7280}
.chip b{color:#1a1d29;font-weight:500;margin-left:3px}
.card{background:#fff;border-radius:12px;padding:20px 22px;border:1px solid #f0f0f0;margin-bottom:14px}
.grid3{display:grid;grid-template-columns:repeat(3,1fr);gap:14px;margin-bottom:14px}
.grid2{display:grid;grid-template-columns:1fr 1fr;gap:14px;margin-bottom:14px}
@media(max-width:820px){.grid3,.grid2{grid-template-columns:1fr}}
.hero{display:flex;gap:28px;align-items:center;flex-wrap:wrap}
.hero-l{flex:1;min-width:260px}
.badge{display:inline-block;font-size:13px;font-weight:600;padding:3px 12px;border-radius:20px;
       color:#fff;letter-spacing:.5px}
.hero-h{font-size:15px;margin:12px 0 4px;font-weight:500}
.hero-s{color:#6b7280;font-size:13px}
.hero-r{text-align:center;min-width:130px}
.big{font-size:46px;font-weight:600;line-height:1;letter-spacing:-1px}
.big small{font-size:14px;color:#9ca3af;font-weight:400;margin-left:4px}
.hero-r .cap{color:#9ca3af;font-size:11px;margin-top:6px}
.comp-head{display:flex;justify-content:space-between;align-items:baseline;gap:8px}
.comp-name{font-size:13px;font-weight:600}
.comp-def{font-size:11px;color:#9ca3af}
.comp-val{font-size:30px;font-weight:600;letter-spacing:-.5px;margin-top:8px}
.comp-val .unit{font-size:12px;color:#9ca3af;font-weight:400;margin-left:4px}
.comp-sub{font-size:12px;color:#6b7280;margin-top:2px}
.bar{height:5px;background:#eef0f4;border-radius:3px;margin:12px 0 8px;overflow:hidden}
.bar i{display:block;height:100%;background:#4361ee;border-radius:3px}
.comp-foot{display:flex;justify-content:space-between;font-size:11px;color:#6b7280;gap:8px}
.comp-foot b{color:#1a1d29}
.dim{color:#9ca3af}
.up{color:#e63946;font-weight:600}
.down{color:#2a9d8f;font-weight:600}
.neu{color:#9ca3af}
h2{font-size:14px;font-weight:600;margin-bottom:12px;display:flex;align-items:center;gap:8px}
h2::before{content:"";width:3px;height:13px;background:#4361ee;border-radius:2px}
table{width:100%;border-collapse:collapse;font-size:12.5px}
th{text-align:left;color:#9ca3af;font-weight:500;font-size:11px;padding:6px 8px;border-bottom:1px solid #eef0f4}
td.num,th.num{text-align:right;font-variant-numeric:tabular-nums}
td{padding:8px;border-bottom:1px solid #f5f7fa;vertical-align:top}
tr:last-child td{border-bottom:none}
.dot{display:inline-block;width:7px;height:7px;border-radius:50%;margin-right:7px;vertical-align:middle}
.kv{display:grid;grid-template-columns:auto 1fr;gap:8px 14px;font-size:12.5px;margin-top:4px}
.kv .k{color:#6b7280}
.kv .v{text-align:right;font-variant-numeric:tabular-nums;font-weight:500}
.corr-top{display:flex;gap:34px;align-items:flex-start;flex-wrap:wrap;margin-bottom:4px}
.corr-side{display:grid;grid-template-columns:auto auto;gap:7px 22px;font-size:12.5px}
.corr-side .k{color:#6b7280}
.corr-side .v{text-align:right;font-weight:500;font-variant-numeric:tabular-nums}
.note{font-size:11.5px;color:#6b7280;line-height:1.75}
.note b{color:#1a1d29}
.warnbox{background:#fff8e6;border:1px solid #fde68a;border-radius:8px;padding:12px 14px;font-size:12px;
         color:#7c5a10;line-height:1.7;margin-top:10px}
.neg{color:#e63946}
footer{margin-top:26px;padding-top:16px;border-top:1px solid #e5e7eb;color:#9ca3af;font-size:11px;line-height:1.8}
.sec-t{font-size:12px;color:#6b7280;margin:18px 0 6px;font-weight:500}
.rowcur{background:#f5f8ff}
tr.rowcur td{border-bottom-color:#e3ebfb}
</style></head><body><div class="wrap">

<div class="hd">
  <div>
    <h1>中美周期同步 / 分化监控</h1>
    <div class="sub">用利差、增长、通胀三个可验证维度衡量两国周期分离程度，并给出对全天候结构的含义</div>
  </div>
  <div class="sub">生成于 {{GEN}}</div>
</div>

<div class="chips">{{CHIPS}}</div>

<div class="card">
  <div class="hero">
    <div class="hero-l">
      <span class="badge" style="background:{{R_COLOR}}">{{R_NAME}} · {{TREND}}</span>
      <div class="hero-h">{{R_DESC}}</div>
      <div class="hero-s">分化度取三项「绝对水平历史分位」的等权平均；下方刻度为固定阈值，不是滚动判定。</div>
    </div>
    <div class="hero-r">
      <div class="big">{{D_VAL}}<small>/100</small></div>
      <div class="cap">分化度</div>
    </div>
  </div>
  <div style="margin-top:16px">{{GAUGE}}</div>
</div>

<div class="grid3">{{CARDS}}</div>

<div class="grid2">
  <div class="card">
    <h2>政策方向</h2>
    <div class="badge" style="background:{{POL_COLOR}};font-size:12px">{{POL_NAME}}</div>
    <div class="note" style="margin-top:8px">{{POL_DESC}}</div>
    <div class="kv" style="margin-top:12px">
      <div class="k">美联储有效利率（12 个月变化）</div><div class="v">{{FFR}}　<span class="neu">(前值 {{FFR_BASE}})</span>　{{D_FFR}}</div>
      <div class="k">中国 LPR 1Y（12 个月变化）</div><div class="v">{{LPR}}　<span class="neu">(前值 {{LPR_BASE}})</span>　{{D_LPR}}</div>
    </div>
    <div class="note" style="margin-top:10px">判定只看两个 12 个月变化的<b>符号</b>：同为正＝同步紧缩，同为负＝同步宽松，一正一负＝政策反向，绝对值均小于 12.5bp 记为双双按住。</div>
  </div>

  <div class="card">
    <h2>汇率通道</h2>
    <div class="kv">
      <div class="k">人民币中间价（最新）</div><div class="v">{{FX_LAST}}</div>
      <div class="k">3 个月变化</div><div class="v {{FX_CLS}}">{{FX_D3M}}</div>
      <div class="k">12 个月变化</div><div class="v">{{FX_D12M}}</div>
      <div class="k">60 日已实现波动（年化）</div><div class="v">{{FX_VOL}}</div>
    </div>
    <div class="note" style="margin-top:10px">{{FX_NOTE}}。3 个月升值超过 {{FX_WARN}}% 时，汇率从「分散来源」转为「隐性扣分项」，这是相关性被低估最常见的地方。<br>
    波动率一栏用的是<b>中间价</b>：管理浮动汇率下中间价日波动极小（现值约 0.5% 年化），<b>不可与 EURUSD 等自由浮动货币直接比较</b>，也不等于离岸即期波动。</div>
  </div>
</div>

<div class="card">
  <h2>股债相关性（60 日滚动，美股 10Y）</h2>
  <div class="corr-top">
    <div>
      <div class="big" style="font-size:34px">{{CORR}}</div>
      <div style="color:#9ca3af;font-size:11px;margin-top:4px">最新 {{ASOF_CORR}}</div>
    </div>
    <div class="corr-side">
      <div class="k">6 个月前</div><div class="v">{{CORR_6M}}</div>
      <div class="k">区间极值</div><div class="v">{{CORR_MIN}} ~ {{CORR_MAX}}</div>
      <div class="k">判定</div><div class="v" style="color:{{CORR_COLOR}}">{{CORR_TAG}}</div>
    </div>
  </div>
  <div style="margin-top:14px">{{CORR_SVG}}</div>
  <div class="note" style="margin-top:6px">虚线为 {{CORR_WARN}} 预警线。口径：标普 500 <b>日收益率</b> 与 10Y 美债<b>日变动</b>的 60 日相关系数——两个一次差分序列，避免趋势造成的伪相关。</div>
</div>

{{RR_BLOCK}}

<div class="card">
  <h2>10Y 利差历史（月度，bp）</h2>
  {{SPREAD_SVG}}
  <div class="note" style="margin-top:6px">美国 10Y 月均 减 中国 10Y 月均。n={{SPREAD_N}} 个月。利差越宽，两国货币政策立场差得越远。</div>
</div>

<div class="card">
  <h2>对全天候结构的含义（规则映射）</h2>
  <table>
    <thead><tr><th>情形</th><th>含义</th><th>组合层面发生什么</th><th>相对表现</th></tr></thead>
    <tbody>{{MROWS}}</tbody>
  </table>
  <div class="note" style="margin-top:12px">
  <b>为什么同步紧缩最差：</b>全天候是净多头加杠杆结构，不害怕共同因子存在，只害怕共同因子向下。共同因子向上时杠杆放大收益，向下时杠杆放大亏损，没有共同因子时靠各国利率 carry 稳定获利。<br>
  <b>为什么政策反向最好：</b>两国政策各自服务本国问题，组合得以同时持有多头与空头两个互斥叙事，而不必选边——这是这类结构唯一的 alpha 来源。
  </div>
</div>

<div class="card">
  <h2>状态切换日志 · 观察沉淀</h2>
  <div class="note" style="margin-bottom:8px">只记录状态<b>变档</b>的日期（象限落点 / 分化度区间 / 政策方向 / 相关性档位），不记每日数值；同状态重复运行不追加。最近 12 条，完整日志见 scripts/{{STATELOG_FILE}}。</div>
  {{STATELOG}}
</div>

<div class="card">
  <h2>口径、阈值与已知偏差</h2>
  <div class="note">
  <b>分化度</b> = 三项「绝对水平历史分位」的等权平均，非加权、非模型拟合。分位 < {{D_SYNC_MAX}} 判同步区，> {{D_DIVERGE_MIN}} 判分化区，之间为过渡区。<br>
  <b>样本量</b>：利差 n={{SPREAD_N}}（2021-07 起）、增长差 n={{GROWTH_N}}、通胀差 n={{INFL_N}}。后两项受美国 ISM 与核心 PCE 在本地缓存中的长度限制，样本偏短，解释时应降权。<br>
  <b>利差项的结构性偏差</b>：中国利率长期低于美国，利差恒为正，因此该项的「绝对水平分位」长期偏高，属结构性而非异常。看该项时请优先读<b>水平与 3 个月变化</b>，而不是分位。<br>
  <b>数据源</b>：{{SRC_CN10}}；{{SRC_PMI}}；{{SRC_LPR}}；{{SRC_FX}}；{{SRC_LEGS}}；美国侧 {{SRC_US}}。<br>
  <b>实际利率传导</b>：实际利率取 10Y TIPS（真实收益率，非名义减 CPI 估算）；敏感度为「实际利率 20 日变动 vs 各腿 20 日收益」的全样本 OLS 斜率；利率债腿按久期 {{RR_DUR}} 把收益率变动折成价格收益，属假设值。矩阵用同口径，六条资产腿与全天候板块同名同序（商品=铜、CTA=标普500 为代理），样本期见传导卡片标注。<br>
  <b>分位口径</b>：实际利率分位取近 756 个观测（约 3 年），与全天候页一致；敏感度/情形矩阵用传导卡片标注的较长样本，两者窗口不同属刻意区分。
  </div>
  <div class="warnbox">
  <b>一处口径更正。</b>此前书面稿引用「2026 年 9 月股债 60 日相关性 +0.48，为 1997 年以来最高」。用<b>收益口径</b>复算，2026-09 读数为 −0.30；+0.48 量级只有在「标普水平 vs 收益率水平」的<b>水平对水平</b>算法下才出现（该算法对两条趋势序列会产生伪相关，不能作为风险指标）。<br>
  <b>但结论方向不变、幅度更大</b>：收益口径下 2026-06 为 −0.70，最新转正，半年摆动约 0.99，比原文所述更剧烈。它意味着四象限被压缩的时点比原先判断的<b>更晚</b>（11 月底才发生），而不是更早。
  </div>
</div>

<footer>
数据每日由 us-macro-observer 流水线自动刷新。所有数值均可回溯到原始发布源；分位与相关性为本站计算，方法见上。<br>
本页为研究工具，不构成投资建议。
</footer>
</div></body></html>
"""


TEMPLATE_RR = """
<div class="card">
  <h2>全球实际利率 → 资产腿传导</h2>
  {{RR_FALLBACK}}
  <div class="hero" style="gap:24px">
    <div style="min-width:140px">
      <div class="big" style="font-size:34px">{{RR_V}}</div>
      <div class="cap" style="color:#9ca3af;font-size:11px">10Y TIPS 实际利率 · {{RR_ASOF}}</div>
    </div>
    <div style="flex:1;min-width:260px">
      <div class="kv">{{RR_KV}}</div>
    </div>
  </div>
  <div style="margin-top:14px">{{RR_SPARK}}</div>
  <div class="sec-t">各腿对实际利率的敏感度（OLS 斜率：实际利率每变动 100bp 对应的腿收益）</div>
  <table>
    <thead><tr><th>资产腿</th><th class="num">敏感度（每 100bp）</th><th class="num">t 值</th><th class="num">样本 n</th><th class="num">近 3 个月</th><th class="num">近 12 个月</th></tr></thead>
    <tbody>{{RR_LEGROWS}}</tbody>
  </table>
  <div class="note" style="margin-top:10px">
    敏感度为负＝实际利率上行时该腿受损，为正＝受益。它衡量的是<b>统计关联，不是因果通道</b>——利率债那一行接近零，恰恰说明它的定价锚在国内政策，而不在美元实际利率。<b>敏感度绝对值越大，这条腿越像一笔「美元实际利率的空头」。</b><br>
    <b>怎么算：</b>取 20 个交易日窗口，<b>横轴</b>=10Y TIPS 实际利率的 20 日变动（bp），<b>纵轴</b>=该腿同窗口收益（%），全样本最小二乘回归（含截距）取斜率，再×100 折算成「每 100bp」。
    t 值已用 <b>Newey-West 标准误</b>（滞后 {{RR_WIN}} 期）修正窗口重叠，标「不显著」表示 |t|&lt;2——即这条腿与实际利率的关系在统计上尚不能与被噪声区分。<br>
    <b>各腿样本不同：</b>除商品外的五条腿用 {{RR_SPAN_ALL}}；商品用铜代理，只有 {{RR_SPAN}}，故其 n 明显更小，参照时请降权。
  </div>
</div>

<div class="card">
  <h2>四种情形下的腿表现（同期 {{RR_WIN}} 日超额收益，%）</h2>
  <div class="badge" style="background:#4361ee;font-size:12px">{{RR_CUR}}</div>
  <table style="margin-top:12px">
    <thead><tr><th>情形</th><th>n</th><th>中国权益</th><th>利率债</th><th>商品</th><th>CTA</th><th>海外权益</th><th>黄金</th></tr></thead>
    <tbody>{{RR_MROWS}}</tbody>
  </table>
  <div class="note" style="margin-top:10px">
    <b>超额 = 该情形下的平均 {{RR_WIN}} 日收益 − 全样本平均。</b>全样本基准：{{RR_BASE}}。之所以要减基准，是因为样本期内资产普涨——不减会把趋势漂移读成传导效应。<br>
    <b>情形判定：</b>实际利率 {{RR_WIN}} 日变动超过 ±{{RR_THR}}bp 才计入上行/下行；中美 10Y 同向记为同步、反向记为分化；两国都不足 ±{{RR_THR}}bp 记为「双双按住」，不进矩阵。<br>
    <b>样本限制：</b>矩阵要求同一窗口里六条腿都可观测，故只能用 {{RR_SPAN_N}} 个共同交易日（{{RR_SPAN}}）——瓶颈是铜序列只有约 2 年，不是实际利率本身（TIPS 可回溯到 2022-10）。每个窗口的斜率见上表 t 值；各格为<b>重叠窗口</b>，有效独立样本约为 n/{{RR_WIN}}，单格结论不宜单独用来择时。利率债腿收益按久期 {{RR_DUR}} 折算，属假设值。<br>
    <b>资产腿与全天候板块同步：</b>中国权益=中证1000、利率债=中债10Y、海外权益=纳指、黄金=沪金ETF（真实日收盘）；商品=铜、CTA=标普500（趋势代理，与全天候页代理口径相同）。代理腿历史较短，故共同样本期较此前缩短，不把代理读数当真实产品收益。
  </div>
</div>
"""


# ---------------------------------------------------------------- 状态切换日志
# 把两页的"状态"按变档记下来, 沉淀为团队可回溯的观察资产。
# 只记状态切换(不记每日数值), 幂等: 同日同状态不重复追加。
STATE_LOG_FILE = "monitor_state_log.json"
STATE_LOG_CAP = 120
QUAD_LABEL = {
    "growth_up_infl_down": "增长高于预期 · 通胀低于预期",
    "growth_up_infl_up": "增长高于预期 · 通胀高于预期",
    "growth_down_infl_down": "增长低于预期 · 通胀低于预期",
    "growth_down_infl_up": "增长低于预期 · 通胀高于预期",
}


def _quad_id(growth_up, infl_up):
    return f"growth_{'up' if growth_up else 'down'}_infl_{'up' if infl_up else 'down'}"


def div_zone(D):
    if D is None: return "—"
    if D > D_DIVERGE_MIN: return "分化区"
    if D < D_SYNC_MAX: return "同步区"
    return "过渡区"


def corr_band(v):
    if v is None: return "—"
    if v > CORR_PINCH: return "已明显压缩"
    if v > CORR_WARN: return "开始压缩"
    return "尚未压缩"


def current_states(S):
    """当前 5 个状态维度 → (值, 触发依据)。与两页判定口径一致。"""
    r = S.get("raw") or {}
    pmi, cpi = num(r.get("pmi")), num(r.get("cn_cpi"))
    ism, pce = num(r.get("ism")), num(r.get("pce_yoy"))
    cnq = QUAD_LABEL.get(_quad_id(pmi is not None and pmi >= 50,
                                  cpi is not None and cpi >= 2.0), "—")
    usq = QUAD_LABEL.get(_quad_id(ism is not None and ism >= 50,
                                  pce is not None and pce >= 2.5), "—")
    pol = S.get("policy") or {}
    pname = POL_LABEL.get(pol.get("state"), POL_LABEL["na"])[0]
    cv = num((S.get("corr") or {}).get("last"))

    def n(v, nd=1, su=""):
        return "—" if v is None else f"{v:.{nd}f}{su}"

    def sg(v, nd=2, su=""):
        return "—" if v is None else f"{v:+.{nd}f}{su}"

    return {
        "CN 象限": (cnq, f"PMI {n(pmi)} / CPI {n(cpi)}"),
        "US 象限": (usq, f"ISM {n(ism)} / PCE {n(pce)}"),
        "分化度区间": (div_zone(S.get("D")), f"D={n(num(S.get('D')))}"),
        "政策方向": (pname, f"FFR {sg(num(pol.get('d_ffr')))}pp / LPR {sg(num(pol.get('d_lpr')))}pp"),
        "相关性档位": (corr_band(cv), f"corr {sg(cv,3)}"),
    }


def update_state_log(S):
    today = dt.date.today().isoformat()
    p = os.path.join(HERE, STATE_LOG_FILE)
    log = None
    try:
        with open(p, encoding="utf-8") as fh:
            log = json.load(fh)
    except Exception:
        pass
    if not isinstance(log, dict):
        log = {"meta": {"desc": "周期与资产监控的状态变档日志（append-only，仅记状态切换，不记每日数值）",
                        "since": today}, "events": [], "state": {}}
    cur = current_states(S)
    prev = log.get("state") or {}
    added = 0
    for dim, (val, detail) in cur.items():
        if prev.get(dim) != val:
            log["events"].append({"date": today, "dim": dim,
                                  "from": prev.get(dim) or "（起始）", "to": val,
                                  "detail": detail})
            added += 1
    log["state"] = {d: v for d, (v, _) in cur.items()}
    log["events"] = log["events"][-STATE_LOG_CAP:]
    with open(p, "w", encoding="utf-8") as fh:
        json.dump(log, fh, ensure_ascii=False, indent=1)
    return log, added


def main():
    print("· 抓取中国侧数据 ...")
    cn = fetch_cn()
    print("· 计算指标 ...")
    S = compute(cn)
    with open(os.path.join(HERE, "china_us_sync.json"), "w", encoding="utf-8") as f:
        json.dump(S, f, ensure_ascii=False, indent=1)
    state_log, added = update_state_log(S)
    html = build_html(S, state_log)
    with open(os.path.join(REPO, "china-us-sync.html"), "w", encoding="utf-8") as f:
        f.write(html)
    print(f"· 完成：D={S['D']:.1f}  利差={S['components']['spread']['v']:.0f}bp  "
          f"政策={S['policy']['state']}  股债相关={S['corr']['last']:+.3f}  "
          f"状态变档 +{added}")


if __name__ == "__main__":
    main()
