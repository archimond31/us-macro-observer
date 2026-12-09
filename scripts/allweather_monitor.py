#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
全天候资产监控
===============
以《前锋玉衡多资产量化中波1号_宣传版》披露的六类资产为基底，
对照公开数据监控：中美两侧定价锚、增长×通胀四象限、
收益来源（流动性方向 × 杠杆）。

数据源
  scripts/allweather_universe.json  策展：资产 / 锚映射 / 象限 / 收益来源
  scripts/china_us_sync.json        中国侧：PMI / CPI / LPR / 10Y / 汇率（每日 CI 生成）
  scripts/raw_series.json           美国侧历史序列（[date, value]）
  scripts/computed.json             末点 + stale/age（含 netliq）

输出
  scripts/allweather_monitor.json   机器可读快照
  allweather-monitor.html           自包含页面（无 JS / 无外部请求）

口径说明
  - 这是公开数据与宣传材料的对照监控，不是产品实际持仓/净值，不构成投资建议。
  - 锚的 dir=1 表示指标越高越支持该资产，dir=-1 表示越低越支持。
  - 分位为近 756 个同口径观测的百分位；样本不足时标 n 并降级为趋势判定。
  - 杠杆水位用 20 日实现波动的倒数作代理，不是产品真实杠杆。
"""

import json, os, math, datetime as dt, statistics as st

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)


def load(name, default=None):
    p = os.path.join(HERE, name)
    try:
        with open(p, encoding='utf-8') as f:
            return json.load(f)
    except Exception:
        return default


def num(x):
    try:
        v = float(x)
        return v if v == v and math.isfinite(v) else None
    except Exception:
        return None


def s_point(series):
    """([date, value], ...) -> (date, value)"""
    if not isinstance(series, list) or not series:
        return None, None
    last = series[-1]
    if isinstance(last, (list, tuple)) and len(last) >= 2:
        return str(last[0]), num(last[1])
    return None, None


def s_vals(series, n=756):
    out = []
    if not isinstance(series, list):
        return out
    for row in series[-n:]:
        if isinstance(row, (list, tuple)) and len(row) >= 2:
            v = num(row[1])
            if v is not None:
                out.append(v)
    return out


def pct_rank(vals, v):
    if not vals or v is None:
        return None
    return round(sum(1 for x in vals if x <= v) / len(vals) * 100, 1)


def chg(series, days):
    if not isinstance(series, list) or len(series) <= days:
        return None
    a, b = num(series[-1][1]), num(series[-1 - days][1])
    if a is None or b is None or b == 0:
        return None
    return round((a / b - 1) * 100, 2)


def vol20(series):
    vals = s_vals(series, 21)
    if len(vals) < 12:
        return None
    rets = []
    for i in range(1, len(vals)):
        if vals[i - 1] != 0:
            rets.append(math.log(vals[i] / vals[i - 1]))
    if len(rets) < 10:
        return None
    return st.pstdev(rets) * math.sqrt(252) * 100


def f(v, digits=2, suffix=''):
    x = num(v)
    if x is None:
        return '—'
    return f'{x:,.{digits}f}{suffix}'


def signed(v, digits=2, suffix='%'):
    x = num(v)
    if x is None:
        return '—'
    return f'{"+" if x > 0 else ""}{x:,.{digits}f}{suffix}'


# ---------------------------------------------------------------- 锚值解析
def resolve_anchor(a, sync, raw, computed):
    """返回 dict：value / date / pct / d20 / state / note"""
    key, src = a['key'], a.get('src')
    date, value = None, None
    hist = None
    d20 = None

    if src == 'sync':
        r, p, fx = sync.get('raw') or {}, sync.get('policy') or {}, sync.get('fx') or {}
        ao = sync.get('as_of') or {}
        # as_of 的 pmi/cnpmi 是历史别名（pmi 实为美国 ISM 日期），
        # 新文件带 ism/cn_pmi 明确键；pce_yoy 优先用 raw.pce_asof。
        table = {
            'pmi': (r.get('pmi'), ao.get('cn_pmi') or ao.get('cnpmi')),
            'cn_cpi': (r.get('cn_cpi'), ao.get('cn_cpi')),
            'cn10': (r.get('cn10'), ao.get('cn10')),
            'ism': (r.get('ism'), ao.get('ism') or ao.get('pmi')),
            'pce_yoy': (r.get('pce_yoy'), r.get('pce_asof') or ao.get('core_pce')),
            'us10': (r.get('us10'), ao.get('us10')),
            'lpr': (p.get('lpr'), ao.get('lpr')),
            'fx': (fx.get('last'), fx.get('asof')),
        }
        value, date = table.get(key, (None, None))
        d20 = p.get('d_lpr') if key == 'lpr' else None
    elif src == 'derived':
        r = sync.get('raw') or {}
        if key == 'cn_real':
            c10, cpi = num(r.get('cn10')), num(r.get('cn_cpi'))
            value = round(c10 - cpi, 2) if c10 is not None and cpi is not None else None
            date = (sync.get('as_of') or {}).get('cn10')
    elif src == 'series':
        s = raw.get(key)
        date, value = s_point(s)
        hist = s_vals(s)
        d20 = chg(s, 20)
        c = computed.get(key) if isinstance(computed, dict) else None
        if isinstance(c, dict) and c.get('value') is not None:
            value = num(c.get('value'))
            date = c.get('date') or date
    else:
        s = raw.get(key)
        date, value = s_point(s)
        hist = s_vals(s)
        d20 = chg(s, 20)

    v = num(value)
    pct = pct_rank(hist, v) if hist else None
    thresh = a.get('thresh')
    direction = a.get('dir', 1)
    state, basis = '中性', '样本不足'
    if v is not None and thresh is not None:
        support = (v >= thresh) if direction > 0 else (v <= thresh)
        state = '偏支持' if support else '偏压制'
        basis = '阈值'
    elif pct is not None:
        if direction > 0:
            state = '偏支持' if pct >= 60 else ('偏压制' if pct <= 40 else '中性')
        else:
            state = '偏支持' if pct <= 40 else ('偏压制' if pct >= 60 else '中性')
        basis = f'分位 n={len(hist)}'
    elif d20 is not None:
        support = (d20 > 0) if direction > 0 else (d20 < 0)
        state = '偏支持' if support else '偏压制'
        basis = '20日趋势'

    return {'key': key, 'label': a.get('label', key), 'value': v, 'date': date,
            'pct': pct, 'd20': d20, 'state': state, 'basis': basis,
            'note': a.get('note', ''), 'dir': direction}


# ---------------------------------------------------------------- 周期定位
def cycle_quadrant(sync):
    """优先读 sync.derived.quadrants（唯一计算源）；旧缓存回退本地判定。"""
    d = ((sync.get('derived') or {}).get('quadrants') or {})
    if all(d.get(k, {}).get('id') for k in ('CN', 'US')):
        return {k: {**d[k], 'inputs': d[k].get('inputs') or {}} for k in ('CN', 'US')}
    r = sync.get('raw') or {}
    pmi, cpi = num(r.get('pmi')), num(r.get('cn_cpi'))
    ism, pce = num(r.get('ism')), num(r.get('pce_yoy'))
    cn_g = 'up' if pmi is not None and pmi >= 50 else 'down'
    cn_i = 'up' if cpi is not None and cpi >= 2.0 else 'down'
    us_g = 'up' if ism is not None and ism >= 50 else 'down'
    us_i = 'up' if pce is not None and pce >= 2.5 else 'down'
    return {
        'CN': {'growth': cn_g, 'infl': cn_i, 'id': f'growth_{cn_g}_infl_{cn_i}',
               'inputs': {'pmi': pmi, 'cpi': cpi}, 'rule': 'PMI≥50 / CPI≥2%'},
        'US': {'growth': us_g, 'infl': us_i, 'id': f'growth_{us_g}_infl_{us_i}',
               'inputs': {'ism': ism, 'pce': pce}, 'rule': 'ISM≥50 / PCE≥2.5%'},
    }


def liquidity_state(sync, raw, computed):
    p = sync.get('policy') or {}
    d_ffr, d_lpr = num(p.get('d_ffr')), num(p.get('d_lpr'))
    net = None
    c = computed.get('netliq') if isinstance(computed, dict) else None
    if isinstance(c, dict):
        net = num(c.get('value'))
    net_s = raw.get('netliq') if isinstance(raw, dict) else None
    d_net = chg(net_s, 20) if net_s else None

    def side(d, netchg):
        score = 0
        if d is not None:
            score += 1 if d < -0.05 else (-1 if d > 0.05 else 0)
        if netchg is not None:
            score += 1 if netchg > 1.0 else (-1 if netchg < -1.0 else 0)
        return '宽松' if score > 0 else ('收紧' if score < 0 else '中性')

    return {
        'US': {'value': d_ffr, 'basis': 'FFR 相对基线', 'state': side(d_ffr, None),
               'netliq': net, 'netliq_d20': d_net},
        'CN': {'value': d_lpr, 'basis': 'LPR 相对基线', 'state': side(d_lpr, None)},
    }


def interpretation_guard(raw, liquidity, sync):
    """象限之外的当期约束: 第二维流动性方向 + 实际利率分位 + 美元/信用边际。
    象限只判水平(ISM/PCE 是否越阈), 市场交易边际; 缺这一层会把「增长↑通胀↑」
    误读成股商必涨。全部现算落盘, 不写死方向。"""
    # 实际利率分位只读 sync 计算层；本地重算会与 sync 页产生两个口径（曾出现 99 / 98.3）。
    rr = ((sync.get('derived') or {}).get('realRate') or {})
    if rr.get('pct') is not None and rr.get('value') is not None:
        tips_d, tips_v, tips_pct = rr.get('date'), rr.get('value'), rr.get('pct')
        tips_basis = rr.get('basis') or '近 756 观测'
    else:
        tips = raw.get('tips10') if isinstance(raw, dict) else None
        tips_d, tips_v = s_point(tips)
        tips_pct = pct_rank(s_vals(tips, 756), tips_v)
        tips_basis = '近 756 观测（本地回退）'
    us, cn = liquidity['US'], liquidity['CN']
    return {
        'rule': '四象限判水平(越阈), 资产交易边际; 第二维与实际利率可否决第一维的方向直觉',
        'liquidity': {
            'US': {'state': us['state'], 'delta': us['value'], 'basis': us['basis']},
            'CN': {'state': cn['state'], 'delta': cn['value'], 'basis': cn['basis']},
        },
        'realRate': {'value': tips_v, 'pct': tips_pct, 'date': tips_d,
                     'label': '10Y TIPS 实际利率', 'basis': tips_basis},
        'dxyD20': chg(raw.get('dxy'), 20),
        'notes': [
            '象限标的是相对占优环境(非方向): 增长↑通胀↑ 只描述水平, 不代表股票/商品当期必涨',
            '市场交易边际与折现率: 实际利率处高位或流动性收紧时, 估值端先受压',
            'CTA 在四象限都可能占优, 风险在趋势是否被打断, 不按方向给结论',
        ],
    }


PROXY = {
    'cn_equity': 'spx', 'cn_rates': 'ief', 'commodity': 'copper',
    'cta': 'spx', 'us_equity': 'ndx', 'gold': 'gold',
}
# 呈现层标签：内部序列 key → 可读名，避免枚举/字典原样泄漏到页面
PROXY_LABEL = {
    'spx': '标普500', 'ief': '美债7-10Y ETF', 'copper': '铜',
    'ndx': '纳指100', 'gold': '黄金',
}


def proxy_desc(uni):
    name = {a['id']: a['name'] for a in uni['assets']}
    return '、'.join(
        f'{name.get(k, k)}代理 {PROXY_LABEL.get(v, v)}' for k, v in PROXY.items()
    )


# sync 侧资产腿已改为与全天候六资产同名同序，这里直接同名读取；
# 商品/CTA 无真实产品序列，走 PROXY 回退（与 sync 的铜/标普500 代理口径一致）。
SYNC_LEG = {
    'cn_equity': 'cn_equity', 'cn_rates': 'cn_rates',
    'us_equity': 'us_equity', 'gold': 'gold',
}


def asset_perf(sync, raw):
    """近 20 日实际收益：优先 sync 的真实腿，缺失时回退代理序列。
    与定价锚的「偏支持/偏压制」并排显示，供核对锚是否兑现。"""
    sr = sync.get('assetReturns') or {}
    out = {}
    for aid, proxy in PROXY.items():
        leg = SYNC_LEG.get(aid)
        row = sr.get(leg) if leg else None
        if isinstance(row, dict) and row.get('v') is not None:
            out[aid] = {'v': round(row['v'], 2), 'asof': row.get('asof'),
                        'src': row.get('src') or '真实腿', 'proxy': None}
            continue
        s = raw.get(proxy)
        out[aid] = {'v': chg(s, 20), 'asof': s_point(s)[0],
                    'src': f'{PROXY_LABEL.get(proxy, proxy)}（代理）', 'proxy': proxy}
    return out


DIVERS_KEYS = [('spx', '标普500'), ('ief', '美债7-10Y'), ('copper', '铜'),
               ('ndx', '纳指100'), ('gold', '黄金')]


def diversification(raw, window=60):
    """五条代理序列的分散化体检：两两相关性 + 同向下跌天数占比。
    共同交易日对齐；不是产品真实组合相关性，仅作框架外的风险信号。"""
    px = {}
    for k, _ in DIVERS_KEYS:
        px[k] = {str(r[0]): num(r[1]) for r in (raw.get(k) or [])
                 if isinstance(r, (list, tuple)) and len(r) >= 2 and num(r[1]) is not None}
    try:
        dates = sorted(set.intersection(*(set(v) for v in px.values())))
    except TypeError:
        dates = []
    if len(dates) < window + 1:
        return {'ok': False, 'reason': '共同交易日不足', 'n': len(dates)}
    ds = dates[-(window + 1):]
    rets = {k: [px[k][ds[i]] / px[k][ds[i - 1]] - 1 for i in range(1, len(ds))]
            for k, _ in DIVERS_KEYS}

    def corr(a, b):
        n = len(a)
        ma, mb = sum(a) / n, sum(b) / n
        cov = sum((x - ma) * (y - mb) for x, y in zip(a, b)) / n
        sa = math.sqrt(sum((x - ma) ** 2 for x in a) / n)
        sb = math.sqrt(sum((y - mb) ** 2 for y in b) / n)
        return round(cov / (sa * sb), 3) if sa * sb else None

    pairs = []
    for i in range(len(DIVERS_KEYS)):
        for j in range(i + 1, len(DIVERS_KEYS)):
            k1, n1 = DIVERS_KEYS[i]
            k2, n2 = DIVERS_KEYS[j]
            pairs.append({'a': n1, 'b': n2, 'corr': corr(rets[k1], rets[k2])})
    cs = [p['corr'] for p in pairs if p['corr'] is not None]
    avg = sum(cs) / len(cs) if cs else None
    n = len(rets[DIVERS_KEYS[0][0]])
    down = sum(1 for t in range(n) if all(rets[k][t] < 0 for k, _ in DIVERS_KEYS))
    ratio = round(down / n * 100, 1) if n else None
    if avg is not None and avg >= 0.6 and (ratio or 0) >= 20:
        state = '分散失效'
    elif (avg is not None and avg >= 0.4) or (ratio or 0) >= 12:
        state = '分散弱化'
    else:
        state = '分散有效'
    return {'ok': True, 'window': window, 'asof': ds[-1], 'pairs': pairs,
            'avgCorr': round(avg, 3) if avg is not None else None,
            'downDays': down, 'n': n, 'downRatio': ratio, 'state': state,
            'basis': '五条代理序列等权观察，按共同交易日对齐；非产品真实持仓相关性'}


def leverage_state(asset_id, raw):
    key = PROXY.get(asset_id)
    s = raw.get(key) if isinstance(raw, dict) else None
    v = vol20(s)
    hist = []
    if isinstance(s, list):
        for i in range(max(0, len(s) - 253), len(s) - 19):
            hist.append(vol20(s[:i + 1]))
    hist = [x for x in hist if x is not None]
    pct = pct_rank(hist, v) if v is not None and hist else None
    # 波动分位低 = 目标杠杆高（波动倒数分权）
    state = '加杠杆' if pct is not None and pct <= 40 else (
        '去杠杆' if pct is not None and pct >= 60 else '持平')
    return {'proxy': key, 'vol20': v, 'pct': pct, 'state': state,
            'note': '20日实现波动倒数代理，非产品真实杠杆'}


# ---------------------------------------------------------------- HTML
CSS = """
*{margin:0;padding:0;box-sizing:border-box}
body{font-family:-apple-system,BlinkMacSystemFont,"Segoe UI","PingFang SC","Microsoft YaHei",sans-serif;
background:#f0f2f5;color:#1a1d29;line-height:1.6;font-size:14px}
.wrap{max-width:1120px;margin:0 auto;padding:28px 20px 60px}
.hd{display:flex;justify-content:space-between;align-items:flex-end;gap:16px;flex-wrap:wrap}
h1{font-size:21px;font-weight:600;letter-spacing:.2px}
.sub{color:#6b7280;font-size:13px}
a{color:#4361ee;text-decoration:none}
.chips{display:flex;flex-wrap:wrap;gap:6px;margin:12px 0 18px}
.chip{background:#fff;border:1px solid #e5e7eb;border-radius:6px;padding:3px 8px;font-size:11px;color:#6b7280}
.chip b{color:#1a1d29;font-weight:500;margin-left:3px}
.card{background:#fff;border-radius:12px;padding:20px 22px;border:1px solid #f0f0f0;margin-bottom:14px}
.grid2{display:grid;grid-template-columns:1fr 1fr;gap:14px;margin-bottom:14px}
.grid3{display:grid;grid-template-columns:repeat(3,1fr);gap:14px;margin-bottom:14px}
@media(max-width:900px){.grid2,.grid3{grid-template-columns:1fr}}
h2{font-size:14px;font-weight:600;margin-bottom:12px;display:flex;align-items:center;gap:8px}
h2::before{content:"";width:3px;height:13px;background:#4361ee;border-radius:2px}
h3{font-size:13px;font-weight:600;margin-bottom:6px}
.note{font-size:11.5px;color:#6b7280;line-height:1.75}
.note b{color:#1a1d29}
.dim{color:#9ca3af}
.up{color:#e63946;font-weight:600}
.down{color:#2a9d8f;font-weight:600}
.neu{color:#9ca3af}
table{width:100%;border-collapse:collapse;font-size:12.5px}
th{text-align:left;color:#9ca3af;font-weight:500;font-size:11px;padding:6px 8px;border-bottom:1px solid #eef0f4}
td{padding:7px 8px;border-bottom:1px solid #f5f7fa;vertical-align:top}
tr:last-child td{border-bottom:none}
.quad{display:grid;grid-template-columns:1fr 1fr;gap:6px;margin-top:10px}
.q{border:1px solid #e5e7eb;border-radius:8px;padding:9px 10px;min-height:62px;background:#fafbfc}
.q.cur{background:#eef3ff;border-color:#4361ee}
.q .qt{font-size:11px;color:#6b7280}
.q .qa{font-size:12px;font-weight:600;margin-top:3px}
.q .qk{font-size:10.5px;color:#9ca3af;margin-top:2px}
.asset{border:1px solid #e5e7eb;border-radius:12px;padding:16px 18px;background:#fff}
.asset .ah{display:flex;justify-content:space-between;align-items:baseline;gap:10px;flex-wrap:wrap}
.asset .an{font-size:15px;font-weight:600}
.asset .au{font-size:11.5px;color:#9ca3af}
.pill{display:inline-block;font-size:10.5px;padding:2px 8px;border-radius:12px;background:#eef3ff;color:#4361ee}
.pill.warn{background:#fff4e5;color:#b45309}
.pill.ok{background:#e8f7f1;color:#0f766e}
.kv{display:grid;grid-template-columns:76px 1fr;gap:5px 12px;font-size:12px;margin-top:6px}
.kv .k{color:#6b7280}
.kv .v{text-align:right;font-variant-numeric:tabular-nums}
.anchors{margin-top:12px;border-top:1px solid #f0f0f0;padding-top:10px}
.side{font-size:11px;color:#9ca3af;letter-spacing:.4px;margin:6px 0 3px}
.mat{display:grid;grid-template-columns:1fr 1fr 1fr;gap:6px;margin-top:10px}
.m{border:1px solid #e5e7eb;border-radius:8px;padding:8px 9px;font-size:11.5px;background:#fafbfc}
.m.on{background:#eef3ff;border-color:#4361ee}
.m .mh{font-weight:600;font-size:11px;color:#6b7280}
.warnbox{background:#fff8e6;border:1px solid #fde68a;border-radius:8px;padding:12px 14px;font-size:12px;line-height:1.75}
.guard{background:#eef3ff;border:1px solid #c7d2fe;border-radius:8px;padding:12px 14px;margin-bottom:14px;font-size:12px;line-height:1.7}
.guard b{color:#312e81}
.guard .gl{display:grid;grid-template-columns:repeat(3,1fr);gap:10px;margin-top:8px}
.guard .gi{background:#fff;border:1px solid #e0e7ff;border-radius:6px;padding:8px 10px}
.guard .gk{font-size:10.5px;color:#6b7280;letter-spacing:.3px}
.guard .gv{font-size:12.5px;font-weight:600;margin-top:2px;color:#1a1d29}
@media(max-width:900px){.guard .gl{grid-template-columns:1fr}}
.foot{color:#9ca3af;font-size:11px;text-align:center;margin-top:26px;line-height:1.8}
"""


def cls_state(state):
    if state and '支持' in state:
        return 'up'
    if state and '压制' in state:
        return 'down'
    return 'neu'


def quad_html(cycle, uni):
    qmap = {q['id']: q for q in uni['quadrants']}
    parts = []
    for eco, info in cycle.items():
        cells = []
        for q in uni['quadrants']:
            cur = q['id'] == info['id']
            cells.append(
                f'<div class="q{" cur" if cur else ""}"><div class="qt">{q["label"]}</div>'
                f'<div class="qa">{q["pdfAssets"]}</div>'
                f'<div class="qk">{"◉ 当前" if cur else q["logic"]}</div></div>'
            )
        inp = info['inputs']
        parts.append(
            f'<div><h3>{eco} 周期定位 <span class="pill">{"◉ 当前落点"}</span></h3>'
            f'<div class="note">{" / ".join(f"{k} {f(v,1)}" for k,v in inp.items() if v is not None)}'
            f'　判定：{info["rule"]}</div><div class="quad">{"".join(cells)}</div></div>'
        )
    return ''.join(parts)


def matrix_html(assets, liquidity, uni):
    cells = []
    for g in uni['liquidityGrid']:
        ids = [a['name'] for a in assets if a['returnSource']['gridBias'] == g['id']]
        cells.append(
            f'<div class="m{" on" if ids else ""}"><div class="mh">{g["liquidity"]} × {g["leverage"]}</div>'
            f'<div style="margin-top:5px">{f"<b>{chr(32).join(ids)}</b>" if ids else "<span class=dim>无主攻腿</span>"}</div>'
            f'<div class="dim" style="margin-top:4px">{g["logic"]}</div></div>'
        )
    us, cn = liquidity['US'], liquidity['CN']
    return (
        f'<div class="note">流动性方向：美国 {us["state"]}（{us["basis"]} {signed(us["value"])}）'
        f' · 中国 {cn["state"]}（{cn["basis"]} {signed(cn["value"])}）'
        f'；杠杆水位为波动倒数代理，非产品真实杠杆。</div>'
        f'<div class="mat">{"".join(cells)}</div>'
    )


def asset_html(assets, uni, leverage, perf=None):
    perf = perf or {}
    cards = []
    for a in assets:
        rows = []
        pf = perf.get(a['id']) or {}
        pv = pf.get('v')
        perf_cls = 'up' if (pv is not None and pv > 0) else ('down' if (pv is not None and pv < 0) else 'neu')
        perf_s = f'{signed(pv, 2, "%")}' if pv is not None else '—'
        for eco, label in (('cn', '中国锚'), ('us', '美国锚')):
            for anchor in a['anchors'].get(eco, []):
                pct = anchor['pct']
                pct_s = f'分位 {f(pct,0,"%")}' if pct is not None else anchor['basis']
                rows.append(
                    f'<tr><td>{label}</td><td>{anchor["label"]}</td>'
                    f'<td class="v">{f(anchor["value"],2)}<span class="dim" style="font-size:10px"> {anchor["date"] or ""}</span></td>'
                    f'<td class="{cls_state(anchor["state"])}">{anchor["state"]}</td>'
                    f'<td class="dim">{pct_s}</td>'
                    f'<td class="{perf_cls}">{perf_s}</td></tr>'
                )
        qmap = {q['id']: q['label'] for q in uni['quadrants']}
        gmap = {g['id']: f'{g["liquidity"]} × {g["leverage"]}' for g in uni['liquidityGrid']}
        home = ' / '.join(qmap.get(x, x) for x in a['homeQuadrants']) or '全象限（趋势属性）'
        risk = ' / '.join(qmap.get(x, x) for x in a['riskQuadrants']) or '—'
        rs = a['returnSource']
        lev = leverage[a['id']]
        cards.append(
            f'<div class="asset"><div class="ah"><div><span class="an">{a["name"]}</span>'
            f'<span class="au">　{a["underlying"]}</span></div>'
            f'<span class="pill {"warn" if "risk" in a["id"] else ""}">{a["economy"]}</span></div>'
            f'<div class="kv"><span class="k">组合角色</span><span class="v">{a["role"]}</span>'
            f'<span class="k">对应环境</span><span class="v">{a["environment"]}</span>'
            f'<span class="k">失效条件</span><span class="v down">{a["failure"]}</span>'
            f'<span class="k">相对占优象限</span><span class="v">{home}</span>'
            f'<span class="k">相对不占优象限</span><span class="v">{risk}</span></div>'
            f'<div class="anchors"><div class="dim" style="font-size:11px;margin-bottom:5px">'
            f'近20日实际收益 <b class="{perf_cls}">{perf_s}</b>　·　{pf.get("src") or "数据不足"}'
            f'　·　截至 {pf.get("asof") or "—"}</div>'
            f'<table><tr><th>侧</th><th>定价锚</th><th>当前</th><th>锚状态</th><th>依据</th><th>资产20日</th></tr>'
            f'{"".join(rows)}</table>'
            f'<div class="dim" style="font-size:10.5px;margin-top:5px">锚状态是定价环境判断，右列是该资产同期真实表现；'
            f'两者不一致时保留分歧，不互相覆盖。</div></div>'
            f'<div class="anchors"><div class="side">收益来源 · 流动性方向 × 杠杆</div>'
            f'<div class="kv"><span class="k">默认落点</span><span class="v">{gmap.get(rs["gridBias"], rs["gridBias"])}</span>'
            f'<span class="k">beta</span><span class="v">{rs["beta"]}</span>'
            f'<span class="k">alpha</span><span class="v">{rs["alpha"]}</span>'
            f'<span class="k">杠杆</span><span class="v">{rs["leverage"]}</span>'
            f'<span class="k">杠杆代理</span><span class="v">{lev["state"]}（vol20 {f(lev["vol20"],1,"%")}，分位 {f(lev["pct"],0,"%")}，代理 {PROXY_LABEL.get(lev["proxy"], lev["proxy"])}）</span>'
            f'<span class="k">说明</span><span class="v">{rs["note"]}</span></div></div></div>'
        )
    return ''.join(cards)


def risk_html(uni, cycle):
    out = []
    for q in uni['quadrants']:
        home = [a['name'] for a in uni['assets'] if q['id'] in a['homeQuadrants']]
        risk = [a['name'] for a in uni['assets'] if q['id'] in a['riskQuadrants']]
        cn = '◉ CN' if cycle['CN']['id'] == q['id'] else ''
        us = '◉ US' if cycle['US']['id'] == q['id'] else ''
        out.append(
            f'<div class="q"><div class="qt">{q["label"]} {cn} {us}</div>'
            f'<div class="qa">相对占优：{"、".join(home) if home else "—"}</div>'
            f'<div class="qk">相对不占优：{"、".join(risk) if risk else "本象限无明确不占优腿"}</div></div>'
        )
    return ''.join(out)


def guard_html(D):
    g = D.get('interpretationGuard') or {}
    liq = g.get('liquidity') or {}
    us, cn = liq.get('US') or {}, liq.get('CN') or {}
    rr = g.get('realRate') or {}
    dxy = num(g.get('dxyD20'))
    # 美元边际文案随方向动态选句, 不写死"强美元压制"
    if dxy is None:
        dxy_note = '美元 20 日方向待更新，与象限水平判定无关'
    elif dxy > 0.5:
        dxy_note = '美元近 20 日走强，压制美元计价商品与黄金，与象限水平判定无关'
    elif dxy < -0.5:
        dxy_note = '美元近 20 日走弱，对美元计价商品与黄金的压制减轻，与象限水平判定无关'
    else:
        dxy_note = '美元近 20 日基本持平，边际影响有限，与象限水平判定无关'
    items = (
        ('第二维 · 流动性方向',
         f'US {us.get("state", "—")} · CN {cn.get("state", "—")}',
         f'{us.get("basis", "—")} {signed(us.get("delta"))} / {cn.get("basis", "—")} {signed(cn.get("delta"))}'),
        ('实际利率 · 折现率',
         f'{rr.get("label", "实际利率")} {f(rr.get("value"), 2)}%',
         f'{rr.get("basis", "—")} 分位 {f(rr.get("pct"), 1, "%")}（{rr.get("date") or "—"}）'),
        ('边际 · 美元 20 日',
         f'{signed(dxy, 2, "%")}',
         dxy_note),
    )
    cells = ''.join(
        f'<div class="gi"><div class="gk">{k}</div><div class="gv">{v}</div>'
        f'<div class="gk" style="margin-top:4px">{s}</div></div>' for k, v, s in items
    )
    notes = ''.join(f'<div>· {n}</div>' for n in g.get('notes', []))
    return (
        f'<div class="guard"><b>怎么读这张表 · 象限是相对占优环境，不是方向预测</b>'
        f'<div style="margin-top:5px">{notes}</div>'
        f'<div class="gl">{cells}</div></div>'
    )


def divers_html(d):
    if not isinstance(d, dict) or not d.get('ok'):
        return f'<div class="note">分散化指标数据不足：{(d or {}).get("reason", "无可用序列")}。</div>'
    cls = 'warn' if d['state'] == '分散失效' else ('ok' if d['state'] == '分散有效' else '')
    rows = ''.join(
        f'<tr><td>{p["a"]} × {p["b"]}</td>'
        f'<td class="v">{f(p["corr"], 3)}</td></tr>'
        for p in d['pairs']
    )
    return (
        f'<div class="kv" style="grid-template-columns:110px 1fr">'
        f'<span class="k">分散状态</span><span class="v"><span class="pill {cls}">{d["state"]}</span></span>'
        f'<span class="k">平均相关性</span><span class="v">{f(d["avgCorr"], 3)}</span>'
        f'<span class="k">同向下跌</span><span class="v">{d["downDays"]} / {d["n"]} 天（{f(d["downRatio"], 1, "%")}）</span>'
        f'<span class="k">观察日</span><span class="v">{d["asof"]}　·　近 {d["window"]} 交易日</span></div>'
        f'<div class="anchors"><table><tr><th>代理序列对</th><th>60日相关性</th></tr>{rows}</table></div>'
        f'<div class="note" style="margin-top:8px">{d["basis"]}。'
        f'同向下跌＝五条序列当日同时收跌；相关性升高与同向下跌增多只说明分散化在被削弱，'
        f'<b>不预测任何资产方向</b>，也不改变四象限的相对占优判定。</div>'
    )


def state_log_html(log, cap=12):
    """复用 china_us_sync.py 落盘的状态切换日志，用本页样式渲染。"""
    if not isinstance(log, dict):
        return '<div class="note">状态日志尚未生成。</div>'
    ev = sorted(log.get('events') or [], key=lambda e: str(e.get('date', '')), reverse=True)[:cap]
    if not ev:
        return '<div class="note">暂无状态变档记录。</div>'
    rows = ''
    for e in ev:
        rows += (
            f'<tr><td>{e.get("date","—")}</td><td>{e.get("dim","—")}</td>'
            f'<td><span class="dim">{e.get("from","—")}</span> → <b>{e.get("to","—")}</b></td>'
            f'<td class="dim">{e.get("detail","")}</td></tr>'
        )
    return ('<table><tr><th>日期</th><th>维度</th><th>切换</th><th>依据</th></tr>'
            f'{rows}</table>')


def build_html(D, uni, state_log=None):
    gen = D['generatedAt']

    def inp(eco, *keys):
        src = D['cycle'][eco].get('inputs') or {}
        return next((src[k] for k in keys if src.get(k) is not None), None)
    return f'''<!DOCTYPE html>
<html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>全天候资产监控</title><style>{CSS}</style></head><body><div class="wrap">
<div class="hd"><div><h1>全天候资产监控</h1></div>
<div class="sub">生成 {gen}</div></div>
<div class="chips">
<span class="chip">资产腿 <b>{len(uni["assets"])}</b></span>
<span class="chip">定价锚 <b>{sum(len(a["anchors"]["cn"]) + len(a["anchors"]["us"]) for a in uni["assets"])}</b></span>
<span class="chip">中美周期 <b>CN {D["cycle"]["CN"]["label"]} / US {D["cycle"]["US"]["label"]}</b></span>
<span class="chip">分化度 <b>{f(D["sync"].get("D"),1)}</b></span>
<span class="chip">分散化 <b>{(D.get("diversification") or {}).get("state", "数据不足")}</b></span>
</div>
<div class="card"><h2>中美周期定位 · 增长 × 通胀四象限</h2>
<div class="note" style="margin-bottom:10px">下面是<b>水平判定</b>：CN 制造业 PMI {f(inp('CN','pmi'),1)} 对 50、CPI {f(inp('CN','cn_cpi','cpi'),1)} 对 2%；US ISM {f(inp('US','ism'),1)} 对 50、PCE {f(inp('US','pce_yoy','pce'),1)} 对 2.5%。
它描述环境，不是边际变化，也不是涨跌结论。</div>
<div class="grid2">{quad_html(D["cycle"], uni)}</div>
<div class="note">四象限口径取自宣传材料 P5：增长高于/低于预期 × 通胀高于/低于预期。
阈值（PMI/ISM 50、CPI 2%、PCE 2.5%）为本页固定判定，与产品内部模型无关。</div></div>
{guard_html(D)}
<div class="card"><h2>收益来源 · 流动性方向 × 杠杆</h2>{matrix_html(D["assets"], D["liquidity"], uni)}
<div class="note" style="margin-top:10px">{uni["meta"]["basis"]}：收益 = 通胀 × 杠杆 + 增强。
通胀来自结构，杠杆来自配平，只有增强依赖主动管理；择时不在这个公式里。</div></div>
<div class="card"><h2>分散化失效监控 · 相关性 × 同向下跌</h2>
{divers_html(D.get('diversification'))}</div>
<div class="card"><h2>风险来源 · 四象限相对占优 / 相对不占优（非方向）</h2>
<div class="quad">{risk_html(uni, D["cycle"])}</div>
<div class="note" style="margin-top:10px">六类资产同时持有，不预测哪一格出现；单押一类判断错则整体错。
此处只标结构上的相对占优与相对不占优环境，<b>不给方向与仓位建议</b>。CTA 在四象限都可能占优，不按方向给结论。</div></div>
<h2 style="margin-top:20px">逐资产监控 · 中美定价锚</h2>
<div class="grid2">{asset_html(D["assets"], uni, D["leverage"], D.get("assetPerf"))}</div>
<div class="card"><h2>状态切换日志 · 观察沉淀</h2>
<div class="note" style="margin-bottom:8px">只记录状态<b>变档</b>的日期（象限落点 / 分化度区间 / 政策方向 / 相关性档位），不记每日数值；同状态重复运行不追加。最近 12 条，完整日志见 scripts/monitor_state_log.json。</div>
{state_log_html(state_log)}</div>
<div class="card"><h2>口径与来源</h2><div class="note">
<b>定价锚</b>：{uni["meta"]["anchorRule"]}<br>
<b>中国侧</b>：china_us_sync.json（PMI / CPI / LPR / 10Y / 汇率，每日 CI 刷新）。<br>
<b>美国侧</b>：scripts/raw_series.json + computed.json（ISM / PCE / 10Y / TIPS / 纳指 / 商品 / 美元指数 / VIX）。<br>
<b>杠杆</b>：{proxy_desc(uni)}，取各标的 20 日实现波动倒数作代理，不是产品真实杠杆或目标权重。<br>
<b>资产20日</b>：优先取 sync 页真实腿（中证1000 / 中债 / 沪金 / 纳指）近 20 交易日收益，缺失时回退代理序列并在卡内标注。<br>
<b>分散化</b>：五条代理序列按共同交易日对齐，60 日两两相关性 + 同向下跌天数占比；非产品真实持仓相关性。<br>
<b>周期阈值</b>：{D["cycle"]["CN"]["rule"]}；{D["cycle"]["US"]["rule"]}。<br>
<b>免责声明</b>：{uni["meta"]["disclaimer"]}
</div></div>
<div class="foot">生成于 {gen}　·　数据源：公开序列与产品宣传材料　·　无方向 / 无仓位建议</div>
</div></body></html>
'''


def main():
    uni = load('allweather_universe.json')
    sync = load('china_us_sync.json') or {}
    raw = load('raw_series.json') or {}
    computed = load('computed.json') or {}
    if not uni:
        raise SystemExit('missing allweather_universe.json')

    assets = []
    leverage = {}
    for a in uni['assets']:
        row = dict(a)
        row['anchors'] = {
            eco: [resolve_anchor(x, sync, raw, computed) for x in a['anchors'].get(eco, [])]
            for eco in ('cn', 'us')
        }
        assets.append(row)
        leverage[a['id']] = leverage_state(a['id'], raw)

    D = {
        'generatedAt': dt.datetime.now().strftime('%Y-%m-%d %H:%M'),
        'cycle': cycle_quadrant(sync),
        'liquidity': liquidity_state(sync, raw, computed),
        'interpretationGuard': interpretation_guard(raw, liquidity_state(sync, raw, computed), sync),
        'sync': {'D': num(sync.get('D')),
                 'src': sync.get('src') or {},
                 'as_of': sync.get('as_of') or {}},
        'assets': assets,
        'leverage': leverage,
        'assetPerf': asset_perf(sync, raw),
        'diversification': diversification(raw),
    }
    for eco in ('CN', 'US'):
        lid = D['cycle'][eco]['id']
        q = next((x for x in uni['quadrants'] if x['id'] == lid), None)
        D['cycle'][eco]['label'] = q['label'] if q else lid

    state_log = load('monitor_state_log.json') or {}
    with open(os.path.join(HERE, 'allweather_monitor.json'), 'w', encoding='utf-8') as f:
        json.dump(D, f, ensure_ascii=False, indent=2)
    with open(os.path.join(REPO, 'allweather-monitor.html'), 'w', encoding='utf-8') as f:
        f.write(build_html(D, uni, state_log))

    print(f'[allweather] assets={len(assets)} anchors='
          f'{sum(len(a["anchors"]["cn"]) + len(a["anchors"]["us"]) for a in assets)} '
          f'cycle CN={D["cycle"]["CN"]["id"]} US={D["cycle"]["US"]["id"]} '
          f'liquidity US={D["liquidity"]["US"]["state"]} CN={D["liquidity"]["CN"]["state"]}')
    print('[allweather] DONE — allweather-monitor.html generated')


if __name__ == '__main__':
    main()
