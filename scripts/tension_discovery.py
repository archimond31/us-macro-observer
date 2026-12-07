#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""tension_discovery.py — 数据驱动的张力发现引擎（不预设变量对）。

设计前提：张力 = 当下事实之间的不相容，不是人工写死的"某 A vs 某 B"。
每天从可用序列现算两类自动发现，再把已有的结构化分歧汇入同一池子：

  R1 corr_break         历史上同向/反向耦合的序列，当前组合偏离自身历史 ≥2σ
  R2 extreme_opposition 两端分别处于极端高分位/极端低分位，且不是同一资产的副本
  R3 cross_source       stateVector 里跨板块 signal 不一致的维度
  R4 scale_conflict     scaleSignals 里周/月反向的序列
  R5 data_vs_price      economic_releases 的预期差与对应资产分位不相容

所有阈值都写在明面上并经 DATA.tensionPool.params 透传到前端； Murphy 式护栏：
无方向的字段一律不生成方向结论；稀有度/Δgap 由序列自身历史现算，不用快照等待。
"""
import math
import json
from pathlib import Path

# ---- 现算参数（全部透传到前端，可被审计）----
WINDOW = 252            # 每条序列自身的滚动观测窗口
MINHIST = 60            # 参与发现的最低历史点数
MIN_COMMON_R1 = 60      # R1 相关检验最低共同交易日
MIN_COMMON_R2 = 30      # R2 分位差序列最低共同交易日
HIGH_CUT = 85.0
LOW_CUT = 15.0
GAP_MIN = 60.0
CORR_MIN = 0.55
DUP_CORR = 0.97         # 近似副本（同一资产双源）不参与发现
Z_MIN = 2.0
MAX_ITEMS = 14
MAX_PER_KEY = 1         # 同一序列只出现在 1 条张力里；独立性优先于覆盖率
MACRO_BONUS = 8.0       # 宏观核心序列的排序先验（只影响排序，不决定是否构成张力）

# 数据卫生：同一资产的重复源，不是"张力"
_ALIAS = {
    frozenset(('spx', 'spx_yahoo')), frozenset(('dji', 'dji_yahoo')),
    frozenset(('ndx', 'ndx_comp')), frozenset(('wti', 'wti_rt')),
    frozenset(('brent', 'brent_rt')), frozenset(('tlt', 'ief')),
    frozenset(('ffr_up', 'ffr_lo')), frozenset(('ffr_up', 'ffr_eff')),
    frozenset(('ffr_lo', 'ffr_eff')),
}

# 展示配额：保证"发现的新张力"和"已有板块的分歧"同屏，不让单一类别霸榜。
# 只影响最终展示顺序，不改变任何发现阈值。
_QUOTA = {
    'corr_break': 3, 'extreme_opposition': 4,
    'cross_source': 2, 'scale_conflict': 1, 'data_vs_price': 2,
}
_NEAR_CORR = 0.88      # 端点近重复：不同期限/双源序列不算独立证据
NOVELTY_MIN = 8.0      # R2 新颖度闸门：至少一端近 20 观测分位移动 ≥8，滤掉长期饱和

# 只用于排序多样性与标签，不用于判定张力是否存在
_MACRO_CORE = {
    'dgs1mo', 'dgs3mo', 'dgs6mo', 'dgs1', 'dgs2', 'dgs3', 'dgs5', 'dgs7',
    'dgs10', 'dgs20', 'dgs30', 'tips5', 'tips10', 'tips30', 'bei10',
    'ffr_up', 'ffr_lo', 'ffr_eff', 'iorb', 'disc', 'sofr', 'rrp', 'tga',
    'ig', 'bbb', 'hy', 'bb', 'b', 'ccc', 'aaa', 'aa', 'a', 'nfci', 'move',
    'spx', 'spx_yahoo', 'ndx', 'ndx_comp', 'dji', 'rut', 'sox', 'vix', 'ovx',
    'gvz', 'vvix', 'skew', 'vix3m', 'vix9d', 'gold', 'silver', 'copper',
    'wti', 'brent', 'dxy', 'dxy_broad', 'usdjpy', 'eurusd', 'gbpusd',
    'btc', 'eth', 'unrate', 'payems', 'claims', 'cpi', 'core_cpi',
    'core_pce', 'supercore', 'gdp', 'gdp_real', 'recession_prob', 'sahm_real',
}

_LABELS = {
    'dgs1mo': '1M 美债', 'dgs3mo': '3M 美债', 'dgs6mo': '6M 美债',
    'dgs1': '1Y 美债', 'dgs2': '2Y 美债', 'dgs3': '3Y 美债', 'dgs5': '5Y 美债',
    'dgs7': '7Y 美债', 'dgs10': '10Y 美债', 'dgs20': '20Y 美债', 'dgs30': '30Y 美债',
    'tips5': '5Y TIPS', 'tips10': '10Y TIPS', 'tips30': '30Y TIPS',
    'bei10': '10Y 通胀预期', 'ffr_up': '目标区间上限', 'ffr_lo': '目标区间下限',
    'ffr_eff': '有效联邦基金', 'iorb': 'IORB', 'disc': '贴现率', 'sofr': 'SOFR',
    'rrp': '逆回购余额', 'tga': 'TGA', 'ig': 'IG OAS', 'bbb': 'BBB OAS',
    'hy': 'HY OAS', 'bb': 'BB OAS', 'b': 'B OAS', 'ccc': 'CCC OAS',
    'aaa': 'AAA OAS', 'aa': 'AA OAS', 'a': 'A OAS', 'nfci': 'NFCI 金融状况',
    'spx': '标普 500', 'spx_yahoo': '标普 500(实时)', 'ndx': '纳指 100',
    'ndx_comp': '纳指综合', 'dji': '道指', 'rut': '罗素 2000', 'sox': '费城半导体',
    'spy': 'SPY', 'qqq': 'QQQ', 'tlt': '20Y+ 国债 ETF', 'ief': '7-10Y 国债 ETF',
    'lqd': '投资级 ETF', 'hyg': '高收益 ETF', 'vix': 'VIX', 'ovx': '原油 VIX',
    'gvz': '黄金 VIX', 'vvix': 'VVIX', 'skew': '偏度', 'move': 'MOVE',
    'vix3m': 'VIX 3M', 'vix9d': 'VIX 9D', 'gold': '黄金', 'silver': '白银',
    'copper': '铜', 'wti': 'WTI', 'brent': '布伦特', 'natgas': '天然气',
    'dxy': '美元指数', 'dxy_broad': '广义美元', 'eurusd': 'EUR/USD',
    'gbpusd': 'GBP/USD', 'usdjpy': 'USD/JPY', 'usdcnh': 'USD/CNH',
    'btc': '比特币', 'eth': '以太坊', 'eth_btc_ratio': 'ETH/BTC',
    'unrate': '失业率', 'payems': '非农就业', 'claims': '初请',
    'cpi': 'CPI', 'core_cpi': '核心 CPI', 'core_pce': '核心 PCE',
    'supercore': '超级核心 PCE', 'gdp': '名义 GDP', 'gdp_real': '实际 GDP',
    'recession_prob': '衰退概率', 'sahm_real': 'Sahm 规则',
}

# ER tag -> (资产 key, 该资产分位高是否代表"好消息已被定价")
_ER_ASSET = {
    'NFP': ('spx', True), 'UNRATE': ('spx', True),
    'GDP': ('hy', False), 'CPI': ('tips10', False),
    'Core': ('tips10', False), 'PCE': ('tips10', False),
    'SuperCore': ('tips10', False),
}


def label_of(key):
    if key in _LABELS:
        return _LABELS[key]
    if key.startswith('sc_'):
        return key[3:].upper() + ' 板块'
    return str(key).upper()


def _clean_rows(raw, key, gen_date):
    arr = raw.get(key) or []
    out = []
    for x in arr:
        if not isinstance(x, (list, tuple)) or len(x) < 2:
            continue
        d = str(x[0])
        if len(d) != 10 or d > gen_date:
            continue
        try:
            v = float(x[1])
        except (TypeError, ValueError):
            continue
        if v == v:
            out.append((d, v))
    return out


def _pctl_map(rows):
    """{date: 该 observation 在自身尾部 WINDOW 观测中的分位}，只保留最近 WINDOW 个。"""
    n = len(rows)
    if n < MINHIST:
        return {}
    out = {}
    for i in range(max(0, n - WINDOW), n):
        lo = max(0, i - WINDOW + 1)
        win = [v for _, v in rows[lo:i + 1]]
        if len(win) < MINHIST:
            continue
        v = rows[i][1]
        out[rows[i][0]] = round(sum(1 for x in win if x <= v) / len(win) * 100, 1)
    return out


def _mean_sd(xs):
    n = len(xs)
    if n < 2:
        return None, None
    m = sum(xs) / n
    sd = math.sqrt(sum((x - m) ** 2 for x in xs) / (n - 1))
    return m, sd


def _corr_from_common(am, bm, common):
    if len(common) < MIN_COMMON_R1:
        return None
    xa = [am[d] for d in common]
    xb = [bm[d] for d in common]
    da = [xa[i] - xa[i - 1] for i in range(1, len(xa))]
    db = [xb[i] - xb[i - 1] for i in range(1, len(xb))]
    ma, sa = _mean_sd(da)
    mb, sb = _mean_sd(db)
    if not sa or not sb:
        return None
    cov = sum((da[i] - ma) * (db[i] - mb) for i in range(len(da))) / (len(da) - 1)
    return cov / (sa * sb)


def _rank_pct(series, value):
    if not series:
        return None
    return round(sum(1 for x in series if x <= value) / len(series) * 100, 1)


def _trend(d20):
    if d20 is None:
        return '历史不足'
    if d20 >= 5:
        return '扩张'
    if d20 <= -5:
        return '收敛'
    return '持平'


def _severity(c):
    """可审计的严重度：分化幅度 + 稀有度 + 边际变化 + 统计异常。"""
    gap_term = min(abs(c.get('gap') or 0), 100)
    rarity = c.get('rarity')
    rarity_term = 50 if rarity is None else rarity
    d20_term = min(abs(c.get('delta20') or 0), 30)
    z_term = min(abs(c.get('z') or 0), 4) * 8
    nov_term = min(abs(c.get('novelty') or 0), 40) / 4
    sev = (0.32 * gap_term + 0.32 * rarity_term + 0.18 * d20_term
           + 0.08 * z_term + 0.1 * nov_term)
    if c.get('aKey') in _MACRO_CORE or c.get('bKey') in _MACRO_CORE:
        sev += MACRO_BONUS
    return round(min(sev, 100), 1)


def _discover_series(raw, gen_date, labels):
    """R1 + R2：不预设变量对，从全部可用序列的两两关系中现算。"""
    maps = {}
    for k, v in raw.items():
        if not isinstance(v, list) or len(v) < MINHIST:
            continue
        m = _pctl_map(_clean_rows(raw, k, gen_date))
        if m:
            maps[k] = m
    keys = sorted(maps)
    out = []
    near = {}
    for ii in range(len(keys)):
        a = keys[ii]
        for jj in range(ii + 1, len(keys)):
            b = keys[jj]
            if frozenset((a, b)) in _ALIAS:
                # 别名对本身不是张力，但要登记为近重复，避免二者同时被别的对选中
                near.setdefault(a, set()).add(b)
                near.setdefault(b, set()).add(a)
                continue
            am, bm = maps[a], maps[b]
            # 共同日期：从小集合出发做交集，避免大集合反复哈希
            if len(am) > len(bm):
                am, bm = bm, am
                a, b = b, a
            common = sorted(d for d in am if d in bm)
            if len(common) < MIN_COMMON_R2:
                continue
            corr = _corr_from_common(am, bm, common)
            if corr is not None and abs(corr) > DUP_CORR:
                continue  # 近似副本，不是张力
            if corr is not None and abs(corr) > _NEAR_CORR:
                near.setdefault(a, set()).add(b)
                near.setdefault(b, set()).add(a)
            pa, pb = am[common[-1]], bm[common[-1]]
            gap = round(pa - pb, 1)
            gaps = [am[d] - bm[d] for d in common]
            rarity = _rank_pct(gaps, gap)
            d5 = round(gap - gaps[-6], 1) if len(gaps) >= 6 else None
            d20 = round(gap - gaps[-21], 1) if len(gaps) >= 21 else None
            # 新颖度：至少一端近 20 观测分位真正移动过，滤掉长期挂在 100 分位的结构性饱和
            if len(common) >= 21:
                a_chg = abs(pa - am[common[-21]])
                b_chg = abs(pb - bm[common[-21]])
            else:
                a_chg = b_chg = 0.0
            novelty = round(max(a_chg, b_chg), 1)
            base = {
                'aKey': a, 'bKey': b,
                'a': labels.get(a, label_of(a)), 'b': labels.get(b, label_of(b)),
                'aPctl': pa, 'bPctl': pb, 'gap': gap, 'rarity': rarity,
                'delta5': d5, 'delta20': d20, 'trend': _trend(d20),
                'novelty': novelty,
                'corr': round(corr, 3) if corr is not None else None,
                'commonObs': len(common), 'asOf': common[-1],
                'qualitative': False,
            }
            # R2 极端反向
            if (pa >= HIGH_CUT and pb <= LOW_CUT and gap >= GAP_MIN
                    and novelty >= NOVELTY_MIN
                    and (corr is None or corr < 0.6)):
                c = dict(base)
                c.update({
                    'id': 'auto:opp:%s|%s' % (a, b),
                    'kind': 'extreme_opposition',
                    'kindLabel': '极端反向（自动发现）',
                    'interpretation': (
                        '%s 处于近%d个自身观测的 %g 分位，%s 处于 %g 分位；'
                        '当前分位差在过去 %d 个共同观测中处于 %s 分位，近 20 观测%s。'
                        '这是状态不相容的描述，不含方向判断。'
                        % (c['a'], WINDOW, pa, c['b'], pb, len(common),
                           ('%g' % rarity) if rarity is not None else '—',
                           ('%g' % d20) if d20 is not None else '—')),
                    'falsify': (
                        '当两者分位差回落至过去 %d 个共同观测的中位数附近（%g），'
                        '或任一端退出极端区间（<%g / >%g）时，此张力视为消失。'
                        % (len(common), _median(gaps), LOW_CUT, HIGH_CUT)),
                })
                c['severity'] = _severity(c)
                out.append(c)
            # R1 历史耦合破裂
            if corr is not None and abs(corr) >= CORR_MIN:
                sign = 1 if corr > 0 else -1
                combo = [am[d] - sign * bm[d] for d in common]
                m, sd = _mean_sd(combo)
                if sd and sd > 0:
                    z = abs((combo[-1] - m) / sd)
                    if z >= Z_MIN:
                        c = dict(base)
                        c.update({
                            'id': 'auto:brk:%s|%s' % (a, b),
                            'kind': 'corr_break',
                            'kindLabel': '历史耦合破裂（自动发现）',
                            'z': round(z, 2),
                            'rarity': _rank_pct([abs((x - m) / sd) for x in combo], z),
                            'interpretation': (
                                '%s 与 %s 过去 %d 个共同观测的相关系数 %+g；'
                                '当前组合偏离自身历史均值 %g 个标准差。'
                                '关系异常是事实描述，不代表任一端的方向结论。'
                                % (c['a'], c['b'], len(common), round(corr, 2), round(z, 2))),
                            'falsify': (
                                '当组合分位回到过去 %d 观测均值 ±1 标准差内（%g ~ %g）时，'
                                '此张力视为消失。'
                                % (len(common), round(m - sd, 1), round(m + sd, 1))),
                        })
                        c['severity'] = _severity(c)
                        out.append(c)
    return out, near


def _median(xs):
    if not xs:
        return 0
    ys = sorted(xs)
    n = len(ys)
    return round(ys[n // 2] if n % 2 else (ys[n // 2 - 1] + ys[n // 2]) / 2, 1)


def _harvest(releases, state_vector, scale_signals, labels, cur_pctl):
    """R3/R4/R5：把已有结构化分歧汇入统一池子，不再让策展文本与机器张力割裂。"""
    out = []
    for dim in (state_vector or {}).get('dimensions', []):
        if dim.get('crossSourceAgree') is not False:
            continue
        boards = dim.get('boards') or []
        if len(boards) < 2:
            continue
        a = boards[0].get('label') or label_of(boards[0].get('board') or '?')
        b = boards[1].get('label') or label_of(boards[1].get('board') or '?')
        out.append({
            'id': 'src:%s' % (dim.get('id') or a), 'kind': 'cross_source',
            'kindLabel': '跨源分歧（已有板块）',
            'a': a, 'b': b, 'aPctl': None, 'bPctl': None, 'gap': None,
            'rarity': None, 'delta5': None, 'delta20': None, 'trend': '无数值差',
            'severity': 58.0, 'qualitative': True,
            'interpretation': (
                '同一宏观维度（%s，当前状态 %s）在两个板块的 signal 字面不一致：%s vs %s。'
                '按字面相等判定，不跨词表映射。'
                % (dim.get('id') or '—', dim.get('status') or '—', a, b)),
            'falsify': '当两个板块对该维度的 signal 字面重新一致时，此张力视为消失。',
            'corr': None, 'commonObs': None,
            'asOf': (state_vector or {}).get('asOf'),
        })

    for sig in (scale_signals or {}).get('signals', []):
        if not sig.get('conflict'):
            continue
        ch = sig.get('changes') or {}
        w = ch.get('w') or {}
        m = ch.get('m') or {}
        pctl = sig.get('pctl')
        out.append({
            'id': 'scale:%s' % sig.get('key'), 'kind': 'scale_conflict',
            'kindLabel': '跨尺度反向（已有板块）',
            'a': '周 ' + str(w.get('text') or '—'),
            'b': '月 ' + str(m.get('text') or '—'),
            'aPctl': None, 'bPctl': pctl, 'gap': None,
            'rarity': None, 'delta5': None, 'delta20': None,
            'trend': str(sig.get('conflictType') or '尺度反向'),
            'severity': round(46 + max(0, 50 - (pctl or 50)) * 0.2, 1),
            'qualitative': True, 'corr': None, 'commonObs': None,
            'asOf': sig.get('asOf'),
            'interpretation': (
                '%s（%s）周变化 %s 与月变化 %s 方向相反，当前处于 %s 分位。'
                '只描述尺度冲突，不推导方向。'
                % (sig.get('label') or sig.get('key'), sig.get('conflictType') or '—',
                   w.get('text') or '—', m.get('text') or '—',
                   ('%g' % pctl) if pctl is not None else '—')),
            'falsify': '当周/月变化同号，或该序列退出当前分位区间时，此张力视为消失。',
        })

    for r in (releases or []):
        tag = r.get('tag')
        if tag not in _ER_ASSET:
            continue
        verdict = r.get('verdict') or 'na'
        if verdict not in ('beat', 'miss'):
            continue
        surp = r.get('surprise')
        tol = r.get('tolerance') or 1
        if surp is None or abs(float(surp)) < 1.5 * float(tol):
            continue
        key, high_good = _ER_ASSET[tag]
        ap = cur_pctl.get(key)
        if ap is None:
            continue
        good = verdict == 'beat'
        priced = ap >= 50 if high_good else ap <= 50
        if good == priced:
            continue  # 定价与消息同向，不是张力
        gap = round(abs(ap - 50) * 2, 1)
        out.append({
            'id': 'er:%s' % tag, 'kind': 'data_vs_price',
            'kindLabel': '数据转向 vs 定价未确认（自动发现）',
            'a': '%s %s %s' % (r.get('indicator') or tag,
                               r.get('periodLabel') or '', r.get('surpriseStr') or ''),
            'b': '%s %g 分位' % (labels.get(key, label_of(key)), ap),
            'aPctl': None, 'bPctl': ap, 'gap': gap,
            'rarity': None, 'delta5': None, 'delta20': None, 'trend': '待确认',
            'severity': round(min(100, 50 + min(abs(float(surp)) / float(tol), 4) * 6 + gap * 0.2), 1),
            'qualitative': True, 'corr': None, 'commonObs': None,
            'asOf': r.get('releaseDate'),
            'interpretation': (
                '%s 公布值与一致预期出现 %s 的偏离（%s），而对应资产 %s 仍在 %g 分位，'
                '尚未与该消息方向对齐。这是"事实与定价不相容"的描述，不预测收敛方向。'
                % (r.get('indicator') or tag, verdict, r.get('surpriseStr') or '—',
                   labels.get(key, label_of(key)), ap)),
            'falsify': (
                '当该资产分位向消息方向收敛至 50 附近，或后续同类公布的预期差消失时，'
                '此张力视为消失。'),
        })
    return out


def _dedup(items, near=None):
    """按类别配额选取 + 近重复端点去重 + 单端点次数上限。

    配额只决定最终展示哪些条目，不影响 R1/R2 的发现阈值；
    近重复（|corr|>0.92）的不同期限/双源序列不重复计入独立证据。
    """
    near = near or {}
    ordered = sorted(items, key=lambda x: -(x.get('severity') or 0))
    picked, used = [], {}
    quota = dict(_QUOTA)
    remaining = MAX_ITEMS

    def take(c):
        nonlocal remaining
        ak, bk = c.get('aKey'), c.get('bKey')
        if ak and used.get(ak, 0) >= MAX_PER_KEY:
            return False
        if bk and used.get(bk, 0) >= MAX_PER_KEY:
            return False
        busy = set()
        for k in (ak, bk):
            if k:
                busy.add(k)
                busy |= near.get(k, set())
        # 近重复端点（别名/高相关期限）只能出现一次；直接端点最多 MAX_PER_KEY 次
        for k in busy:
            cap = MAX_PER_KEY if k in (ak, bk) else 1
            if used.get(k, 0) >= cap:
                return False
        for k in (ak, bk):
            if k:
                used[k] = used.get(k, 0) + 1
        for k in busy:
            if k and k not in (ak, bk):
                used[k] = used.get(k, 0) + 1
        c['slotByQuota'] = True
        picked.append(c)
        remaining -= 1
        return True

    # 第一轮：每类按配额取最高 severity
    for kind in _QUOTA:
        for c in [x for x in ordered if x.get('kind') == kind]:
            if quota[kind] <= 0 or remaining <= 0:
                break
            if take(c):
                quota[kind] -= 1
    # 第二轮：配额未填满的槽位按 severity 补位（仍遵守去重约束）
    chosen_ids = {id(c) for c in picked}
    for c in ordered:
        if remaining <= 0:
            break
        if id(c) in chosen_ids:
            continue
        if take(c):
            c['slotByQuota'] = False
    final = sorted(picked, key=lambda x: -(x.get('severity') or 0))[:MAX_ITEMS]
    for i, c in enumerate(final):
        c['rank'] = i + 1
        c.pop('aKey', None)
        c.pop('bKey', None)
    return final


def _history(script_dir, gen_date, items):
    """张力池全字段快照：存端点分位/稀有度/Δgap，按 id 算持续天数。"""
    path = Path(script_dir) / 'tension_pool_history.json'
    hist = {'version': 1, 'keepDays': 500, 'snapshots': []}
    try:
        loaded = json.load(open(path, encoding='utf-8'))
        if isinstance(loaded.get('snapshots'), list):
            hist = loaded
    except Exception:
        pass
    snaps = hist['snapshots']
    # 持续期：从倒数第二个快照往前走，遇到同 id 就累加
    prev = [s for s in snaps if s.get('date') != gen_date]
    for c in items:
        tid = c['id']
        days, first = 1, gen_date
        for s in reversed(prev):
            hit = next((x for x in s.get('items', []) if x.get('id') == tid), None)
            if not hit:
                break
            days += 1
            first = s.get('date') or first
        c['durationDays'] = days
        c['firstSeen'] = first
    hist['updatedAt'] = gen_date
    snaps[:] = [s for s in snaps if s.get('date') != gen_date]
    snaps.append({
        'date': gen_date,
        'items': [{
            'id': c['id'], 'kind': c['kind'], 'gap': c.get('gap'),
            'severity': c.get('severity'), 'aPctl': c.get('aPctl'),
            'bPctl': c.get('bPctl'), 'rarity': c.get('rarity'),
            'delta5': c.get('delta5'), 'delta20': c.get('delta20'),
            'trend': c.get('trend'), 'z': c.get('z'),
        } for c in items],
    })
    hist['snapshots'] = snaps[-int(hist.get('keepDays') or 500):]
    try:
        with open(path, 'w', encoding='utf-8') as f:
            json.dump(hist, f, ensure_ascii=False, indent=1)
        hist['error'] = None
    except Exception as e:
        hist['error'] = str(e)
    hist['snapshotCount'] = len(snaps)
    return hist


def discover(raw, gen_date, script_dir, releases=None, state_vector=None,
             scale_signals=None, labels=None):
    """生成 DATA.tensionPool。所有字段现算，不写死任何具体张力对。"""
    labels = labels or {}
    auto, near = _discover_series(raw, gen_date, labels)
    cur_pctl = {}
    for c in auto:
        if c.get('aKey') and c.get('aPctl') is not None:
            cur_pctl.setdefault(c['aKey'], c['aPctl'])
        if c.get('bKey') and c.get('bPctl') is not None:
            cur_pctl.setdefault(c['bKey'], c['bPctl'])
    harvested = _harvest(releases, state_vector, scale_signals, labels, cur_pctl)
    items = _dedup(auto + harvested, near)
    hist = _history(script_dir, gen_date, items)
    by_kind = {}
    for c in items:
        by_kind[c['kind']] = by_kind.get(c['kind'], 0) + 1
    return {
        'asOf': gen_date,
        'modelAssumption': True,
        'purpose': ('基于当下事实自动发现张力：不预设变量对，'
                    '每条序列的滚动分位与两两关系每天现算；已有板块的结构化分歧汇入同一池子。'
                    '所有条目只描述不相容，不生成方向结论或交易建议。'),
        'params': {
            'window': WINDOW, 'minHistory': MINHIST,
            'minCommonR1': MIN_COMMON_R1, 'minCommonR2': MIN_COMMON_R2,
            'highCut': HIGH_CUT, 'lowCut': LOW_CUT, 'gapMin': GAP_MIN,
            'corrMin': CORR_MIN, 'dupCorr': DUP_CORR, 'zMin': Z_MIN,
            'maxItems': MAX_ITEMS, 'maxPerKey': MAX_PER_KEY,
            'noveltyMin': NOVELTY_MIN,
            'macroRankBonus': MACRO_BONUS, 'nearDupCorr': _NEAR_CORR,
            'displayQuota': dict(_QUOTA),
        },
        'severityFormula': ('0.32×分化幅度 + 0.32×稀有度 + 0.18×|20观测Δgap| '
                            '+ 0.08×min(|z|,4)×8 + 0.1×min(新颖度,40)/4；'
                            '宏观核心端点 +8 排序先验。仅用于排序，不决定是否构成张力。'),
        'discoveryRules': [
            {'kind': 'corr_break', 'label': '历史耦合破裂',
             'rule': '共同观测≥60 且 |相关|≥0.55；组合分位偏离自身历史均值≥2σ'},
            {'kind': 'extreme_opposition', 'label': '极端反向',
             'rule': '两端分位≥85 / ≤15 且差≥60；近似副本（|相关|>0.97）剔除'},
            {'kind': 'cross_source', 'label': '跨源分歧',
             'rule': 'stateVector 中跨板块 signal 字面不一致'},
            {'kind': 'scale_conflict', 'label': '跨尺度反向', 'rule': 'scaleSignals.conflict=true'},
            {'kind': 'data_vs_price', 'label': '数据转向 vs 定价未确认',
             'rule': '公布值相对一致预期偏离≥1.5×容差，且对应资产分位未向消息方向对齐'},
        ],
        'history': hist,
        'count': len(items),
        'byKind': by_kind,
        'items': items,
        'note': ('稀有度与 Δgap 由序列自身历史现算，不必等待影子期快照；'
                 'durationDays 来自张力池快照，首日显示为 1。'
                 '每条都给出可证伪线；无方向字段。'),
    }
