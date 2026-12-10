#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
gen_datajs.py — 把 computed.json (真实数值/分位/四尺度变化) + raw_series.json (完整序列)
转换为前端使用的 data.js。所有数值来自官方数据源, 叙述文本内嵌真实数值, 每日重算即更新。

输出: ../data.js  (const DATA = {...})
依赖: build_data.py 先跑完, 生成 computed.json / raw_series.json
"""
import json, datetime, sys, re, calendar
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
REPO_DIR = SCRIPT_DIR.parent

C = json.load(open(SCRIPT_DIR / 'computed.json'))
RAW = json.load(open(SCRIPT_DIR / 'raw_series.json'))
GEN_AT = C.get('generated_at', '')   # 数据获取时间 (build_data.py 运行时刻)
# 自动更新日期: 取 build_data.py 实际运行时刻 (而非某序列最新数据点), 确保每次 workflow 跑都刷新
GEN_DATE = GEN_AT.split(' ')[0] if GEN_AT else datetime.datetime.now().strftime('%Y-%m-%d')

# === WGC (世界黄金协会) 央行季度净购金(吨) — 策展数据 ===
# 来源: WGC Gold Demand Trends 季度报告 (https://www.gold.org/goldhub/data/gold-demand-trends)
# 数据更新节奏: 季度 (WGC 每季度发布上月季度的央行净购金统计)
# 维护方式: 每季度 WGC 报告发布后更新此表
# 单位: 公吨 (tonnes), 正值=净购金, 负值=净卖出
# PBOC 月度数据另见: 中国外汇局月报 (2024-11 起连续 21 个月增持, 截至 2026-07 末累计增持约 230 吨)
WGC_CB_PURCHASES_TONNES = [
    # (季末日期, 季度净购金吨)
    ('2022-03-31', 83.9),  ('2022-06-30', 180.6), ('2022-09-30', 399.3), ('2022-12-31', 416.7),
    ('2023-03-31', 280.0), ('2023-06-30', 173.6), ('2023-09-30', 358.4), ('2023-12-31', 304.4),
    ('2024-03-31', 290.2), ('2024-06-30', 192.0), ('2024-09-30', 337.1), ('2024-12-31', 332.7),
    ('2025-03-31', 244.0), ('2025-06-30', 166.0), ('2025-09-30', 218.0), ('2025-12-31', 230.0),
    ('2026-03-31', 244.0), ('2026-06-30', 288.9),
]
GEN_TIME = GEN_AT.split(' ', 1)[1] if GEN_AT else datetime.datetime.now().strftime('%H:%M')
print('[gen_datajs] loaded computed.json + raw_series.json', file=sys.stderr, flush=True)

# Fed 事件 (FOMC 官方日程 + 真实官员讲话), 由 build_data.py 抓取写入 events.json
try:
    EV = json.load(open(SCRIPT_DIR / 'events.json'))
    print('[gen_datajs] loaded events.json', file=sys.stderr, flush=True)
except Exception:
    EV = {'fomc': [], 'jackson_hole': None, 'speeches': []}
    print('[gen_datajs] events.json 缺失, 事件板块将留空', file=sys.stderr, flush=True)

# AI 产业链知识库 (五层蛋糕: 应用/模型/基础设施/芯片/能源; 策展基本面 + 研报共识)
try:
    AIC = json.load(open(SCRIPT_DIR / 'ai_chain.json'))
    print('[gen_datajs] loaded ai_chain.json', file=sys.stderr, flush=True)
except Exception:
    AIC = {'layers': [], 'disclaimer': '', 'asOf': ''}
    print('[gen_datajs] ai_chain.json 缺失, AI板块将留空', file=sys.stderr, flush=True)

# 矛盾信号面板 (主导矛盾/领先确认/交叉验证; 策展框架 + 实时锚点)
try:
    MS = json.load(open(SCRIPT_DIR / 'macro_signal.json', encoding='utf-8'))
    print('[gen_datajs] loaded macro_signal.json', file=sys.stderr, flush=True)
except Exception:
    MS = {}
    print('[gen_datajs] macro_signal.json 缺失, 矛盾信号面板将留空', file=sys.stderr, flush=True)

# =====================================================================
# 集中阈值配置 (P2 — 阈值集中治理 / 消除硬编码叙事偏见)
# 目的: 把所有"编码分析师判断"的阈值收口到此处, 单一来源便于审计。
# 每个条目: value=阈值, unit=单位, meaning=含义与依据。
# 凡涉及"因果归因"(非数据实证)的阈值, 标记 modelAssumption=True。
# 注意: 纯方向/符号判断 (如 >0 的方向边界) 不属于阈值, 不在此列。
# 访问: TV('key') 取数值; THRESHOLDS['key']['meaning'] 取含义(用于审计/前端标注)。
# =====================================================================
THRESHOLDS = {
    # --- 衰退 / 就业先行指标 ---
    'sahm_rule':           {'value': 0.5,     'unit': 'pt', 'meaning': 'Sahm Rule 触发线: 失业率3M均值−12M低点 >0.5pt = 历史100%对应衰退'},
    'nyfed_recession_p':   {'value': 40,      'unit': '%',  'meaning': '纽约联储12月前瞻衰退概率 >40% 为预警'},
    'initial_claims':      {'value': 325,     'unit': 'K',  'meaning': '初请失业金4周均值突破 325K 确认就业恶化'},
    'stlfsi_stress':       {'value': 0,       'unit': 'z',  'meaning': '圣路易斯金融压力指数 >0 = 高于均值压力'},
    # --- 利率 / 期限溢价 ---
    'term_premium_high':   {'value': 0.5,     'unit': '%',  'meaning': '期限溢价 >0.5% 视为偏高(偏空); 归因"供给/财政/久期风险"为模型假设', 'modelAssumption': True},
    'term_premium_danger': {'value': 1.0,     'unit': '%',  'meaning': '期限溢价 >1.0% 视为财政驱动强化(危险阈值)'},
    # --- 信用 / 银行 ---
    'sloos_tighten':       {'value': 10,      'unit': '%',  'meaning': 'SLOOS 收紧净占比 >10% = 银行大幅收紧 → 领先信用收缩2-4季'},
    'sloos_marginal':      {'value': 0,       'unit': '%',  'meaning': 'SLOOS >0 = 边际收紧'},
    'hy_oas_wide':         {'value': 4.5,     'unit': '%',  'meaning': 'HY OAS 明显走阔阈值'},
    # --- 流动性 ---
    'net_liq_easy':        {'value': 3000, 'unit': '$B', 'meaning': '净流动性 >$3T (=3000 $B) 算宽松; 与 netliq 序列同单位'},
    'lpi_tight':           {'value': 6,       'unit': '分', 'meaning': '流动性压力指数 >=6 判偏紧'},
    'lpi_neutral_tight':   {'value': 4,       'unit': '分', 'meaning': '流动性压力指数 >=4 判中性偏紧'},
    # --- 波动率 / 金融压力 ---
    'vix_confirm':         {'value': 20,      'unit': 'pt', 'meaning': 'VIX 站上20 = 系统性风险确认线(波动率目标基金阈值)'},
    'vix_approach':        {'value': 15,      'unit': 'pt', 'meaning': 'VIX 接近触发区域'},
    'nfci_stress':         {'value': 0.2,     'unit': 'z',  'meaning': 'NFCI 分项 >0.2 = 收紧/承压'},
    # --- 风险评分 engine 边界 ---
    'risk_high':           {'value': 60,      'unit': '分', 'meaning': '板块风险评分 >=60 = 高风险(bearish)'},
    'risk_mid':            {'value': 30,      'unit': '分', 'meaning': '板块风险评分 >=30 = 中等(mixed)'},
    'vol_risk_high':       {'value': 55,      'unit': '分', 'meaning': '波动率风险评分 >=55 = 高风险'},
    'vol_risk_mid':        {'value': 28,      'unit': '分', 'meaning': '波动率风险评分 >=28 = 中等'},
    'total_risk_high':     {'value': 65,      'unit': '分', 'meaning': '综合加权风险 >=65 = 高风险'},
    'total_risk_mid':      {'value': 35,      'unit': '分', 'meaning': '综合加权风险 >=35 = 中等风险'},
    'recession_high':      {'value': 60,      'unit': '分', 'meaning': '衰退综合评分 >=60 = 高风险'},
    'recession_mid':       {'value': 30,      'unit': '分', 'meaning': '衰退综合评分 >=30 = 中风险'},
    'recession_late':      {'value': 40,      'unit': '分', 'meaning': '衰退评分 >=40 = 扩张后期'},
    'recession_slow':      {'value': 20,      'unit': '分', 'meaning': '衰退评分 >=20 = 放缓期'},
    'recession_bear':      {'value': 50,      'unit': '分', 'meaning': '衰退 regime bearish 阈值'},
    'recession_signal_mid':{'value': 25,      'unit': '分', 'meaning': '衰退 regime mixed 阈值'},
    # --- CFTC 拥挤度 ---
    'cftc_crowd_legacy':   {'value': 0.25,    'unit': 'frac','meaning': 'legacy CFTC 净持仓占OI >0.25(=25%) = 极端单边'},
    'cftc_crowd':          {'value': 30,      'unit': '%',  'meaning': '离散 COT 任一参与方净持仓占OI >30% = 极端单边'},
    'cftc_trade_crowd':    {'value': 30,      'unit': '%',  'meaning': '交易雷达: 拥挤度 >30% 触发反转候选'},
    # --- 加密流动性 ---
    'stablecoin_abundant': {'value': 250,     'unit': '$B', 'meaning': '稳定币总市值 >$250B = 场外购买力蓄水池充裕'},
    'stablecoin_thin':     {'value': 180,     'unit': '$B', 'meaning': '稳定币总市值 <$180B = 蓄水池偏薄'},
    'funding_overheat':    {'value': 0.03,    'unit': '%',  'meaning': '永续资金费率 >0.03% = 多头杠杆过热'},
    # --- 黄金 央行购金 ---
    'cb_purchase_active':  {'value': 200,     'unit': '吨', 'meaning': '季度央行净购金 >=200吨 = 托底仍在'},
    'cb_purchase_hot':     {'value': 250,     'unit': '吨', 'meaning': '季度央行净购金 >=250吨 = 极活跃'},
    # --- 加密流动性 / 情绪 ---
    'crypto_fng_fear':     {'value': 30,      'unit': 'pt',   'meaning': '恐惧贪婪指数 <=30 = 恐慌区(流动性收缩/抛压主导)'},
    'crypto_fng_greed':    {'value': 75,      'unit': 'pt',   'meaning': '恐惧贪婪指数 >=75 = 贪婪区(追涨盘主导, 反向风险)'},
    'crypto_liq_ample':    {'value': 60,      'unit': '分',   'meaning': '加密流动性评分 >=60 = 充裕'},
    'crypto_liq_tight':    {'value': 40,      'unit': '分',   'meaning': '加密流动性评分 <=40 = 收缩'},
    'crypto_ethbtc_riskoff_narr': {'value': 0.038, 'unit': 'ratio', 'meaning': 'ETH/BTC <0.038 = 避险主导(数字黄金叙事)'},
    'crypto_ethbtc_riskon_narr':  {'value': 0.05,  'unit': 'ratio', 'meaning': 'ETH/BTC >0.05 = 风险偏好主导(Altcoin叙事)'},
    'crypto_ethbtc_score_low':    {'value': 0.04,  'unit': 'ratio', 'meaning': 'ETH/BTC <0.04 = 避险(评分项)'},
    'crypto_ethbtc_score_high':   {'value': 0.045, 'unit': 'ratio', 'meaning': 'ETH/BTC >0.045 = 风险偏好(评分项)'},
    # --- 通胀/增长 regime 分类矩阵 (多因子耦合阈值, 非标量触发, 直接读 THRESHOLDS['inflation_regime']) ---
    'inflation_regime': {
        'labor_stagflation_max': 38, 'infl_stagflation_min': 58,
        'growth_slow_max': 42, 'labor_riskoff_max': 48,
        'infl_reflation_min': 65, 'growth_reflation_min': 55,
        'growth_goldilocks_min': 58, 'labor_goldilocks_min': 55, 'infl_goldilocks_max': 55,
        'infl_disinflation_max': 45, 'growth_disinflation_min': 50,
    },
    # --- 波动率 cross-asset 中性/压力阈值 (norm, stress) ---
    'vol_vix_norm':        {'value': 15,      'unit': 'pt', 'meaning': 'VIX 中性线'},
    'vol_vix_stress':      {'value': 20,      'unit': 'pt', 'meaning': 'VIX 压力线'},
    'vol_move_norm':       {'value': 90,      'unit': 'pt', 'meaning': 'MOVE 中性线'},
    'vol_move_stress':     {'value': 120,     'unit': 'pt', 'meaning': 'MOVE 压力线'},
    'vol_ovx_norm':        {'value': 35,      'unit': 'pt', 'meaning': 'OVX 中性线'},
    'vol_ovx_stress':      {'value': 50,      'unit': 'pt', 'meaning': 'OVX 压力线'},
    'vol_gvz_norm':        {'value': 15,      'unit': 'pt', 'meaning': 'GVZ 中性线'},
    'vol_gvz_stress':      {'value': 25,      'unit': 'pt', 'meaning': 'GVZ 压力线'},
    'vol_vvix_norm':       {'value': 95,      'unit': 'pt', 'meaning': 'VVIX 中性线'},
    'vol_vvix_stress':     {'value': 120,     'unit': 'pt', 'meaning': 'VVIX 压力线'},
    'vol_skew_norm':       {'value': 130,     'unit': 'pt', 'meaning': 'SKEW 中性线'},
    'vol_skew_stress':     {'value': 150,     'unit': 'pt', 'meaning': 'SKEW 压力线'},
    'vol_skew_bear':       {'value': 140,     'unit': 'pt', 'meaning': 'SKEW >=140 视为尾部保护需求偏贵(bearish)'},
    'vol_ovx_vix_gap':     {'value': 8,       'unit': 'pt', 'meaning': 'OVX-VIX 剪刀差 >8pt = 油股波动率极端分化'},
    'vol_score_high':      {'value': 25,      'unit': 'pt', 'meaning': 'VIX >=25 波动率评分高位'},
    'vol_score_mid':       {'value': 18,      'unit': 'pt', 'meaning': 'VIX >=18 波动率评分中位'},
    'vol_score_low':       {'value': 15,      'unit': 'pt', 'meaning': 'VIX <15 波动率评分低位'},
    # --- 关键资产阈值警报: 市场公认关键关口, 突破 = 宏观信号确认 (2026-09-01) ---
    # dir: 'up'=上破触发 / 'down'=下破触发; 前端对距阈值 <3% 的显示"逼近"
    'asset_alerts': [
        {'key': 'dgs30',  'name': '30Y 美债收益率', 'unit': '%',  'value': 5.0,    'dir': 'up', 'label': '5% 心理关口', 'meaning': '长端财政/供给担忧确认, "higher for longer"强化'},
        {'key': 'dgs10',  'name': '10Y 美债收益率', 'unit': '%',  'value': 4.75,   'dir': 'up', 'label': '年内高点 4.75%', 'meaning': '系统性 CTA 抛售债券, 利率上行自我强化'},
        {'key': 'usdjpy', 'name': '美元/日元',      'unit': '',   'value': 160.0,  'dir': 'up', 'label': '160 干预警戒线', 'meaning': '日本央行口头/实际干预风险, 日元贬值压力极端化'},
        {'key': 'wti',    'name': 'WTI 原油',       'unit': '$',  'value': 90.0,   'dir': 'up', 'label': '$90 能源冲击线', 'meaning': '能源冲击确认, 通胀预期与利率进一步上行'},
        {'key': 'wti',    'name': 'WTI 原油',       'unit': '$',  'value': 100.0,  'dir': 'up', 'label': '$100 心理大关', 'meaning': '供给冲击极端化, 全面通胀预期重定价'},
        {'key': 'gold',   'name': '黄金',           'unit': '$',  'value': 5000.0, 'dir': 'up', 'label': '$5,000 整数关口', 'meaning': '避险/去美元化叙事强化, 实际利率见顶假设验证'},
        {'key': 'vix',    'name': 'VIX',            'unit': 'pt', 'value': 20.0,   'dir': 'up', 'label': '20 恐慌线', 'meaning': '波动率目标基金强制减仓, 系统性风险确认'},
        {'key': 'spx',    'name': '标普500',        'unit': '',   'value': 8000.0, 'dir': 'up', 'label': '8,000 整数关口', 'meaning': '牛市情绪强化, 但拥挤度同步上升'},
        {'key': 'btc',    'name': '比特币',         'unit': '$',  'value': 100000.0,'dir': 'up','label': '$100K 心理关口', 'meaning': '加密风险偏好极值, 情绪指标过热警戒'},
        {'key': 'dxy',    'name': '美元指数',       'unit': '',   'value': 100.0,  'dir': 'up', 'label': '100 心理关口', 'meaning': '美元走强确认, 压制新兴市场与大宗'},
    ],
}

def TV(key):
    """取阈值配置的数值 (value)。"""
    return THRESHOLDS[key]['value']

def _iso(d):  # '2026-07-28' 或 date → date
    return d if isinstance(d, datetime.date) else datetime.date.fromisoformat(d)

def build_fomc_timeline():
    """用官方 FOMC 日程 + 当前日期动态计算每场会议状态 (已召开/进行中/即将召开/待定)"""
    today = datetime.date.today()
    items = []
    for m in EV.get('fomc', []):
        s, e = _iso(m['start']), _iso(m['end'])
        if e < today:       status = '已召开'
        elif s <= today <= e: status = '进行中'
        else:               status = '待定'
        items.append({'date': m['start'] if m['start'] == m['end'] else f"{m['start']}~{m['end']}",
                      'event': m['label'], 'type': 'decision' if m['sep'] else 'meeting', 'status': status})
    # 标记最近一场未来会议为"即将召开"
    future = sorted([it for it in items if _iso(it['date'].split('~')[0]) > today], key=lambda it: _iso(it['date'].split('~')[0]))
    if future:
        future[0]['status'] = '即将召开'
    # Jackson Hole (主席讲话窗口)
    jh = EV.get('jackson_hole')
    if jh:
        js, je = _iso(jh['start']), _iso(jh['end'])
        if je < today:       st = '已结束'
        elif js <= today <= je: st = '进行中'
        else:                 st = '即将召开'
        items.append({'date': f"{jh['start']}~{jh['end']}", 'event': jh['label'], 'type': 'speech', 'status': st})
    items.sort(key=lambda it: _iso(it['date'].split('~')[0]))
    return items


# 下一场未来 FOMC (供利率路径 / 下一步观察动态引用, 避免硬编码日期)
# 注意：必须过滤 type 排除杰克逊霍尔等非 FOMC 事件，否则会误取 JH 日期
_NEXT_FOMC = None
for _it in build_fomc_timeline():
    if _it['type'] in ('decision', 'meeting') and _it['status'] in ('即将召开', '待定', '进行中'):
        _NEXT_FOMC = _it['date'].split('~')[0]; break
if _NEXT_FOMC:
    _fd = _iso(_NEXT_FOMC)
    _fomc_md = f'{_fd.month}月{_fd.day}日'
    _fomc_days = (_fd - datetime.date.today()).days
else:
    _fomc_md = None; _fomc_days = None

# Jackson Hole 年会动态 (避免硬编码日期导致的过期; 供 Fed 板块 whatToWatch 引用)
_jh = EV.get('jackson_hole')
if _jh:
    _jh_s, _jh_e = _iso(_jh['start']), _iso(_jh['end'])
    _jh_md = f'{_jh_s.month}月{_jh_s.day}日'
    _jh_c = _jh.get('chair_date')
    _jh_chair_md = f'{_iso(_jh_c).month}月{_iso(_jh_c).day}日' if _jh_c else None
    _jh_td = datetime.date.today()
    if _jh_e < _jh_td:            _jh_status = '已结束'
    elif _jh_s <= _jh_td <= _jh_e: _jh_status = '进行中'
    else:                         _jh_status = f'{ (_jh_s - _jh_td).days }天后'
else:
    _jh_md, _jh_chair_md, _jh_status = None, None, '即将'

def build_speeches():
    """返回真实近期讲话列表 [{date,speaker,title,url,stance}]"""
    return EV.get('speeches', []) or []

# ---------- 经济指标发布日程 (最新/下次公布, 按发布频率规律推算) ----------
def _add_months(d, n):
    y = d.year + (d.month - 1 + n) // 12
    m = (d.month - 1 + n) % 12 + 1
    return datetime.date(y, m, 1)

def _first_friday(y, m):
    d = datetime.date(y, m, 1)
    return d + datetime.timedelta(days=(4 - d.weekday()) % 7)  # 周一=0..周五=4

def _release_on(rule, ym):
    """在 ym 所在年月, 按 rule 给出发布日"""
    y, m = ym.year, ym.month
    if len(rule) > 2 and rule[2] == 'ff':
        return _first_friday(y, m)
    if len(rule) > 2 and rule[2] == 'lbd':
        # 月末最后工作日 (BEA PCE/GDP 等通常在参考月+1月的最后工作日附近发布)
        last_day = calendar.monthrange(y, m)[1]
        d = datetime.date(y, m, last_day)
        while d.weekday() >= 5:  # 周六=5, 周日=6 → 往前推到周五
            d -= datetime.timedelta(days=1)
        return d
    day = rule[2] if (len(rule) > 2 and isinstance(rule[2], int)) else 28
    last = calendar.monthrange(y, m)[1]
    return datetime.date(y, m, min(day, last))

# tag → (computed.json 序列key, 频率, 发布日规则)
# 月度: 发布月 = 参考月 +1; 季度: 发布月 = 季末月 +1
RELEASE_MAP = {
    'GDP':    ('gdp', 'quarterly'),
    'CPI':    ('cpi', 'monthly', 12),
    'Core':   ('core_cpi', 'monthly', 12),
    'PCE':    ('core_pce', 'monthly', 'lbd'),
    'UNRATE': ('unrate', 'monthly', 'ff'),
    'NFP':    ('payems', 'monthly', 'ff'),
    'LPR':    ('participation', 'monthly', 'ff'),
    'Retail': ('retail', 'monthly', 15),
    'Conf':   ('umich', 'monthly', 15),
    'MfgPMI': ('mfg_pmi', 'monthly', 5),
    'SvcPMI': ('svc_pmi', 'monthly', 5),
    'SuperCore': ('supercore', 'monthly', 'lbd'),
    'Empire': ('empire', 'monthly', 15),
    'Philly': ('philly', 'monthly', 15),
}

# 经济指标 → 数据源 (机构)
SOURCE_MAP = {
    'gdp': 'BEA', 'gdp_real': 'BEA', 'pce': 'BEA', 'core_pce': 'BEA', 'pce_real': 'BEA',
    'cpi': 'BLS', 'core_cpi': 'BLS', 'unrate': 'BLS', 'payems': 'BLS', 'jolts': 'BLS',
    'claims': 'BLS', 'participation': 'BLS', 'quits_rate': 'BLS', 'wage_yoy': 'BLS',
    'retail': 'Census', 'durables': 'Census', 'housing_starts': 'Census', 'permits': 'Census',
    'umich': 'UMich', 'mich_infl': 'UMich', 'wei': 'NY Fed', 'gdpnow': 'Atlanta Fed',
    'nfci': 'Chicago Fed', 'cont_claims': 'BLS', 'cpi_energy': 'BLS', 'cpi_food': 'BLS',
    'cpi_shelter': 'BLS', 'cpi_core_svcs': 'BLS', 'cpi_core_goods': 'BLS', 'indpro': 'Fed',
    'mfg_pmi': 'S&P Global', 'svc_pmi': 'S&P Global',
    'supercore': 'BEA',       # IA001260M: PCE Services Excluding Energy & Housing (链式价格指数)
    'empire': 'NY Fed', 'philly': 'Philly Fed',
}

def release_info(tag):
    rule = RELEASE_MAP.get(tag)
    if not rule:
        return None
    ref = date_of(rule[0])          # 最新数据点的参考期 (月度=月初, 季度=季末)
    if not ref:
        return {'latest': None, 'next': None, 'estimated': True}
    ref_d = _iso(ref)
    freq = rule[1]
    today = datetime.date.today()
    # 策展真实发布日优先 (economic_releases.json 的 releaseDate, 数据驱动覆盖规则近似日)
    # 惰性读取: release_info 可能早于 _ER_BY_TAG 定义被调用 (如指标卡构建), 此时回退规则推算
    _er = (globals().get('_ER_BY_TAG') or {}).get(tag) or {}
    if _er.get('releaseDate'):
        latest = _iso(_er['releaseDate'])
    else:
        latest = _release_on(rule, _add_months(ref_d, 1))
        if latest > today:          # 推算的"最新"仍未来 → 回退一个周期
            latest = _release_on(rule, _add_months(latest, -1 if freq == 'monthly' else -3))
    nxt = _release_on(rule, _add_months(latest, 1 if freq == 'monthly' else 3))
    for _ in range(4):              # 保证 next 指向未来 (规则/数据滞后时顺延)
        if nxt > today:
            break
        nxt = _release_on(rule, _add_months(nxt, 1 if freq == 'monthly' else 3))
    # 官方排期优先: economic_releases.json 由 TE 日历带回的"下一场未发布日"比规则推算准。
    # 规则的两个已知偏差: (a) CPI 按"每月12日"推 → 10-12 已过而被顺延成 11-12, 官方实为 10-14;
    # (b) GDP 按"季度+3月"推 → Q2 终值之后直接跳到 12月, 而 Q3 初值官方在 10-29。
    _nr = _er.get('nextRelease')
    if _nr:
        try:
            _nrd = _iso(_nr)
            if _nrd > today:
                nxt = _nrd
        except Exception:
            pass
    return {'latest': latest.isoformat(), 'next': nxt.isoformat(), 'estimated': True}

# 实时源覆盖: Yahoo 实时序列优先于 FRED 滞后序列, 缺失时回退原 FRED 序列
_LIVE_OVERRIDE = {'wti': 'wti_rt', 'brent': 'brent_rt'}
def _live_resolve(key):
    ov = _LIVE_OVERRIDE.get(key)
    if ov and C.get(ov) is not None:
        return ov
    return key
def g(key):
    return C.get(_live_resolve(key))
def s(key):
    return RAW.get(_live_resolve(key), [])
def val(key):
    v = g(key); return v['value'] if v else None
def pct(key):
    v = g(key); return v['pct'] if v else 50
def tfm(key):
    v = g(key); return v['tf'] if v else {'d':None,'w':None,'m':None,'h6':None}
def series90(key):
    v = g(key); return v.get('series90', []) if v else []
def series30(key):
    v = g(key); return v.get('series30', []) if v else []
def date_of(key):
    v = g(key); return v['date'] if v else None

def supercore_pce_yoy():
    """超级核心通胀同比% (BEA IA001260M: PCE服务除能源除住房, 链式价格指数 2017=100)。
    返回 [(date, yoy%), ...] 或 []。"""
    raw = {d: v for d, v in s('supercore')}
    if not raw:
        return []
    out = []
    dates = sorted(raw)
    for i, d in enumerate(dates):
        if i < 12:
            continue
        pd = dates[i - 12]  # 12 个月前同月
        lv, pv = raw[d], raw[pd]
        if pv and pv > 0:
            out.append((d, (lv / pv - 1) * 100))
    return out

def _dates_for(ref_key):
    """取参考序列最近 N 个日期作为 X 轴时间轴 (N=该序列 series90 长度)。无数据则退回索引。"""
    arr = s(ref_key)
    n = len(series90(ref_key))
    if arr:
        return [d for d, _ in arr[-n:]]
    return list(range(n))

def _align_to_dates(key, labels, scale=1.0, digits=2):
    """把 RAW[key] 时间序列按 labels 日期做前向填充对齐(取不超过该日期的最新值),
    用于周度序列(WALCL/resbal)对齐到日度 TGA 日期轴。"""
    arr = s(key)
    if not arr:
        return [None] * len(labels)
    ds = sorted({d: v for d, v in arr})  # 唯一日期升序
    vals = {d: v for d, v in arr}
    from bisect import bisect_left
    out = []
    for d0 in labels:
        i = bisect_left(ds, d0)
        if i == 0:
            # 早于最早观测, 借用最早值(避免新数据起始段为空)
            d = ds[0]
        else:
            d = ds[i - 1]
        v = vals.get(d)
        if v is None:
            out.append(None)
        else:
            out.append(round(v * scale, digits))
    return out

# ---------- 格式化工具 ----------
def f2(x):  return f'{x:.2f}' if isinstance(x,(int,float)) else '—'
def f1(x):  return f'{x:.1f}' if isinstance(x,(int,float)) else '—'

def bp(x, unit='bp'):
    """x 已是 bp (或百分点*100). 输出 +4.0bp / -2bp / 0bp"""
    if x is None: return '—'
    if abs(x) < 0.05: return '0bp'
    sgn = '+' if x > 0 else ''
    return f'{sgn}{x:.1f}{unit}'.replace('.0'+unit, unit)

def pctpt(x):  # 变化以百分点表示 (如 CPI +0.1pt)
    if x is None: return '—'
    if abs(x) < 0.005: return '0pt'
    sgn = '+' if x > 0 else ''
    return f'{sgn}{x:.1f}pt'.replace('.0pt','pt')

def ret(x):  # 收益率/涨跌幅 % (已是百分比)
    if x is None: return '—'
    if abs(x) < 0.005: return '0.0%'
    sgn = '+' if x > 0 else ''
    return f'{sgn}{x:.2f}%'

def comma(x, dec=2):
    if x is None: return '—'
    return f'{x:,.{dec}f}'

def dir_of(chg):
    if chg is None: return 'neutral'
    if chg > 0: return 'up'
    if chg < 0: return 'down'
    return 'neutral'

# 指标信号: 由方向(数据驱动)推导 bullish/bearish/mixed, 彻底消除预置叙事
#   up_is_good=True  -> 上升=利好(如准备金/非农/零售/消费者信心)
#   up_is_good=False -> 上升=利空(如利差走阔/通胀/失业率/QT缩表/SOFR上行)
def _msig(d, up_is_good=True):
    if d == 'up':   return 'bullish' if up_is_good else 'bearish'
    if d == 'down': return 'bearish' if up_is_good else 'bullish'
    return 'mixed'

def _confidence(signal, *flags):
    """由信号清晰度 + 关键数据可用性推导 regime 置信度。
    过半关键输入缺失 -> 低置信; 信号混杂 -> 中等置信; 信号一致且数据过半可用 -> 高置信。"""
    n = len(flags)
    if n == 0:
        return '中等置信'
    avail = sum(1 for f in flags if f)
    if avail <= n // 2:
        return '低置信'
    return '高置信' if signal != 'mixed' else '中等置信'

# 利率类: 原始是百分数, tf 是百分点差 -> 转 bp 需 *100
def rate_val_str(key):
    return f2(val(key)) + '%'
def rate_chg_bp(key):       # 日变化(bp)
    return bp(round((tfm(key).get('d') or 0)*100, 1))
def rate_changes(key):      # d/w/m/h6 都 *100 转 bp
    t = tfm(key)
    return {k: (round((t.get(k) or 0)*100,1) if t.get(k) is not None else None) for k in ('d','w','m','h6')}

# ---------- SOFR-IORB 利差: 必须按两序列的"共同最新交易日"取值 ----------
# FOMC 决议日 IORB 次日即跳 (如 2026-09-17 3.65 → 3.90%), 而 SOFR 常滞后 1-2 个工作日。
# 若各自取最新值直接相减, 会得到 -26bp 这类伪利差 (真实值约 -1bp), 既误导"融资充裕度"判断,
# 又污染 LPI 融资确认分项与 riskScore。改用共同交易日对齐法 (与 gold/BTC 对比图同一约定):
# 取日期交集, 免前向填充, 天然对齐; SOFR 追上后利差自动回到真实值。
def _aligned_spread_series(ka, kb):
    a = {d: v for d, v in s(ka)}
    b = {d: v for d, v in s(kb)}
    return [(d, round(a[d] - b[d], 6)) for d in sorted(set(a) & set(b))]

_sofr_iorb_series = _aligned_spread_series('sofr', 'iorb')
_sofr_iorb_gap = _sofr_iorb_series[-1][1] if _sofr_iorb_series else None
_sofr_iorb_asof = _sofr_iorb_series[-1][0] if _sofr_iorb_series else None
_sofr_iorb_str = bp(_sofr_iorb_gap * 100) if _sofr_iorb_gap is not None else '—'

def _spread_tf(series, off):
    """与 build_data.tf 同口径的位置偏移变化 (d=1/w=5/m=21/h6=126)。"""
    if not series or len(series) <= off:
        return None
    return round(series[-1][1] - series[-1 - off][1], 6)

_sofr_iorb_tf = ({k: _spread_tf(_sofr_iorb_series, o) for k, o in (('d', 1), ('w', 5), ('m', 21), ('h6', 126))}
                 if _sofr_iorb_series else {'d': None, 'w': None, 'm': None, 'h6': None})

# 两条序列各自的"最近观测日": SOFR 由 NY Fed 次日发布, 决议日 IORB 先跳而 SOFR 仍停在决议前,
# 需要把这个滞后如实交代给用户 (否则卡片上 3.64% vs 3.90% 看起来像利差 -26bp 的假象)。
_sofr_last_date = s('sofr')[-1][0] if s('sofr') else None
_iorb_last_date = s('iorb')[-1][0] if s('iorb') else None
def _md(d):  # '2026-09-17' → '09/17'
    return (d[5:7] + '/' + d[8:10]) if (d and len(d) >= 10) else (d or '—')

def _spread_pct(series, window=252):
    """利差序列自身的历史分位 (0-100)。**不可复用 pct('sofr')** —— 那算的是 SOFR 利率水平的分位。"""
    if not series:
        return None
    vals = [v for _, v in series][-window:]
    if len(vals) < 2:
        return None
    cur = vals[-1]
    return round(100.0 * sum(1 for v in vals if v <= cur) / len(vals))

def _spread_spark(series, n=30):
    """利差序列最近 n 个观测 (bp)。**不可复用 series30('sofr')** —— 那画的是 SOFR 价格而非利差。"""
    if not series:
        return []
    return [round(v * 100, 1) for _, v in series[-n:]]

# 利差自身的分位 / 迷你走势 (流动性板块 SOFR-IORB 卡片使用)
_sofr_iorb_pct = _spread_pct(_sofr_iorb_series)
_sofr_iorb_spark = _spread_spark(_sofr_iorb_series)

# 资产类: tf 已是 % 变化
def asset_val_str(key, dec=2, money=''):
    return (money + comma(val(key), dec)) if money else comma(val(key), dec)
def asset_changes(key):
    t = tfm(key)
    return {k: (round(t.get(k),2) if t.get(k) is not None else None) for k in ('d','w','m','h6')}

# 级别类 (指数/美元万亿等): 原始数值, 日变化用绝对差
def lvl_changes(key, scale=1.0, unit=''):
    """scale: 把 raw 差乘到目标单位. 如 walcl $M -> $B: scale=1/1000"""
    t = tfm(key)
    out = {}
    for k in ('d','w','m','h6'):
        v = t.get(k)
        if v is None: out[k] = None
        else:
            out[k] = round(v*scale, 2)
    return out

def cell(key, k, scale=1/1000):
    v = tfm(key).get(k)
    if v is None: return '—'
    sign = '-' if v < 0 else '+'
    return f'{sign}${comma(abs(v)*scale,0)}B'

# 从 raw 序列算同比 (YoY) —— 用于 CPI/PCE/GDP 等价格/水平序列
def yoy(key, days_back=365):
    arr = s(key)
    if len(arr) < 5: return None
    # 找到日期最接近 (最新日期 - days_back) 的点
    latest = arr[-1][0]
    latest_d = datetime.date.fromisoformat(latest)
    target = latest_d - datetime.timedelta(days=days_back)
    best = None; best_diff = 9999
    for d, v in arr:
        diff = abs((datetime.date.fromisoformat(d) - target).days)
        if diff < best_diff:
            best_diff = diff; best = v
    if best in (None,0): return None
    cur = arr[-1][1]
    return (cur/best - 1)*100

def mom_level(key):
    """相邻两期水平差 (用于非农/Payrolls)"""
    arr = s(key)
    if len(arr) < 2: return None
    return arr[-1][1] - arr[-2][1]

def _yoy_at(arr, idx, days_back=365):
    """在 arr[idx] 时点计算同比 (与该时点-365天最近的点比较)"""
    if idx < 1 or idx >= len(arr): return None
    d0, v0 = arr[idx]
    target = datetime.date.fromisoformat(d0) - datetime.timedelta(days=days_back)
    best = None; best_diff = 9999
    for d, v in arr[:idx]:
        diff = abs((datetime.date.fromisoformat(d) - target).days)
        if diff < best_diff:
            best_diff = diff; best = v
    # 最近匹配点距目标不得超过120天, 否则视为无对应基期
    if best in (None, 0) or best_diff > 120 or v0 is None: return None
    return (v0 / best - 1) * 100

def yoy_series(key, n=10, days_back=365):
    """返回最近 n 个点 [(date, yoy%), ...], 跳过无法计算的点"""
    arr = s(key)
    out = []
    for i in range(max(1, len(arr) - n * 2), len(arr)):
        y = _yoy_at(arr, i, days_back)
        if y is not None:
            out.append((arr[i][0], round(y, 2)))
    return out[-n:]

def mom_pct_series(key, n=6):
    """最近 n 期环比% [(date, pct), ...]"""
    arr = s(key)
    out = []
    for i in range(1, len(arr)):
        prev = arr[i-1][1]
        if prev:
            out.append((arr[i][0], round((arr[i][1] / prev - 1) * 100, 2)))
    return out[-n:]

def diff_series(key, n=6):
    """最近 n 期水平差 [(date, diff), ...] (用于非农月增K)"""
    arr = s(key)
    out = []
    for i in range(1, len(arr)):
        out.append((arr[i][0], round(arr[i][1] - arr[i-1][1], 1)))
    return out[-n:]

def qlabel(d):
    """'2026-04-01' -> '26Q2'"""
    y, m = int(d[:4]), int(d[5:7])
    return f'{y % 100}Q{(m - 1) // 3 + 1}'

def mlabel(d):
    """'2026-06-01' -> '6月' """
    return f'{int(d[5:7])}月'

def wk(key, scale=1/1000, suffix='/周'):
    """周变化字符串, 处理 None; scale: 原始差 -> 目标单位 (如 $M->$B: 1/1000)"""
    v = tfm(key).get('w')
    if v is None: return '—'
    sign = '-' if v < 0 else '+'
    return f'{sign}${comma(abs(v)*scale,0)}B{suffix}'

# —— Phase1-3: 新辅助函数 ——
def raw_calc_pct(key, back):
    """从 raw_series 直接算百分比变化 (用于低频序列)"""
    arr = s(key)
    if len(arr) < back + 1: return None
    prev = arr[-1 - back][1]
    if not prev: return None
    return round((arr[-1][1] / prev - 1) * 100, 2)

def raw_calc_diff(key, back):
    """从 raw_series 直接算差值"""
    arr = s(key)
    if len(arr) < back + 1: return None
    return round(arr[-1][1] - arr[-1 - back][1], 4)

def hist_pct_rank(key, low_periods=252):
    """从 raw_series 计算历史分位 (与 buid_data 的 percentile 一致但用 raw)"""
    arr = s(key)
    vals = [v for _, v in arr[-low_periods:]]
    if len(vals) < 5: return 50
    cur = vals[-1]
    rank = sum(1 for v in vals if v <= cur)
    return round(rank / len(vals) * 100)

def hist_median(key, window=1000):
    """从 raw_series 计算历史中位数"""
    arr = s(key)
    vals = sorted([v for _, v in arr[-window:]])
    if not vals: return None
    n = len(vals)
    return round((vals[n//2] + vals[(n-1)//2]) / 2, 3) if n > 1 else vals[0]

def hist_p10(key, window=1000):
    """从 raw_series 计算历史 P10 (最紧10%分位)"""
    arr = s(key)
    vals = sorted([v for _, v in arr[-window:]])
    if len(vals) < 10: return None
    return round(vals[int(len(vals) * 0.1)], 3)

def sahm_rule():
    """Sahm Rule: unrate 3M均值 - min(unrate over 12M). > 0.5 = 衰退信号"""
    arr = s('unrate')
    if len(arr) < 13: return {'value': None, 'triggered': False}
    vals = [v for _, v in arr]
    latest_3m = sum(vals[-3:]) / 3
    min_12m = min(vals[-12:])
    value = round(latest_3m - min_12m, 2)
    return {'value': value, 'triggered': value > TV('sahm_rule'), 'threshold': TV('sahm_rule')}

def infl_annualized(key, months=3):
    """核心CPI 3/6月年化环比"""
    arr = s(key)
    n = months
    if len(arr) < n + 1: return None
    # 从相邻月度水平值计算年化率
    v_now = arr[-1][1]
    v_prev = arr[-1 - n][1]
    if not v_prev: return None
    ratio = v_now / v_prev
    annualized = (ratio ** (12 / n) - 1) * 100
    return round(annualized, 2)

def wage_inflation_gap():
    """时薪同比 vs 核心服务CPI——工资-通胀螺旋验证"""
    # ⚠️ 同比必须用 yoy()(按日期就近匹配), 不能用 raw_calc_pct(k,12)(按索引回退 12 期):
    #    CPI 系列缺 2025-10(BLS 因政府停摆未发布), 索引回退会落到 2025-08,
    #    把核心服务同比从真实的 3.16% 抬成 3.40%, 工资-通胀差随之从 -0.14pt 变成 -0.38pt。
    wage = yoy('wage_yoy')
    svcs_yoy = yoy('cpi_core_svcs')
    if wage is None or svcs_yoy is None: return None
    return round(wage - svcs_yoy, 2)

# 信用: 从 raw_series 计算真实历史中位和 P10
_credit_hist = {}
for k in ['aaa','aa','a','bbb','bb','b','ccc']:
    _credit_hist[k] = {'median': hist_median(k), 'p10': hist_p10(k)}
_credit_ladder_median = [_credit_hist.get(r, {}).get('median') for r in ['aaa','aa','a','bbb','bb','b','ccc']]
_credit_ladder_p10 = [_credit_hist.get(r, {}).get('p10') for r in ['aaa','aa','a','bbb','bb','b','ccc']]
_credit_fallback_median = [0.55, 0.75, 1.0, 1.5, 3.0, 5.5, 12.0]
_credit_fallback_p10 = [0.30, 0.40, 0.55, 0.80, 1.5, 2.8, 5.0]
for i in range(7):
    if _credit_ladder_median[i] is None and i < len(_credit_fallback_median):
        _credit_ladder_median[i] = _credit_fallback_median[i]
    if _credit_ladder_p10[i] is None and i < len(_credit_fallback_p10):
        _credit_ladder_p10[i] = _credit_fallback_p10[i]

# 信用违约率(真实)
_default_rate_val = val('default_rate')
_default_rate_pct = hist_pct_rank('default_rate')
_default_rate_display = (f'{_default_rate_val:.1f}%' + (f' (分位 {_default_rate_pct})' if _default_rate_pct else '')) if _default_rate_val else '3.2% (估算)'

# 衰退仪表盘各信号最新值
_sahm = sahm_rule()
v_t10y3m = val('t10y3m')
_t10y3m_val = v_t10y3m if v_t10y3m is not None else (round((val('dgs10') - val('dgs3mo')) * 100, 1) if val('dgs10') and val('dgs3mo') else None)
v_stlfsi = val('stlfsi')
_recession_p = val('recession_prob')

def wk_dict(key, scale=1/1000):
    """各尺度变化 dict (字符串), 处理 None"""
    out = {}
    for k in ('d','w','m','h6'):
        v = tfm(key).get(k)
        if v is None: out[k] = '—'
        else:
            sign = '-' if v < 0 else '+'
            out[k] = f'{sign}${comma(abs(v)*scale,0)}B'
    return out

# 30Y 主源解析: Yahoo ^TYX (实时) 优先, FRED DGS30 回退 (多源交叉校验)
_30y_key = 'tyx' if val('tyx') is not None else 'dgs30'

# 收益率曲线: 用 raw 序列取最新/一个月前/一年前
MATS = [('1M','dgs1mo'),('3M','dgs3mo'),('6M','dgs6mo'),('1Y','dgs1'),('2Y','dgs2'),
        ('3Y','dgs3'),('5Y','dgs5'),('7Y','dgs7'),('10Y','dgs10'),('20Y','dgs20'),('30Y',_30y_key)]
def curve_snapshot(offset=0):
    out = []
    for _, key in MATS:
        arr = s(key)
        if not arr or len(arr) <= offset: out.append(None)
        else: out.append(round(arr[-1-offset][1], 2))
    return out
def curve_date(offset=0):
    key = MATS[0][1]
    arr = s(key)
    return arr[-1-offset][0] if arr and len(arr) > offset else None

# ---------- 构建各板块 ----------
DATA = {}
# 数据截至日: 取关键日度/月度序列的最新数据点日期 (SPX/10Y/CPI), 通常比运行时刻慢1-2天
_dates = [d for d in (date_of('spx'), date_of('dgs10'), date_of('cpi')) if d]
DATA['meta'] = {
    'lastUpdated': f'{GEN_DATE} {GEN_TIME} (官方数据, 自动更新)',
    'dataAsOf': max(_dates) if _dates else None,
    'dataSource': 'FRED / U.S. Treasury FiscalData / NY Fed / Yahoo Finance',
    'marketNote': '数值来自官方公开源, 每日自动重算; 月/半年变化受数据频率限制可能为 None'
}

# ====== 结构广度 / 资本分配容忍度 (2026-10-23 新增) ======
# 结构链: 承载「市场结构领先指数」——新高新低 + MA50 广度 + 20日涨跌比 + ROE 质量多空
# 信用链子信号: 资本分配容忍度——CCC-HY 分层 / BBB-IG / 10Y 成本 / LQD 盈亏
try:
    sys.path.insert(0, str(SCRIPT_DIR))
    import structure as ST
except Exception as _e:
    ST = None
    print(f'[gen_datajs] structure.py 载入失败: {_e}', file=sys.stderr, flush=True)

_QUALITY_MAP = {}
def _collect_quality(node):
    if isinstance(node, dict):
        for _c in (node.get('companies') or []):
            if isinstance(_c, dict):
                _k, _roe = _c.get('key'), _c.get('roe')
                if _k and _roe is not None and _k not in _QUALITY_MAP:
                    try:
                        _QUALITY_MAP[_k] = float(_roe)
                    except Exception:
                        pass
        for _v in node.values():
            _collect_quality(_v)
    elif isinstance(node, list):
        for _v in node:
            _collect_quality(_v)
_collect_quality(AIC)

if ST:
    _BREADTH = ST.build_breadth(RAW, _QUALITY_MAP)
    _CATI = ST.capital_allocation(RAW)
else:
    _BREADTH = {'ok': False, 'reason': 'structure.py 未载入', 'score': None, 'legs': {}}
    _CATI = {'ok': False, 'reason': 'structure.py 未载入', 'score': None, 'legs': {}}
print(f'[gen_datajs] breadth={_BREADTH.get("score")} cati={_CATI.get("score")}',
      file=sys.stderr, flush=True)

# 指数压力: 距 252 日高点的回撤, 15% 回撤记满 100 (与 backtest_leadlag.py 同定义)
_spx_arr = [x[1] for x in (RAW.get('spx') or []) if x[1] is not None]
if len(_spx_arr) >= 30:
    _spx_hi = max(_spx_arr[-252:])
    _spx_dd = (1 - _spx_arr[-1] / _spx_hi) * 100.0 if _spx_hi else 0.0
    _INDEX_STRESS = max(0.0, min(100.0, _spx_dd / 15.0 * 100.0))
else:
    _spx_hi, _spx_dd, _INDEX_STRESS = None, None, None

# 全局 regime (汇总关键真实值)
v_dgs10 = val('dgs10'); v_wti = val('wti'); v_ccc = val('ccc'); v_hy = val('hy')
v_vix = val('vix'); v_tga = val('tga'); v_netliq = val('netliq')
# 全局 risk regime 由多指标阈值合成 (避免预置叙事)
_v2 = val('dgs2')
_g_spread = (v_dgs10 - _v2)*100 if (v_dgs10 is not None and _v2 is not None) else None
_g_score = 0
if _g_spread is not None:
    _g_score += 1 if _g_spread < 0 else -1          # 曲线倒挂=衰退风险
_g_score += 1 if (v_vix or 0) > 25 else (-1 if (v_vix or 0) < 15 else 0)
_g_nfci = val('nfci')
_g_score += 1 if (_g_nfci or 0) > 0 else (-1 if (_g_nfci or 0) < 0 else 0)
_g_hy_pct = pct('hy')
_g_score += 1 if (_g_hy_pct or 0) > 70 else (-1 if (_g_hy_pct or 0) < 30 else 0)
# 结构广度: 内部结构是否确认指数 —— 承载「市场结构领先指数」这一链
_g_breadth = _BREADTH.get('score')
if _g_breadth is not None:
    _g_score += 1 if _g_breadth < 35 else (-1 if _g_breadth >= 60 else 0)
_g_signal = 'risk-off' if _g_score >= 2 else ('risk-on' if _g_score <= -2 else 'mixed')
_g_name = '风险规避' if _g_signal == 'risk-off' else ('风险偏好' if _g_signal == 'risk-on' else '多空交织')
DATA['globalRegime'] = {
    'name': _g_name,
    'signal': _g_signal,
    'confidence': _confidence(_g_signal, _g_spread is not None, v_vix is not None, _g_nfci is not None, v_hy is not None),
    'breadth': _BREADTH,
    'description': f'10Y 美债 {f2(v_dgs10)}% 处于近一年 {pct("dgs10")} 分位, 长端利率是本周资产重定价的核心变量; 信用市场内部已分层——CCC 利差 {f2(v_ccc)}% (分位 {pct("ccc")}), 而 HY 整体 {f2(v_hy)}%。油价 (WTI {f2(v_wti)}) 与波动率 (VIX {f2(v_vix)}) 当前处于"利率驱动的资产分化"阶段。'
                   + (f' 结构广度 {_g_breadth:.0f}/100: {_BREADTH.get("verdict","")}' if _g_breadth is not None else '')
}

# ====== 大类资产 ======
# 真实相关性矩阵: 共同交易日日度收益的 Pearson 相关
def daily_ret_map(key, n=120):
    arr = s(key)[-(n + 1):]
    out = {}
    for i in range(1, len(arr)):
        prev = arr[i - 1][1]
        if prev:
            out[arr[i][0]] = arr[i][1] / prev - 1
    return out

def corr_pair(xs, ys):
    m = len(xs)
    if m < 5: return None
    mx = sum(xs) / m; my = sum(ys) / m
    cov = sum((x - mx) * (y - my) for x, y in zip(xs, ys))
    vx = sum((x - mx) ** 2 for x in xs); vy = sum((y - my) ** 2 for y in ys)
    if vx == 0 or vy == 0: return None
    return cov / (vx ** 0.5 * vy ** 0.5)

CORR_KEYS = [('SPX','spx'), ('TLT','tlt'), ('Gold','gold'), ('WTI','wti'), ('DXY','dxy'), ('BTC','btc'), ('Copper','copper'), ('ETH','eth')]
_rets = {k: daily_ret_map(k) for _, k in CORR_KEYS}
_common = None
for _, k in CORR_KEYS:
    _common = set(_rets[k]) if _common is None else (_common & set(_rets[k]))
_corr_dates = sorted(_common)[-60:] if _common else []
corr_matrix = []
for _, k1 in CORR_KEYS:
    row = []
    for _, k2 in CORR_KEYS:
        r = corr_pair([_rets[k1][d] for d in _corr_dates], [_rets[k2][d] for d in _corr_dates])
        row.append(round(r, 2) if r is not None else None)
    corr_matrix.append(row)
# 股债/油股真实相关 (用于 note)
def _cm(a, b):
    i = [k for _, k in CORR_KEYS].index(a); j = [k for _, k in CORR_KEYS].index(b)
    return corr_matrix[i][j]
spx_tlt_corr = _cm('spx', 'tlt'); spx_wti_corr = _cm('spx', 'wti')

# 趋势含义 (基于方向自动生成)
def trend_meaning(name, ch):
    d,w,m,h6 = ch['d'],ch['w'],ch['m'],ch['h6']
    if None not in (w,m,h6):
        if w>0 and m>0 and h6>0: return f'半年 +{h6:.0f}% 的上升趋势中, 近月 +{m:.0f}% 仍在加速'
        if w<0 and m<0 and h6>0: return f'半年 +{h6:.0f}% 但近月 {m:.0f}% 回调——趋势内修正'
        if w>0 and m<0: return f'半年 {h6:+.0f}% 但近月转弱——底部可能形成'
        if w<0 and m>0: return f'半年 {h6:+.0f}% 但近周转弱——顶部预警'
    return '多尺度方向不一, 趋势不明'

def _build_us_indices_chart():
    """构建美股指数 + 加密货币走势图数据 (归一化至起点=0%, 即累计收益率)。
    数据源优先级: Yahoo 实时 > FRED 滞后。取最近 ~500 个交易日(约2年)。
    X轴改为时间轴(日期)。含 rawSeries/rawNums 供前端 tooltip 时间点值显示与区间滑块重新归一化。"""
    indices = [
        ('标普500', 'spx'), ('纳斯达克100', 'ndx'),
        ('道琼斯', 'dji_yahoo' if s('dji_yahoo') else 'dji'),
        ('罗素2000', 'rut'), ('费城半导体', 'sox'),
        ('比特币', 'btc'), ('以太坊', 'eth'),
    ]
    raw_series = {}
    for name, key in indices:
        arr = s(key)
        if arr:
            raw_series[name] = [(d, v) for d, v in arr]
    if len(raw_series) < 3:
        return {'labels': [], 'series': {}, 'note': '数据不足'}
    # 用参考序列(spx 优先)的日期作为 X 轴时间轴, 其他序列按日期对齐(加密资产周末无指数点位→None)
    ref_name = '标普500' if '标普500' in raw_series else list(raw_series.keys())[0]
    ref_dates = [d for d, _ in raw_series[ref_name]]
    take = min(500, len(ref_dates))
    dates = ref_dates[-take:]
    series, rawSeries, rawNums = {}, {}, {}
    for name, key in indices:
        if name not in raw_series:
            continue
        m = dict(raw_series[name])
        vals = [m.get(d) for d in dates]
        rawNums[name] = vals
        fmt_vals = []
        for v in vals:
            if v is None:
                fmt_vals.append(None)
            elif name in ('比特币', '以太坊'):
                fmt_vals.append('$' + format(int(round(v)), ','))
            else:
                fmt_vals.append(format(round(v), ','))
        rawSeries[name] = fmt_vals
        base = next((v for v in vals if v), None)
        if base and base != 0:
            # 归一化至累计收益率(起点=0%), 而非起点=100
            series[name] = [round((x / base - 1) * 100, 2) if x else None for x in vals]
    return {'labels': dates, 'series': series, 'rawSeries': rawSeries, 'rawNums': rawNums,
            'note': f'累计涨跌(起点=0%) · 近{take}个交易日 · 美股五大指数 + 比特币/以太坊'}

def _build_cb_purchases_chart():
    """构建央行净购金走势图 (WGC 季度数据, 含季度净购金柱 + 12 个月滚动累计线)。
    数据源: WGC_CB_PURCHASES_TONNES 策展常量 (季度更新, 来源 worldgoldcouncil.org)。"""
    if not WGC_CB_PURCHASES_TONNES:
        return {'labels': [], 'series': {}, 'note': '数据不足'}
    dates = [d for d, _ in WGC_CB_PURCHASES_TONNES]
    tonnes = [t for _, t in WGC_CB_PURCHASES_TONNES]
    # 12 个月滚动累计 (4 个季度滚动和)
    roll = []
    for i in range(len(tonnes)):
        win = tonnes[max(0, i - 3):i + 1]
        roll.append(round(sum(win), 1))
    latest_t = tonnes[-1]
    latest_q = dates[-1]
    yoy = (latest_t - tonnes[-5]) if len(tonnes) >= 5 else None
    return {
        'labels': dates,
        'series': {
            '季度净购金(吨)': [round(t, 1) for t in tonnes],
            '12个月滚动累计(吨)': roll,
        },
        'current': {'latest': latest_t, 'date': latest_q, 'yoy': yoy},
        'note': (f'WGC 季度央行净购金(吨) · 最新 {latest_q}: {latest_t:.0f} 吨, '
                 f'同比 {yoy:+.0f} 吨' if yoy is not None else
                 f'WGC 季度央行净购金(吨) · 最新 {latest_q}: {latest_t:.0f} 吨'),
        'source': 'World Gold Council · Gold Demand Trends',
    }


def _build_treasury_auctions(auct):
    """把 Treasury Fiscal Data 的拍卖结果 blob 转成利率板块展示结构。
    返回: { asOf, source, note, table[], curve{labels,nominal,tips}, history{labels,series} } 或 None。
    表格列: 期限/类型/拍卖日/中标利率/较前次Δbp/投标倍数/间接认购%/发行量/重开发行。
    曲线: 各期限最新拍卖中标利率 (名义 + TIPS 实利率)。
    历史: 2Y/5Y/10Y/30Y 拍卖中标利率, 对齐到共同拍卖日期轴 (spanGaps)。"""
    if not auct or not auct.get('tenors'):
        return None
    tenors = auct['tenors']
    table = []
    for t in tenors:
        L = t['latest']
        chg = L.get('change_bp')
        table.append({
            'label': t['label'], 'type': t['type'], 'date': L['date'],
            'rate': f2(L['rate']) + '%',
            'rateType': ('投资利率' if L['rate_type'] == 'investment' else '中标收益率'),
            'changeBp': {'text': (f'{chg:+.1f}bp' if chg is not None else '—'),
                         'dir': ('up' if (chg or 0) > 0 else ('down' if (chg or 0) < 0 else 'neutral'))},
            'bidToCover': (f"{L['bid_to_cover']:.2f}" if L.get('bid_to_cover') is not None else '—'),
            'indirectPct': (f"{L['indirect_pct']:.1f}%" if L.get('indirect_pct') is not None else '—'),
            'offeringB': (f"${L['offering_b']:.0f}B" if L.get('offering_b') is not None else '—'),
            'reopening': bool(L.get('reopening')),
        })
    # 拍卖收益率曲线: 名义 + TIPS 实利率 (与 tenor 顺序对齐, TIPS 仅在 5/10/30 位置有值)
    curve_labels = [t['label'] for t in tenors]
    curve_nom = [round(t['latest']['rate'], 3) if t['group'] != 'tips' else None for t in tenors]
    curve_tips = [round(t['latest']['rate'], 3) if t['group'] == 'tips' else None for t in tenors]
    # 拍卖历史: 2Y/5Y/10Y/30Y 对齐共同日期轴
    HIST_KEYS = ['auct_2y', 'auct_5y', 'auct_10y', 'auct_30y']
    hmap = {t['key']: t for t in tenors}
    union = []
    for k in HIST_KEYS:
        if k in hmap:
            for h in hmap[k]['history']:
                if h['date'] not in union:
                    union.append(h['date'])
    union.sort()
    hist_series = {}
    for k in HIST_KEYS:
        if k not in hmap:
            continue
        hm = {h['date']: round(h['rate'], 3) for h in hmap[k]['history']}
        hist_series[hmap[k]['label']] = [hm.get(d) for d in union]
    return {
        'asOf': auct.get('as_of'),
        'source': auct.get('source'),
        'note': auct.get('note'),
        'table': table,
        'curve': {'labels': curve_labels, 'nominal': curve_nom, 'tips': curve_tips},
        'history': {'labels': union, 'series': hist_series},
    }


def _build_labor_triangle():
    """劳动力市场 '需求-供给-价格' 三角框架图表数据 (近 3 年月度, 9 序列, 3 panel)。
    便于观察三个维度的中长期趋势与交叉信号。"""
    ref = s('unrate')
    if not ref:
        return {'labels': [], 'panels': {}, 'note': '数据不足'}
    months = {}
    for d, v in ref:
        if v is None: continue
        months[d[:7]] = d
    ref_dates = sorted(months.values())[-36:]

    def _align_level(key, scale=1):
        m = {}
        for d, v in s(key):
            if v is None: continue
            m.setdefault(d[:7], (d, v))
        return [m.get(rd[:7], (None, None))[1] * scale if m.get(rd[:7]) else None for rd in ref_dates]

    def _align_monthly_mean(key):
        weekly = {}
        for d, v in s(key):
            if v is None: continue
            weekly.setdefault(d[:7], []).append(v)
        out = []
        for rd in ref_dates:
            vs = weekly.get(rd[:7], [])
            out.append(round(sum(vs) / len(vs)) if vs else None)
        return out

    def _align_mom(key):
        items = [(d, v) for d, v in s(key) if v is not None]
        out = []
        for i in range(1, len(items)):
            out.append((items[i][0], items[i][1] - items[i - 1][1]))
        m = {}
        for d, v in out:
            m.setdefault(d[:7], (d, v))
        return [m.get(rd[:7], (None, None))[1] for rd in ref_dates]

    # 工资 - 通胀差 = 时薪同比 - CPI 同比
    # 注意: raw 'wage_yoy' 实际是 CES0500000003 平均时薪水平($/hr), 需先用 yoy_series 换算成同比%
    wage_yoy_series_raw = yoy_series('wage_yoy', 40)   # [(date, 同比%), ...]
    wage_m = {}
    for d, v in wage_yoy_series_raw:
        if v is not None: wage_m.setdefault(d[:7], v)
    cpi_arr = [(d, v) for d, v in s('cpi_nsa') if v is not None]  # 工资-通胀差: 同比用 NSA 官方口径
    # ⚠️ 基期必须按"12 个月前同一月"取, 不能用索引 i-12: CPI 系列缺 2025-10(BLS 政府停摆
    #    未发布), 索引回退会让 2025-11 及之后的每个点都落到再前一个月, 整条序列系统性偏高
    #    (2026-09 会拿 2025-08 当基期: 3.86% vs 真实 3.74%)。
    _cpi_by_ym = {d[:7]: v for d, v in cpi_arr}
    cpi_yoy_by_month = {}
    for d, v in cpi_arr:
        _base = _cpi_by_ym.get(f'{int(d[:4]) - 1}-{d[5:7]}')
        if _base:
            cpi_yoy_by_month[d[:7]] = (v / _base - 1) * 100
    wage_yoy_monthly = []
    wage_minus = []
    for rd in ref_dates:
        w = wage_m.get(rd[:7])
        c = cpi_yoy_by_month.get(rd[:7])
        wage_yoy_monthly.append(w)
        if w is not None and c is not None:
            wage_minus.append(round(w - c, 2))
        else:
            wage_minus.append(None)

    panels = {
        'demand': {
            'title': '需求 Demand',
            'series': {
                'JOLTS 职位空缺(百万)': _align_level('jolts', 1/1000),
                '非农就业(月增, K)': _align_mom('payems'),
                '初请失业金(月均, K)': _align_monthly_mean('claims'),
            },
            'colors': {'JOLTS 职位空缺(百万)': '#4361ee',
                       '非农就业(月增, K)': '#10b981',
                       '初请失业金(月均, K)': '#f59e0b'},
            'interpretation': '需求走弱 → JOLTS 下降、非农降温、初请走高, 为美联储转向鸽派提供依据。',
        },
        'supply': {
            'title': '供给 Supply',
            'series': {
                '劳动参与率(%)': _align_level('participation'),
                '失业率(%)': _align_level('unrate'),
                '续请失业金(月均, K)': _align_monthly_mean('cont_claims'),
            },
            'colors': {'劳动参与率(%)': '#06b6d4',
                       '失业率(%)': '#8b5cf6',
                       '续请失业金(月均, K)': '#ec4899'},
            'interpretation': '供给收缩 → 参与率下降 / 失业率因分子缩小走低（质量差）, 与续请走高并存是衰退先兆。',
        },
        'price': {
            'title': '价格 Price',
            'series': {
                '时薪同比(%)': wage_yoy_monthly,
                '辞职率(%)': _align_level('quits_rate'),
                '工资-通胀差(pt)': wage_minus,
            },
            'colors': {'时薪同比(%)': '#e63946',
                       '辞职率(%)': '#7209b7',
                       '工资-通胀差(pt)': '#14b8a6'},
            'interpretation': '价格粘性 → 时薪增速若持续>4% 且大于通胀, 工资-物价螺旋风险; 辞职率反映议价能力。',
        },
    }
    return {'labels': ref_dates, 'panels': panels,
            'note': '劳动力供需价格三角 · 近 3 年月度 · 9 序列 · 拖动下方滑块调整区间'}

def _chg_map(key, n=120):
    """序列水平日度绝对变化 (适用于收益率/波动率等水平型序列); 返回 {date: chg}。"""
    arr = s(key)[-(n + 1):]
    out = {}
    for i in range(1, len(arr)):
        if arr[i - 1][1] is not None and arr[i][1] is not None:
            out[arr[i][0]] = arr[i][1] - arr[i - 1][1]
    return out

def _level_trend(key, dates):
    """窗口首尾水平差 (实际序列值, 非日变化); 用于方向信号。"""
    arr = s(key)
    m = {d: v for d, v in arr}
    a = m.get(dates[0]); b = m.get(dates[-1])
    return (b - a) if (a is not None and b is not None) else 0

def _gold_phases(current):
    """黄金定价的三阶段框架 (2026-08 重置)。
    current: 'structural' (央行购金持续/同比扩张) | 'rate' (实际利率锚定回归)。"""
    stages = [
        {'phase': '阶段一 · 2013–2021', 'driver': '实际利率锚定',
         'desc': '黄金与 10 年实际利率(TIPS)高度负相关。美联储紧缩→实际利率上行压制金价；QE/实际利率下行→推升金价。最"教科书"的关系。'},
        {'phase': '阶段二 · 2022–2023', 'driver': '通胀 + 利率背离',
         'desc': '高通胀初期黄金与实际利率短暂脱钩：2022 实际利率飙升但黄金抗跌，因通胀预期与避险对冲了实际利率上行。'},
        {'phase': '阶段三 · 2024–2026', 'driver': '央行购金 / 去美元化',
         'desc': '黄金与实际利率显著脱钩——WGC 季度央行净购金 2022 年起跃升至 400+ 吨/季, 2024 年累计 1,152 吨创历史新高; 中国央行已连续 21 个月增持(2024-11 至今), 2025 年末黄金在全球央行储备中占比升至 27%, 超越美国国债成为第一大官方储备资产。地缘多元化储备 + 财政赤字货币化担忧, 形成结构性买盘, 与短期价格脱钩。'},
    ]
    current_stage = '阶段三' if current == 'structural' else '阶段一'
    label = ('当前主线：阶段三 央行购金 / 去美元化（结构性托底）—— WGC 季度净购金持续在 200+ 吨/季高位, '
             '与短期利率 / 美元走势脱钩, 45% 受访央行计划未来 12 个月增持'
             if current == 'structural'
             else '当前主线：阶段一 实际利率锚定回归 —— 央行购金节奏中性或回落, 金价重回利率框架主导')
    return {'current': current, 'currentStage': current_stage, 'currentLabel': label, 'stages': stages}

def _gold_analysis(gold_ret, primary, primary_label, drivers, scores, ry_t, dxy_t, haven_dir, inf_dir,
                   cb_latest_t, cb_latest_q, cb_yoy):
    gr = f'{gold_ret:+.1f}%' if gold_ret is not None else '—'
    cb_str = f'{cb_latest_t:.0f}吨（{cb_latest_q[-4:]}）' if cb_latest_t else '—'
    yoy_str = f'同比 {cb_yoy:+.0f}吨' if cb_yoy is not None else '—'
    L = [f'近90个交易日黄金累计 {gr}。']
    if primary == 'consolidation':
        L.append(f'黄金近期未形成明确上行叙事，主流因子贡献均偏弱；同期 WGC 最新季度央行净购金 {cb_str}, {yoy_str}, 为金价提供结构性托底，短期则宜观察而非追涨。')
        L.append('注：DXY 约 58% 权重为欧元，"美元指数走弱"≠"美元信用下跌"；后者应由实际利率、期限溢价与央行购金共同印证，单一 DXY 易误判。')
        return ''.join(L)
    if primary == 'mixed':
        L.append(f'黄金上行由多因素共振推动，无单一主导叙事；央行购金 {cb_str} 提供结构性托底。')
    else:
        d = next((x for x in drivers if x['key'] == primary), None)
        if d:
            corr_disp = (('+' + format(d['corr'], '.2f')) if d['corr'] is not None else '—')
            L.append(f'主导叙事为【{primary_label}】——该因子与金价相关系数 {corr_disp}，贡献评分 {d["score"]}/100。')
    sup = [x for x in drivers if x['role'] == 'support']
    if sup:
        L.append('辅助支撑：' + '、'.join(
            f'【{x["name"]}】(相关 {("+" + format(x["corr"], ".2f")) if x["corr"] is not None else "—"}, 评分 {x["score"]})'
            for x in sup) + '。')
    # 央行购金托底提示 (替换原 structural 描述)
    cb_dr = next((x for x in drivers if x['key'] == 'cb'), None)
    if cb_dr and cb_dr['score'] >= 50:
        L.append(f'结构性托底：WGC 最新季度全球央行净购金 {cb_str}, {yoy_str}（中国央行已连续 21 个月增持）；金价近期走弱未拖累官方买盘, 验证央行长期配置需求独立于短期价格波动——回调底部有政策买盘支撑。')
    elif cb_dr and cb_dr['score'] >= 25:
        L.append(f'结构性底色：央行购金 {cb_str}, {yoy_str}, 长期买盘在场但季度活跃度中性。')
    L.append('注：DXY 约 58% 权重为欧元，"美元指数走弱"≠"美元信用下跌"；后者应由实际利率、期限溢价与央行购金共同印证，单一 DXY 易误判。')
    return ''.join(L)

def _gold_driver_model():
    """黄金定价五因子驱动模型 (专家框架, 2026-08 重置)。
    基于近 90 交易日日度收益/变化的 Pearson 相关 + 方向信号, 量化各叙事贡献;
    '央行购金'因子用 WGC 季度净购金数据替换原 '金价与实际利率同向=脱钩' 的代理变量。

    五因子:
      actual_rate  实际利率(10Y TIPS)下行 → 金涨        (经典锚定, 日度相关)
      dollar       美元指数 DXY 走弱      → 金涨        (货币贬值/信用)
      haven        避险(VIX↑/美股↓/日元↑) → 金涨        (风险偏好)
      inflation    抗通胀(BEI↑/原油↑)     → 金涨        (通胀预期)
      cb           央行净购金(WGC 季度)    → 金价托底    (结构性买盘/去美元化, 季度数据)
    """
    WIN = 90
    g_ret = daily_ret_map('gold', WIN)
    dxy_ret = daily_ret_map('dxy', WIN)
    spx_ret = daily_ret_map('spx', WIN)
    oil_ret = daily_ret_map('wti', WIN)
    uj_ret = daily_ret_map('usdjpy', WIN)
    ry_chg = _chg_map('tips10', WIN)
    bei_chg = _chg_map('bei10', WIN)
    vix_chg = _chg_map('vix', WIN)

    keysets = [g_ret, dxy_ret, spx_ret, oil_ret, uj_ret, ry_chg, bei_chg, vix_chg]
    common = None
    for m in keysets:
        common = set(m) if common is None else (common & set(m))
    dates = sorted(common)[-WIN:] if common else []
    if len(dates) < 20 or not g_ret:
        return {'ok': False, 'drivers': [], 'primary': 'mixed', 'primaryLabel': '数据不足',
                'analysis': '实际利率/波动率等底层序列缺失, 无法量化驱动模型。', 'goldReturn': None,
                'phases': _gold_phases('rate')}

    g = [g_ret[d] for d in dates]
    ry_sup = corr_pair(g, [-ry_chg[d] for d in dates])            # 实际利率↓ → 金涨
    dxy_sup = corr_pair(g, [-dxy_ret[d] for d in dates])          # 美元↓ → 金涨
    haven_cands = [corr_pair(g, [vix_chg[d] for d in dates]),
                   corr_pair(g, [-spx_ret[d] for d in dates]),
                   corr_pair(g, [-uj_ret[d] for d in dates])]
    haven_sup = max([c for c in haven_cands if c is not None], default=None)
    inf_cands = [corr_pair(g, [bei_chg[d] for d in dates]),
                 corr_pair(g, [oil_ret[d] for d in dates])]
    inf_sup = max([c for c in inf_cands if c is not None], default=None)

    ry_t = _level_trend('tips10', dates)
    dxy_t = _level_trend('dxy', dates)
    spx_t = _level_trend('spx', dates)
    vix_t = _level_trend('vix', dates)
    uj_t = _level_trend('usdjpy', dates)
    bei_t = _level_trend('bei10', dates)
    oil_t = _level_trend('wti', dates)

    gold_ret_win = None
    if len(dates) >= 2:
        ga = s('gold'); gm = {dd: vv for dd, vv in ga[-(WIN + 1):]}
        a = gm.get(dates[0]); b = gm.get(dates[-1])
        if a and b:
            gold_ret_win = (b / a - 1) * 100

    gold_up = (gold_ret_win or 0) > 0
    ry_down = ry_t < 0
    dxy_down = dxy_t < 0
    haven_dir = (vix_t > 0) or (spx_t < 0) or (uj_t < 0)
    inf_dir = (bei_t > 0) or (oil_t > 0)

    # === 央行购金因子 (WGC 季度数据) ===
    # 取最新季度 vs 1 年前同季度的同比变化判断'托底是否增强'; 并以最新季度 vs 90 日窗口内金价的
    # 季度级相关(若有重叠季度)作为参考。季度数据天然'慢变量', 不参与日度赢家逻辑.
    cb_latest_t = WGC_CB_PURCHASES_TONNES[-1][1] if WGC_CB_PURCHASES_TONNES else 0
    cb_latest_q = WGC_CB_PURCHASES_TONNES[-1][0] if WGC_CB_PURCHASES_TONNES else ''
    cb_yoy = (cb_latest_t - WGC_CB_PURCHASES_TONNES[-5][1]) if len(WGC_CB_PURCHASES_TONNES) >= 5 else None
    cb_active = (cb_latest_t >= TV('cb_purchase_active')) or (cb_yoy is not None and cb_yoy > 0)   # 季度净购金≥200吨 或 同比扩张 → 托底仍在
    cb_strength = 0
    if cb_active:
        cb_strength = 50
    if cb_latest_t >= TV('cb_purchase_hot'):
        cb_strength += 25   # 极活跃(Q2'26 288.9 吨级别)
    if cb_yoy is not None and cb_yoy > 0:
        cb_strength += 25   # 同比扩张
    cb_strength = min(100, cb_strength)

    def _score(c, ok):
        if c is None:
            return 0
        return round(100 * max(0.0, c) * (1.0 if ok else 0.0))

    scores = {
        'actual_rate': _score(ry_sup, ry_down),
        'dollar': _score(dxy_sup, dxy_down),
        'haven': _score(haven_sup, haven_dir),
        'inflation': _score(inf_sup, inf_dir),
        'cb': cb_strength,
    }
    META = {
        'actual_rate': ('实际利率（10Y TIPS）', '实际利率下行'),
        'dollar': ('美元指数 DXY', '美元走弱 / 货币贬值'),
        'haven': ('避险（VIX / 美股 / 日元）', '避险需求'),
        'inflation': ('抗通胀（BEI / 原油）', '抗通胀叙事'),
        'cb': ('央行购金（WGC 季度）', '结构性托底 / 去美元化'),
    }
    corr_map = {'actual_rate': ry_sup, 'dollar': dxy_sup, 'haven': haven_sup,
                'inflation': inf_sup, 'cb': None}
    drivers = []
    for k, (nm, lbl) in META.items():
        if k == 'actual_rate':
            dir_txt = ('实际利率↓' if ry_down else '实际利率↑')
        elif k == 'dollar':
            dir_txt = ('DXY↓' if dxy_down else 'DXY↑')
        elif k == 'haven':
            dir_txt = ('风险偏好回落' if haven_dir else '风险偏好平稳')
        elif k == 'inflation':
            dir_txt = ('通胀预期↑' if inf_dir else '通胀预期平稳')
        else:
            yoy_txt = f'同比 {("+" + format(cb_yoy, ".0f") + "吨") if cb_yoy is not None else "—"}' if cb_yoy is not None else '—'
            q_num = int(cb_latest_q[5:7]) // 3 if len(cb_latest_q) >= 7 else 0
            dir_txt = f'Q{q_num} 净购 {cb_latest_t:.0f}吨, {yoy_txt}'
        drivers.append({'key': k, 'name': nm, 'score': scores[k], 'dir': dir_txt,
                        'corr': (round(corr_map[k], 2) if corr_map[k] is not None else None),
                        'active': scores[k] >= 35, 'role': 'none'})
    prime_key = max(scores, key=scores.get)
    prime_score = scores[prime_key]
    if not gold_up:
        primary, primary_label = 'consolidation', '震荡 / 回调：黄金未形成明确上行叙事'
    elif prime_score < 25:
        primary, primary_label = 'mixed', '多因素共振：无单一主导叙事'
    else:
        primary, primary_label = prime_key, META[prime_key][1]
    for dr in drivers:
        if dr['key'] == primary and primary not in ('consolidation', 'mixed'):
            dr['role'] = 'primary'
        elif dr['score'] >= 35 and dr['key'] != primary:
            dr['role'] = 'support'
        else:
            dr['role'] = 'none'

    # 阶段判断: 央行购金持续(Q 净购金≥200吨 或同比扩张)→ 阶段三(结构性); 否则按传统锚定逻辑
    phase_current = 'structural' if cb_active else 'rate'
    analysis = _gold_analysis(gold_ret_win, primary, primary_label, drivers, scores, ry_t, dxy_t, haven_dir, inf_dir,
                              cb_latest_t, cb_latest_q, cb_yoy)
    return {'ok': True, 'drivers': drivers, 'primary': primary, 'primaryLabel': primary_label,
            'analysis': analysis, 'goldReturn': round(gold_ret_win, 1) if gold_ret_win is not None else None,
            'phases': _gold_phases(phase_current),
            'cbLatest': {'date': cb_latest_q, 'tonnes': cb_latest_t, 'yoy': cb_yoy,
                         'history': WGC_CB_PURCHASES_TONNES[-8:]}}

def _build_gold_narrative():
    """黄金定价叙事：五因子 vs 黄金走势对比图(近1年累计涨跌, 因子均为原始方向) + 五因子驱动模型(近90日真实相关)。"""
    base = s('gold')
    if not base:
        return {'labels': [], 'series': {}, 'note': '数据不足'}
    take = min(252, len(base))
    dates = [d for d, _ in base[-take:]]
    # (名称, key, 反向): 序列均为原始方向(不翻转)。实际利率↑/美元↑ 与金价通常负相关,
    #   观察原始走势可判断"锚定"(反向联动) vs "脱钩"(同向) 两种 regime。
    #   结构性(央行购金)为模型推算, 无直接报价序列, 见下方因子评分卡
    defs = [
        ('黄金', 'gold', False),
        ('实际利率', 'tips10', False),
        ('美元指数', 'dxy', False),
        ('避险 VIX', 'vix', False),
        ('通胀预期 BEI', 'bei10', False),
    ]
    series = {}
    for name, key, inv in defs:
        arr = s(key)
        if not arr:
            series[name] = [None] * len(dates)
            continue
        m = dict(arr)
        vals = [m.get(d) for d in dates]
        b0 = next((v for v in vals if v is not None), None)
        if b0 and b0 != 0:
            out = []
            for x in vals:
                if x is None:
                    out.append(None)
                else:
                    pct = (x / b0 - 1) * 100
                    if inv:
                        pct = -pct
                    out.append(round(pct, 2))
            series[name] = out
        else:
            series[name] = [None] * len(dates)
    # 各折线源数据的当前值(真实水平, 非归一化), 用于图例展示
    def _fmt_cur(_k):
        arr = s(_k)
        if not arr:
            return None
        v = arr[-1][1]
        if v is None:
            return None
        if _k == 'gold':
            return '$' + format(int(round(v)), ',')
        if _k in ('tips10', 'bei10'):
            return format(v, '.2f') + '%'
        return format(v, '.1f')
    current = {}
    for _name, _key, _inv in defs:
        c = _fmt_cur(_key)
        if c:
            current[_name] = c
    # 同时保存每个时间点的源数据真实值，便于前端 tooltip 按横坐标时间点显示真实水平
    rawSeries = {}
    rawNums = {}
    for _name, _key, _inv in defs:
        arr = s(_key)
        if not arr:
            rawSeries[_name] = [None] * len(dates)
            rawNums[_name] = [None] * len(dates)
            continue
        m = dict(arr)
        raw_vals = [m.get(d) for d in dates]
        rawNums[_name] = raw_vals  # 原始数值(无格式)，前端区间切片后按区间起点重新归一化
        fmt_vals = []
        for v in raw_vals:
            if v is None:
                fmt_vals.append(None)
            elif _key == 'gold':
                fmt_vals.append('$' + format(int(round(v)), ','))
            elif _key in ('tips10', 'bei10'):
                fmt_vals.append(format(v, '.2f') + '%')
            else:
                fmt_vals.append(format(v, '.1f'))
        rawSeries[_name] = fmt_vals
    return {'labels': dates, 'series': series, 'current': current, 'rawSeries': rawSeries, 'rawNums': rawNums,
            'note': '近1年同起点累计涨跌% · 各因子均为原始方向(不翻转)：实际利率/美元指数与黄金同向=脱钩背离，反向=经典锚定联动；结构性(央行购金)无报价序列，见下方因子评分卡',
            'regime': _gold_driver_model()}

ASSET_MAP = [
    ('标普500','spx','^GSPC',2,''), ('纳斯达克100','ndx','^NDX',2,''),
    ('道琼斯','dji','^DJI',2,''), ('罗素2000','rut','^RUT',2,''),
    ('费城半导体','sox','^SOX',2,''),
    ('黄金','gold','GC=F',2,'$'), ('WTI原油','wti','CL=F',2,'$'), ('布伦特原油','brent','BZ=F',2,'$'), ('铜','copper','HG=F',2,''),
    ('美元指数','dxy','DX-Y.NYB',2,''), ('美元/日元','usdjpy','USDJPY=X',2,''),
    ('比特币','btc','BTC',0,'$'), ('以太坊','eth','ETH',0,'$'),
    ('20+年国债ETF','tlt','TLT',2,''),
    ('投资级债ETF','lqd','LQD',2,''), ('高收益债ETF','hyg','HYG',2,''),
]
metrics_assets = []
trend_assets = []
table_assets = []
for name, key, ticker, dec, money in ASSET_MAP:
    v = val(key)
    if v is None: continue
    ch = asset_changes(key)
    metrics_assets.append({
        'label': name, 'value': asset_val_str(key, dec, money), 'change': ret(ch['d']),
        'dir': dir_of(ch['d']), 'tag': ticker, 'percentile': pct(key),
        'signal': dir_of(ch['w']) if ch['w'] is not None else 'mixed',
        'meaning': f'当前位于近一年 {pct(key)} 分位',
        'changes': {k: ret(ch[k]) if ch[k] is not None else '—' for k in ('d','w','m','h6')},
        'sparkline': series30(key)
    })
    # 趋势 (用 % 变化)
    tr = ch
    trend_assets.append({
        'name': name, 'unit': '%', 'current': asset_val_str(key, dec, money),
        'changes': {k: (round(tr[k],2) if tr[k] is not None else None) for k in ('d','w','m','h6')},
        'meaning': trend_meaning(name, tr)
    })
    table_assets.append({'ticker': ticker, 'name': name, 'price': asset_val_str(key, dec, money),
                         'change': ret(ch['d']), 'dir': dir_of(ch['d'])})


# 跨资产 regime: 由真实跨资产信号动态合成 (替代预设 'risk-off')
_a_score = 0
if (v_vix or 0) > TV('vix_confirm'): _a_score += 1          # VIX 高=避险
elif (v_vix or 0) < 15: _a_score -= 1          # VIX 低=风险偏好
_a_spx_w = asset_changes('spx').get('w')
if _a_spx_w is not None:
    if _a_spx_w < -2: _a_score += 1            # 股指周跌>2%=去风险
    elif _a_spx_w > 2: _a_score -= 1            # 股指周涨>2%=risk-on
if _g_spread is not None and _g_spread < 0: _a_score += 1   # 曲线倒挂=衰退风险
_a_hy_pct = pct('hy')
if _a_hy_pct is not None and _a_hy_pct > 70: _a_score += 1
elif _a_hy_pct is not None and _a_hy_pct < 30: _a_score -= 1
_a_signal = 'risk-off' if _a_score >= 2 else ('risk-on' if _a_score <= -2 else 'mixed')
_a_label = '利率驱动的风险规避' if _a_signal=='risk-off' else ('宽松驱动的风险偏好' if _a_signal=='risk-on' else '利率定价下的资产分化')
# ---- 关键资产阈值警报: 市场公认关键关口, 突破 = 宏观信号确认 ----
_asset_alert_rows = []
for _aa in THRESHOLDS.get('asset_alerts', []):
    _av = val(_aa['key'])
    if _av is None:
        continue
    _hit = (_av > _aa['value']) if _aa['dir'] == 'up' else (_av < _aa['value'])
    _dist_pct = abs(_av - _aa['value']) / _aa['value'] * 100
    _status = 'triggered' if _hit else ('near' if _dist_pct < 3 else 'ok')
    _asset_alert_rows.append({
        'name': _aa['name'], 'value': round(_av, 2), 'unit': _aa['unit'],
        'threshold': _aa['value'], 'dir': _aa['dir'], 'label': _aa['label'],
        'meaning': _aa['meaning'], 'status': _status, 'distPct': round(_dist_pct, 1),
    })

DATA['assets'] = {
    'keyAlerts': _asset_alert_rows,
    'regime': {'label':_a_label,'signal':_a_signal,'confidence':_confidence(_a_signal, v_vix is not None, _a_spx_w is not None, _g_spread is not None, v_hy is not None),
        'description': f'10Y 利率 {f2(v_dgs10)}% 是本周资产重定价的核心变量, 长久期资产 (纳斯达克/长债) 对实际利率最敏感。WTI {f2(v_wti)} 波动影响通胀预期, 利率上行压制估值。'},
    'keySignals': [
        {'title': f'纳斯达克100 周{"涨" if float(asset_changes("ndx")["w"] or 0)>=0 else "跌"} {ret(asset_changes("ndx")["w"])}',
         'meaning':(
             '纳斯达克上涨反映风险偏好修复, 长久期科技股领涨, 是风险资产偏好的领先指标。'
             if float(asset_changes("ndx")["w"] or 0) > 0
             else ('纳斯达克下跌反映利率上行或衰退担忧压制长久期科技股估值, 风险偏好回落。'
                   if float(asset_changes("ndx")["w"] or 0) < 0
                   else '纳斯达克横盘, 市场等待利率与盈利方向确认。')),
         'direction':_msig(dir_of(tfm('ndx')['w']), True)},
        {'title': f'WTI 原油周{"涨" if float(asset_changes("wti")["w"] or 0)>=0 else "跌"} {ret(asset_changes("wti")["w"])}',
         'meaning':(
             '油价上行推升通胀预期, 与利率上行形成正反馈, 压制风险资产估值。'
             if float(asset_changes("wti")["w"] or 0) > 0
             else ('油价回落缓解通胀压力, 通胀预期下行空间打开。'
                   if float(asset_changes("wti")["w"] or 0) < 0
                   else '油价持平, 通胀预期暂时稳定。')),
         'direction':_msig(dir_of(tfm('wti')['w']), False)},
        {'title': f'布伦特原油周{"涨" if float(asset_changes("brent")["w"] or 0)>=0 else "跌"} {ret(asset_changes("brent")["w"])}',
         'meaning':(
             '布伦特对地缘与海运风险更敏感, 其溢价反映全球供需而非仅美国库存。'
             if float(asset_changes("brent")["w"] or 0) > 0
             else ('布伦特回落, 全球油价压力缓和。'
                   if float(asset_changes("brent")["w"] or 0) < 0
                   else '布伦特持平。')),
         'direction':_msig(dir_of(tfm('brent')['w']), False)},
        {'title': f'黄金 {ret(asset_changes("gold")["w"])} {"横盘" if abs(float(asset_changes("gold")["w"] or 0))<1 else ("上涨" if float(asset_changes("gold")["w"] or 0)>0 else "下跌")}',
         'meaning':(
             '黄金上涨通常反映避险需求或滞胀担忧升温, 与风险资产呈替代关系, 对风险偏好构成压力。'
             if float(asset_changes("gold")["w"] or 0) > 0
             else ('黄金回落说明实际利率上行或风险偏好修复, 资金从避险资产回流风险资产。'
                   if float(asset_changes("gold")["w"] or 0) < 0
                   else '黄金横盘, 实际利率上行与避险买需相互对冲, 方向选择临近。')),
         'direction':_msig(dir_of(tfm('gold')['w']), False)},
    ],
    'metrics': metrics_assets,
    'trendData': trend_assets,
    'table': table_assets,
    'chartData': {'labels': ([d for d, _ in s('spx')[-30:]] if s('spx') else list(range(30))), 'series': {
        'SPX': series30('spx'), 'SOX': series30('sox'), 'WTI': series30('wti'), 'Gold': series30('gold'),
        'Copper': series30('copper'), 'BTC': series30('btc'), 'ETH': series30('eth')}},
    'correlation': {'assets':[lb for lb, _ in CORR_KEYS],
        'matrix': corr_matrix,
        'note': f'近{len(_corr_dates)}个共同交易日日度收益的真实 Pearson 相关' + (
            f' · 股债 {spx_tlt_corr:+.2f} / 油股 {spx_wti_corr:+.2f}'
            if (spx_tlt_corr is not None and spx_wti_corr is not None)
            else ' · 部分资产源缺失(长债/原油相关性暂不计算)')},
    'analystView': {
        'risk-off': f'跨资产同步承压: 纳指 ({ret(asset_changes("ndx")["w"])}) 与长债 (TLT {ret(asset_changes("tlt")["w"])}) 同跌——股票与债券相关性趋近 +1 是贴现率冲击的典型特征 (分母端收缩, 而非盈利/避险逻辑)。黄金 ({ret(asset_changes("gold")["w"])}) 表现决定性质: 若金跌, 实际利率上行是主导 (真金白银验证); 若金横盘/涨, 说明有避险或央行购金托底对冲。VIX ({f2(v_vix)}) 与 HY 利差是"估值压缩 → 流动性事件"的升级观察锚: 前者破 20、后者走阔 10bp+ 则从分子/分母定价切换为风险溢价急升。',
        'risk-on': f'风险偏好修复: 纳指 ({ret(asset_changes("ndx")["w"])}) 与长债 (TLT {ret(asset_changes("tlt")["w"])}) 分化 (股涨债跌) 是"增长盖过贴现率"的信号——盈利预期上修驱动, 权益风险溢价收窄。黄金 ({ret(asset_changes("gold")["w"])}) 走弱属正常 (实际利率/机会成本抬升), 央行购金 (WGC Q2 289 吨) 提供底部支撑。当前更接近结构性行情而非全面牛市: 广度 (加密背离/小盘落后) 是健康度检验——若 AI 链条一枝独秀而广谱落后, 警惕局部过热后的均值回归。',
        'mixed': f'条件性重定价: 纳指 ({ret(asset_changes("ndx")["w"])}) 与长债 (TLT {ret(asset_changes("tlt")["w"])}) 同步承压, 但实际利率上行尚未引发系统性风险——属于分母端(贴现率)驱动的估值压缩, 而非风险溢价(分母+分子)同时恶化。判别标准: ① VIX 是否破 20 (波动率目标基金强制减仓阈值); ② HY OAS 是否走阔 10bp+; ③ 黄金是否跟跌 (实际利率 vs 避险)。三者未触发前维持"高利率环境下的结构分化"判断: 规避高久期成长, 偏好短久期价值与实物资产。',
    }[_a_signal],
    'whatToWatch': [
        {'trigger':'<span class="watch-threshold">10Y 突破 4.85%</span>','implication':'触及年内高点, 系统性 CTA 抛售债券, 利率上行自我强化','status':f'距离 {max(0,4.85-v_dgs10):.2f}bp'},
        {'trigger':'VIX 收盘站上 <span class="watch-threshold">20</span>','implication':'波动率目标基金强制减仓, 股市抛压自我强化','status':(f'距离 {20-v_vix:.1f}' if v_vix is not None else '—')},
        {'trigger':'WTI 突破 <span class="watch-threshold">$90</span>','implication':'能源冲击确认, 通胀预期与利率进一步上行','status':f'距离 {max(0,90-v_wti):.1f}'},
    ],
    # 美股五大指数累计涨跌走势 (起点=0%, 用较长序列展示相对强弱)
    'usIndicesChart': _build_us_indices_chart(),
    # 黄金定价三叙事观测: 黄金 vs 美元指数/美元日元/原油 (归一化累计涨跌%)
    'goldNarrativeChart': _build_gold_narrative(),
    # 全球央行净购金走势 (WGC 季度) —— 参与黄金驱动模型+独立走势图
    'cbPurchasesChart': _build_cb_purchases_chart(),
}

# ====== 利率 ======
def rate_metric(label, key, tag, extra_meaning=''):
    v = val(key); t = tfm(key)
    ch = rate_changes(key)
    _w = t.get('w')
    return {
        'label': label, 'value': rate_val_str(key), 'change': rate_chg_bp(key),
        'dir': dir_of(t.get('d')), 'tag': tag, 'percentile': pct(key),
        'signal': 'bearish' if (t.get('w') or 0) > 0 else ('bullish' if (t.get('w') or 0) < 0 else 'mixed'),
        # 周变化取 w 尺度并转 bp。旧写法 f'... | 周 {rate_chg_bp(key, "bp") if False else ""}' 是死代码
        # (恒为空字符串), 且 rate_chg_bp 只接 1 个参数 —— 结果 7 张利率卡都挂着无值的"| 周 "。
        'meaning': (extra_meaning or f'近一年 {pct(key)} 分位') + f' | 周 {bp(_w*100) if _w is not None else "—"}',
        'changes': {k: (bp(ch[k]) if ch[k] is not None else '—') for k in ('d','w','m','h6')},
        'sparkline': series30(key)
    }
v_2y=val('dgs2'); v_10y=val('dgs10'); v_30y=val(_30y_key); v_tips=val('tips10'); v_bei=val('bei10')
spread_10_2 = round((v_10y - v_2y)*100, 1)  # bp
# 利率 regime (2026-08-12 优化): 曲线形态 + 10Y 绝对水平分位 + 长端变化方向 + 实际利率趋势
_r_10y_pct = pct('dgs10')
_r_10y_m = tfm('dgs10').get('m') or 0       # 10Y 月变化 (%)
_r_tips_m = tfm('tips10').get('m') or 0     # 实际利率月变化 (%)
_r_bei_m = tfm('bei10').get('m') or 0       # 通胀预期月变化 (%)
_r_30y_m = tfm(_30y_key).get('m') or 0
if spread_10_2 < 0:
    _r_shape = 'inverted'
elif spread_10_2 <= 25:
    _r_shape = 'flat'
else:
    _r_shape = 'normal'
_r_dir = 'up' if _r_10y_m > 0.15 else ('down' if _r_10y_m < -0.15 else 'flat')
if _r_shape == 'inverted':
    _rates_signal = 'risk-off'
    _rates_label = f'曲线倒挂 {spread_10_2:.0f}bp · 衰退预警'
elif _r_shape == 'normal' and _r_dir == 'up':
    # 熊陡: 长端利率上行。若 10Y 已处于高分位 → 估值压力大
    _rates_signal = 'risk-off' if (_r_10y_pct is not None and _r_10y_pct > 75) else 'mixed'
    _rates_label = f'熊陡 {spread_10_2:.0f}bp · 长端抛售' if _rates_signal == 'risk-off' else f'熊陡 {spread_10_2:.0f}bp · 利率上行'
elif _r_shape == 'normal' and _r_dir == 'down':
    _rates_signal = 'risk-on'
    _rates_label = f'收益率下行 · 曲线{spread_10_2:.0f}bp'
elif _r_shape == 'flat':
    _rates_signal = 'mixed'
    _rates_label = f'曲线走平 {spread_10_2:.0f}bp · 政策转折临近'
else:
    _rates_signal = 'mixed'
    _rates_label = f'曲线 {spread_10_2:.0f}bp · 方向不明'

# 实际利率关键信号：以半年趋势为主，避免单周回落掩盖高位压制
_tips_w = tfm('tips10').get('w') or 0
_tips_h6 = tfm('tips10').get('h6') or 0
_tips_pct = pct('tips10')
if _tips_h6 > 0.0001:
    _tips_meaning = f'实际利率半年 +{(_tips_h6*100):.0f}bp 上行至 {f2(v_tips)}% (分位 {_tips_pct}), 是估值真实折现率, 高位压制未解除。'
    _tips_direction = 'bearish'
elif _tips_h6 < -0.0001:
    _tips_meaning = f'实际利率半年 -{(abs(_tips_h6)*100):.0f}bp 回落, 估值压力缓和。'
    _tips_direction = 'bullish'
elif _tips_w > 0:
    _tips_meaning = '实际利率周度上行, 折现率压力边际增加。'
    _tips_direction = 'bearish'
elif _tips_w < 0:
    _tips_meaning = '实际利率周度回落, 折现率压力边际缓和。'
    _tips_direction = 'bullish'
else:
    _tips_meaning = '实际利率横盘, 方向待确认。'
    _tips_direction = 'mixed'
_tips_signal = {'title': f'10Y 实际利率 {f2(v_tips)}% (分位 {_tips_pct})', 'meaning': _tips_meaning, 'direction': _tips_direction}

# Phase3: 利率路径多维度算法的"基础变量" (1260行: 不依赖 _econ_regime)
# 详细算法 (含 regime 修正/正态分布概率) 移至 2169行 _econ_regime 定义之后
import math as _math
_v_2y_week = (tfm('dgs2')['w'] or 0) * 100  # bp
_v_2y_month = (tfm('dgs2')['m'] or 0) * 100

# ① 隐含路径: 1Y 利率相对政策上限的差 → 下次会议(未来~1月)隐含变动次数
_impl_cuts_1m = 0.0
_y2_arr = s('dgs2')
_v_2y_vol = 0.18  # 默认 18bp
if _y2_arr and len(_y2_arr) >= 6:
    _recent = [_y2_arr[-i][1] for i in range(1, 7)]
    _diffs = [_recent[i] - _recent[i+1] for i in range(len(_recent)-1)]
    if _diffs:
        _mean_d = sum(_diffs)/len(_diffs)
        _v_2y_vol = max(0.08, (sum((d-_mean_d)**2 for d in _diffs)/len(_diffs)) ** 0.5 * 100)
_ff_up_v = val('ffr_up'); _y1_v = val('dgs1')
if _ff_up_v is not None and _y1_v is not None:
    _gap_bp = (_ff_up_v - _y1_v) * 100
    _impl_cuts_1m = _gap_bp / 25.0

_hawk_score_data = round(5 + _v_2y_month * 0.2, 1)
_hawk_score_data = max(0, min(10, _hawk_score_data))
_hawk_label_data = '偏鹰' if _hawk_score_data > 6 else ('偏鸽' if _hawk_score_data < 4 else '中性')
# 旧版粗粒度占位概率 (仅按 2Y 月变推算, 且 _hike_prob 写死 5%)。
# 真正展示的 5 段概率由文件后段 ratePath 的正态分布模型给出 (短端曲线+2Y波动+经济regime+鹰鸽积分),
# 下列变量只用于 DATA['fed'] 定义期的临时字符串, 随后被 ratePath 与 chartNotes.probNote 覆盖 —— 勿在新逻辑中引用。
_cut_prob = max(0, min(80, round(50 - _v_2y_month * 3, 0))) if _v_2y_month else 30
_hold_prob = round(100 - _cut_prob - 5, 0)
_hike_prob = 5

# 市场隐含 Fed 路径: 用收益率曲线短端(3M/6M/1Y/2Y)反推市场对未来政策利率的预期轨迹
_impl_pts = []
for _ten, _k in (('3M','dgs3mo'),('6M','dgs6mo'),('1Y','dgs1'),('2Y','dgs2')):
    _y = val(_k)
    if _y is not None:
        _impl_pts.append({'tenor':_ten,'rate':round(_y,2)})
_ff_up_v = val('ffr_up')
_impl_cuts12 = _impl_hikes12 = _impl_terminal = None
_impl_signal = 'mixed'
if _impl_pts:
    _y1 = next((p['rate'] for p in _impl_pts if p['tenor']=='1Y'), None)
    _y2 = next((p['rate'] for p in _impl_pts if p['tenor']=='2Y'), None)
    _impl_terminal = _y2
    if _ff_up_v is not None and _y1 is not None:
        _impl_cuts12 = max(0, int(round((_ff_up_v - _y1)/0.25)))   # 未来12个月隐含降息次数(每次25bp)
        _impl_hikes12 = max(0, int(round((_y1 - _ff_up_v)/0.25)))
    if _ff_up_v is not None and _y2 is not None:
        _impl_signal = 'risk-on' if _y2 < _ff_up_v - 0.25 else ('risk-off' if _y2 > _ff_up_v + 0.25 else 'mixed')

def _build_yield_trends_chart():
    """美债收益率走势图 (3M/1Y/2Y/10Y/30Y, 近 2 年)。
    含 rawNums/rawSeries 供前端 tooltip 时间点值显示与底部滑块切片。"""
    keys = [('3M', 'dgs3mo'), ('1Y', 'dgs1'), ('2Y', 'dgs2'), ('10Y', 'dgs10'), ('30Y', _30y_key)]
    ref = s('dgs10')
    if not ref:
        return {'labels': [], 'series': {}, 'note': '数据不足'}
    dates = [d for d, _ in ref[-500:]]
    series, rawNums, rawSeries = {}, {}, {}
    for name, key in keys:
        m = dict(s(key))
        vals = [m.get(d) for d in dates]
        rawNums[name] = vals
        rawSeries[name] = [None if v is None else format(v, '.2f') + '%' for v in vals]
        series[name] = [None if v is None else round(v, 2) for v in vals]
    return {'labels': dates, 'series': series, 'rawNums': rawNums, 'rawSeries': rawSeries,
            'note': '美债收益率走势 % · 3M / 1Y / 2Y / 10Y / 30Y · 近 2 年 · 拖动滑块调整区间'}

DATA['rates'] = {
    'regime': {'label':_rates_label,'signal':_rates_signal,'confidence':_confidence(_rates_signal, v_10y is not None, v_2y is not None, v_tips is not None, v_bei is not None),
        'description': f'长端利率相对短端变化 (10Y {f2(v_10y)}% vs 2Y {f2(v_2y)}%, 10Y-2Y {spread_10_2:+.0f}bp)。拆解: 实际利率 (TIPS 10Y {f2(v_tips)}%) 与通胀预期 (Breakeven {f2(v_bei)}%) 的边际变化。'},
    'keySignals': [
        {'title': f'10Y 国债 {f2(v_10y)}%',
         'meaning':(
             '长端利率上行是本周资产重定价核心, 实际利率驱动为主。'
             if (tfm('dgs10').get('w') or 0) > 0
             else ('长端利率回落, 估值压力缓和。'
                   if (tfm('dgs10').get('w') or 0) < 0
                   else '长端利率横盘, 方向待确认。')),
         'direction': _msig(dir_of(tfm('dgs10').get('w')), False)},
        {'title': f'10Y-2Y 利差 {spread_10_2:+.0f}bp',
         'meaning':(
             '曲线陡峭化 (长端上行更快), 反映再通胀或紧缩预期。'
             if (spread_10_2 or 0) > 0
             else ('曲线倒挂, 衰退预警信号。'
                   if (spread_10_2 or 0) < 0
                   else '曲线平坦, 方向中性。')),
         'direction': _msig(dir_of(((tfm('dgs10').get('w') or 0)-(tfm('dgs2').get('w') or 0))), False)},
        _tips_signal,
    ],
    'metrics': [
        rate_metric('联邦基金利率(上限)','ffr_up','FFR'),
        rate_metric('2Y 国债','dgs2','DGS2'),
        rate_metric('10Y 国债','dgs10','DGS10'),
        rate_metric('30Y 国债', _30y_key, '^TYX' if _30y_key=='tyx' else 'DGS30'),
        rate_metric('10Y 实际利率','tips10','TIPS'),
        {'label':'10Y-2Y 利差','value':f'{spread_10_2/100:.2f}%' if spread_10_2 is not None else '—',
         'change':f'{((tfm("dgs10")["d"] or 0)-(tfm("dgs2")["d"] or 0))*100:+.1f}bp' if (tfm("dgs10")["d"] is not None and tfm("dgs2")["d"] is not None) else '—',
         'dir':'up' if ((spread_10_2 or 0) > 0) else ('down' if ((spread_10_2 or 0) < 0) else 'neutral'),
         'tag':'Spread','percentile':50,'signal':'mixed',
         'meaning':f'曲线{"陡峭化" if (spread_10_2 or 0)>0 else ("倒挂" if (spread_10_2 or 0)<0 else "平坦")} · 利差 {spread_10_2:+.0f}bp',
         'changes':{'d':round(((tfm("dgs10")["d"] or 0)-(tfm("dgs2")["d"] or 0))*100,1) if (tfm("dgs10")["d"] is not None and tfm("dgs2")["d"] is not None) else None,
                    'w':round(((tfm("dgs10")["w"] or 0)-(tfm("dgs2")["w"] or 0))*100,1) if (tfm("dgs10")["w"] is not None and tfm("dgs2")["w"] is not None) else None,
                    'm':round(((tfm("dgs10")["m"] or 0)-(tfm("dgs2")["m"] or 0))*100,1) if (tfm("dgs10")["m"] is not None and tfm("dgs2")["m"] is not None) else None,
                    'h6':round(((tfm("dgs10")["h6"] or 0)-(tfm("dgs2")["h6"] or 0))*100,1) if (tfm("dgs10")["h6"] is not None and tfm("dgs2")["h6"] is not None) else None},
         'sparkline':[round((a-b),2) for a,b in zip(series90('dgs10')[-30:],series90('dgs2')[-30:])]},
        rate_metric('10Y 通胀预期','bei10','Breakeven'),
        rate_metric('SOFR','sofr','SOFR'),
    ],
    'trendData': [
        {'name':'2Y 国债(政策预期)','unit':'bp','current':f2(v_2y)+'%','changes':rate_changes('dgs2'),'meaning':trend_meaning('2Y',{'d':tfm('dgs2')['d']*100,'w':tfm('dgs2')['w']*100,'m':tfm('dgs2')['m']*100,'h6':(tfm('dgs2')['h6']*100 if tfm('dgs2')['h6'] else None)})},
        {'name':'10Y 国债(长端锚)','unit':'bp','current':f2(v_10y)+'%','changes':rate_changes('dgs10'),'meaning':'四尺度全部上行——长端抛售是确立趋势' if (tfm('dgs10')['w'] or 0)>0 else '长端回落'},
        {'name':'30Y 国债(期限溢价)','unit':'bp','current':f2(v_30y)+'%','changes':rate_changes(_30y_key),'meaning':'比10Y涨得更快, 财政供给担忧在定价'},
        {'name':'10Y 实际利率','unit':'bp','current':f2(v_tips)+'%','changes':rate_changes('tips10'),'meaning':'估值压力持续累积'},
        {'name':'10Y Breakeven(通胀预期)','unit':'bp','current':f2(v_bei)+'%','changes':rate_changes('bei10'),'meaning':'缓慢爬升, 通胀预期未脱锚' if (tfm('bei10')['m'] or 0)>0 else '通胀预期回落'},
        {'name':'10Y-2Y 利差','unit':'bp','current':f'{spread_10_2:+.0f}bp','changes':{'d':round((tfm("dgs10")["d"]-tfm("dgs2")["d"])*100,1),'w':round((tfm("dgs10")["w"]-tfm("dgs2")["w"])*100,1),'m':round((tfm("dgs10")["m"]-tfm("dgs2")["m"])*100,1),'h6':(round((tfm("dgs10")["h6"]-tfm("dgs2")["h6"])*100,1) if tfm("dgs10")["h6"] and tfm("dgs2")["h6"] else None)},'meaning':'曲线陡峭化/正常化'},
    ],
    'yieldCurve': {
        'maturities':['1M','3M','6M','1Y','2Y','3Y','5Y','7Y','10Y','20Y','30Y'],
        'today': curve_snapshot(0),
        'oneMonthAgo': curve_snapshot(21),
        'oneYearAgo': curve_snapshot(252),
    },
    'chartData': {'labels': _dates_for('dgs10'), 'series': {
        '10Y名义': series90('dgs10'), '10Y实际': series90('tips10'), '2Y': series90('dgs2'), '30Y': series90(_30y_key)}},
    'yieldTrendsChart': _build_yield_trends_chart(),
    'spreadData': {'labels': _dates_for('dgs10'), 'series': {
        '10Y-2Y利差': [round((a-b),2) for a,b in zip(series90('dgs10'), series90('dgs2'))],
        '通胀预期(Breakeven)': series90('bei10')}},

    # ===== 利率 → 资产传导机制 (2026-08-17) =====
    'transmissionMap': {
        'hub': '收益率曲线 (水平 + 斜率 + 实际利率) — 全市场折现率与金融条件的定价锚',
        'channels': [
            {'key': 'discount', 'label': '通道A · 折现率', 'color': '#a32d2d',
             'desc': '利率水平 → 贴现率 → 全资产估值 (长久期最敏感)'},
            {'key': 'curve', 'label': '通道B · 曲线斜率', 'color': '#185FA5',
             'desc': '10Y-2Y 利差 → 增长/衰退预期 + 银行净息差'},
            {'key': 'real', 'label': '通道C · 实际利率', 'color': '#0F6E56',
             'desc': 'TIPS 实际利率 → 黄金/成长股的核心锚'},
        ],
        'indicators': [
            {
                'tag': '2Y', 'name': '2Y 国债 (政策预期)', 'freq': '日度',
                'channel': 'discount', 'primary': '短端利率路径',
                'impact': [
                    {'asset': '短债', 'dir': 'up', 'when': '上行', 'why': '加息/不降息定价'},
                    {'asset': '银行股', 'dir': 'up', 'when': '上行', 'why': '净息差改善'},
                    {'asset': '成长股', 'dir': 'down', 'when': '上行', 'why': '折现率↑'},
                    {'asset': '美元', 'dir': 'up', 'when': '上行', 'why': '利差优势'},
                ],
                'longTerm': '2Y 是政策路径的镜像: 上行=紧缩预期(利空长久期/利多价值), 下行=宽松预期(利多成长/黄金)',
                'current': f'2Y {f2(v_2y)}%' + (f' (月Δ{tfm("dgs2")["m"]*100:+.0f}bp)' if tfm("dgs2")["m"] is not None else ''),
            },
            {
                'tag': '10Y', 'name': '10Y 国债 (长端锚)', 'freq': '日度',
                'channel': 'discount', 'primary': '名义增长+供给',
                'impact': [
                    {'asset': '股市', 'dir': 'down', 'when': '上行', 'why': '折现率↑+增长溢价↓'},
                    {'asset': '长债', 'dir': 'down', 'when': '上行', 'why': '价格反向'},
                    {'asset': '房地产', 'dir': 'down', 'when': '上行', 'why': '按揭成本↑'},
                    {'asset': '黄金', 'dir': 'down', 'when': '上行', 'why': '机会成本↑ (无息资产)'},
                ],
                'longTerm': '10Y 高位 (分位极值) 是成长股估值的最大逆风; 破关键位 (4.5/5.0%) 触发衍生品止损与目标波动率基金调仓',
                'current': f'10Y {f2(v_10y)}% (分位 {_r_10y_pct})',
            },
            {
                'tag': 'Spread', 'name': '10Y-2Y 利差 (曲线斜率)', 'freq': '日度',
                'channel': 'curve', 'primary': '增长/衰退预期',
                'impact': [
                    {'asset': '银行股', 'dir': 'up', 'when': '陡峭化', 'why': '净息差↑'},
                    {'asset': '小盘股', 'dir': 'up', 'when': '陡峭化', 'why': '增长预期↑'},
                    {'asset': '高收益债', 'dir': 'down', 'when': '倒挂', 'why': '衰退→违约风险'},
                    {'asset': '股市', 'dir': 'down', 'when': '倒挂', 'why': '衰退预警 (12-18月前瞻)'},
                ],
                'longTerm': '利差倒挂 = 经典衰退先行指标 (领先后续 12-18 月); 由倒挂转陡峭 = 衰退交易启动/经济确认走弱',
                'current': f'10Y-2Y {spread_10_2:+.0f}bp ({_rates_label.split("·")[0] if "·" in _rates_label else _rates_label})',
            },
            {
                'tag': 'TIPS', 'name': '实际利率 (TIPS 10Y)', 'freq': '日度',
                'channel': 'real', 'primary': '黄金/成长锚',
                'impact': [
                    {'asset': '黄金', 'dir': 'down', 'when': '上行', 'why': '持有机会成本↑ (核心负相关)'},
                    {'asset': '成长股', 'dir': 'down', 'when': '上行', 'why': '真实折现率↑'},
                    {'asset': '美元', 'dir': 'up', 'when': '上行', 'why': '实际回报吸引力'},
                ],
                'longTerm': '实际利率是黄金与长久期成长股的第一定价因子 (2022 年双杀主因); 实际利率高位=黄金的逆风, 但央行购金可部分脱钩',
                'current': f'TIPS 10Y {f2(v_tips)}%',
            },
            {
                'tag': 'BEI', 'name': '通胀预期 (Breakeven)', 'freq': '日度',
                'channel': 'real', 'primary': '通胀锚定',
                'impact': [
                    {'asset': 'TIPS', 'dir': 'up', 'when': '上行', 'why': '通胀保护需求↑'},
                    {'asset': '商品', 'dir': 'up', 'when': '上行', 'why': '通胀对冲'},
                    {'asset': '长债', 'dir': 'down', 'when': '上行', 'why': '通胀溢价↑'},
                    {'asset': '黄金', 'dir': 'up', 'when': '上行', 'why': '通胀避险'},
                ],
                'longTerm': 'BEI 上行 = 通胀预期脱锚风险 (Fed 被迫更鹰); 回落 = 宽松空间打开; 与油价联动最紧',
                'current': f'BEI 10Y {f2(v_bei)}%',
            },
        ],
    },
    'detailedTable': [
        {'maturity':'2年','rate':f2(v_2y)+'%','change':rate_chg_bp('dgs2'),'realRate':f2(val('tips2') if val('tips2') else (val('tips10')-0.5))+'%','breakeven':f2(val('bei2') if val('bei2') else (v_2y-(val('tips10')-0.5)))+'%','source':'DGS2'},
        {'maturity':'5年','rate':f2(val('dgs5'))+'%','change':rate_chg_bp('dgs5'),'realRate':f2(val('tips5'))+'%','breakeven':f2(val('bei5') if val('bei5') else (val('dgs5')-val('tips5')))+'%','source':'DGS5'},
        {'maturity':'10年','rate':f2(v_10y)+'%','change':rate_chg_bp('dgs10'),'realRate':f2(v_tips)+'%','breakeven':f2(v_bei)+'%','source':'DGS10'},
        {'maturity':'30年','rate':f2(v_30y)+'%','change':rate_chg_bp(_30y_key),'realRate':f2(val('tips30'))+'%','breakeven':f2(val('bei30') if val('bei30') else (v_30y-val('tips30')))+'%','source':('Yahoo ^TYX' if _30y_key=='tyx' else 'FRED DGS30')},
    ],
    'analystView': {
        'risk-off': f'利率环境偏紧: 10Y {f2(v_10y)}% (近1年分位 {_r_10y_pct}), 曲线熊陡 {spread_10_2:+.0f}bp——长端上行快于短端, 通常对应增长/供给驱动而非纯货币紧缩。资产定价视角: 实际利率 ({f2(v_tips)}%) 是成长股估值的核心折现率, 通胀预期 ({f2(v_bei)}%) 决定名义端; 当前实际利率高位 + 分位极值, 长久期成长资产 (纳指/半导体/未盈利科技) 的估值压缩风险最高, 而短久期价值/金融板块相对受益于陡峭曲线。风险事件: 若 2Y 补涨 (曲线熊平) 说明紧缩向短端传导, 对全市场估值最不利。',
        'risk-on': f'利率环境友好: 曲线 {spread_10_2:+.0f}bp (牛平/正常化), 短端下行隐含降息定价。资产定价视角: 实际利率 ({f2(v_tips)}%) 回落 = 折现率下行, 直接利好长久期资产 (成长股/长久期债券); 通胀预期 ({f2(v_bei)}%) 温和 = 名义利率受控, 权益风险溢价得以维持。这是典型的"分母端"行情——估值扩张而非盈利驱动, 需警惕利率反弹即估值回落的反身性。',
        'mixed': f'利率结构由实际利率 ({f2(v_tips)}%) 与通胀预期 ({f2(v_bei)}%) 共同决定, 曲线 {spread_10_2:+.0f}bp。资产定价视角: 当前处于"增长驱动陡峭化"阶段——长端上行但短端平稳, 历史上股债可共存 (盈利盖过折现率); 关键分水岭是 2Y 是否重新定价: 若 2Y 补涨 (熊平) 意味着紧缩向短端传导, 权益估值与信用利差将同时承压, 此时防御 (现金/短债/黄金) 相对占优。',
    }[_rates_signal],
    'whatToWatch': [
        {'trigger':'<span class="watch-threshold">10Y 突破 4.85%</span>','implication':'触及年内高点, 系统性 CTA 抛售债券','status':f'距离 {max(0,4.85-v_10y):.2f}bp'},
        {'trigger':'Breakeven 突破 <span class="watch-threshold">2.90%</span>','implication':'通胀预期脱锚信号, 美联储转向鹰派','status':f'距离 {max(0,2.90-v_bei):.2f}bp'},
        {'trigger':'2Y 突破 <span class="watch-threshold">4.50%</span>','implication':'市场取消降息定价, 曲线熊平','status':f'距离 {max(0,4.50-v_2y):.2f}bp'},
    ],
    'chartNotes': {
        'spreadNote': f'10Y-2Y 利差 {spread_10_2/100:.2f}% ({spread_10_2:+.0f}bp) · Breakeven {f2(v_bei)}% (1年分位 {pct("bei10")})',
        'trendNote': f'10Y 周Δ{bp(tfm("dgs10")["w"]*100 if tfm("dgs10")["w"] is not None else None)} / 月Δ{bp(tfm("dgs10")["m"]*100 if tfm("dgs10")["m"] is not None else None)} / 半年Δ{bp(tfm("dgs10")["h6"]*100 if tfm("dgs10")["h6"] is not None else None)} · 2Y 周Δ{bp(tfm("dgs2")["w"]*100 if tfm("dgs2")["w"] is not None else None)}',
    },
    # ===== 美国国债拍卖利率追踪 (Treasury Fiscal Data auctions_query) =====
    'auctions': _build_treasury_auctions(C.get('treasury_auctions')),
}

# ====== 美联储 ======
v_walcl = val('walcl'); v_rrp2 = val('rrp'); v_tga2 = val('tga'); v_res = val('resbal')
v_netliq = val('netliq')
# Fed regime (2026-08-12 优化): 市场隐含路径(12个月降/加息次数) + 实际利率 + QT 缩表
# _impl_cuts12/_impl_hikes12 由短端曲线 (3M/6M/1Y/2Y) 反推, 见利率板块
_ff = val('ffr_up'); _y2_f = val('dgs2')
_fed_cuts = _impl_cuts12 or 0
_fed_hikes = _impl_hikes12 or 0
_fed_tips_m = tfm('tips10').get('m') or 0
_fed_walcl_w = tfm('walcl').get('w') or 0   # 缩表周变化 ($B)
_fed_signal = 'mixed'
if _ff is not None and _y2_f is not None:
    if _fed_cuts >= 2:
        _fed_signal = 'risk-on'                                   # 市场定价 2 次+降息 = 宽松预期
    elif _fed_hikes >= 2:
        _fed_signal = 'risk-off'                                  # 定价 2 次+加息 = 收紧预期
    elif _fed_cuts == 1:
        _fed_signal = 'risk-on' if _fed_tips_m < 0 else 'mixed'   # 1 次降息 + 实际利率回落 → 偏宽松
    elif _fed_hikes == 1:
        _fed_signal = 'mixed'                                     # 1 次加息预期 → 观望
_fed_label = f'宽松预期 ({_fed_cuts} 次降息定价)' if _fed_signal == 'risk-on' else (
             f'收紧预期 ({_fed_hikes} 次加息定价)' if _fed_signal == 'risk-off' else '观望/鹰鸽分化')

# ====== 最近一次联邦基金目标区间变动 (数据驱动, 消除"永远维持不变"的硬编码叙事) ======
# 加息/降息落地后, regime 描述/利率卡片/政策表若仍写死"维持", 会与已变动的区间自相矛盾。
# 这里从 ffr_up 序列回看最近一次值变动, 自动判定动作与幅度; 变动超过 FRESH_DAYS 天后回归"维持"表述。
def _policy_last_move():
    arr = s('ffr_up')
    if not arr:
        return None
    d_last, v_last = arr[-1]
    prev = next(((d, v) for d, v in reversed(arr[:-1]) if v != v_last), None)
    if prev is None:
        return None
    chg_bp = int(round((v_last - prev[1]) * 100))
    if chg_bp == 0:
        return None
    try:
        days = (datetime.datetime.now() - datetime.datetime.strptime(d_last, '%Y-%m-%d')).days
    except Exception:
        days = None
    return {'date': d_last, 'days_ago': days, 'from': prev[1], 'to': v_last,
            'bp': chg_bp, 'action': '加息' if chg_bp > 0 else '降息'}

_PMOVE = _policy_last_move()
_PMOVE_FRESH_DAYS = 45   # 决议后 45 天内, 卡片/政策表标注实际变动而非"维持"
_pmove_fresh = bool(_PMOVE and _PMOVE['days_ago'] is not None and _PMOVE['days_ago'] <= _PMOVE_FRESH_DAYS)
_pm_chg = (f"{'+' if _PMOVE['bp'] > 0 else ''}{_PMOVE['bp']}bp" if _pmove_fresh else '维持')
_pm_dir = ('up' if _PMOVE['bp'] > 0 else 'down') if _pmove_fresh else 'neutral'
_pm_note = (f"{_PMOVE['date']} {_PMOVE['action']} {abs(_PMOVE['bp'])}bp" if _pmove_fresh else '2026年以来区间')
_pm_meaning = (('限制性立场强化 (新近加息)' if _PMOVE['bp'] > 0 else '限制性立场松动 (新近降息)') if _pmove_fresh else '限制性立场未变')
_pm_regime_txt = (f"已于 {_PMOVE['date']} {_PMOVE['action']} {abs(_PMOVE['bp'])}bp" if _pmove_fresh else '维持不变')
if _PMOVE:
    print(f'[gen_datajs] 目标区间最近变动: {_PMOVE["date"]} {_PMOVE["action"]} {_PMOVE["bp"]}bp '
          f'(距今 {_PMOVE["days_ago"]} 天, {"计入叙事" if _pmove_fresh else "已过叙事窗口"})', file=sys.stderr, flush=True)

# IORB / SOFR 卡片说明 (2026-09-17 加息后新增): IORB 在决议日随目标区间同步跳升, 而 SOFR 由 NY Fed
# 次一工作日才发布 → 决议后 1-2 天内两者"最近观测日"不同, 若直接拿最新值相减会呈现
# 3.64% vs 3.90% = -26bp 的假利差。这里把滞后如实写明, 并给出共同交易日口径的利差 (与流动性板块同源)。
_iorb_d_bp = round((tfm('iorb').get('d') or 0) * 100, 1)
_iorb_meaning = (f'准备金利率, 已于 {_md(_iorb_last_date)} 随决议同步调整 {bp(_iorb_d_bp)}'
                 if abs(_iorb_d_bp) > 0.05 else '准备金利率, 与目标区间同步')
if _sofr_last_date and _iorb_last_date and _sofr_last_date != _iorb_last_date:
    _sofr_meaning = (f'{_md(_sofr_last_date)} 数据, 未反映 {_md(_iorb_last_date)} 的 IORB 调整; '
                     f'同交易日口径 {_sofr_iorb_str}')
else:
    _sofr_meaning = (('低于' if (_sofr_iorb_gap or 0) < 0 else '高于')
                     + f' IORB {bp(abs((_sofr_iorb_gap or 0)*100))}, '
                     + ('融资充裕' if (_sofr_iorb_gap or 0) < 0 else '融资偏紧'))

DATA['fed'] = {
    'regime': {'label':_fed_label,'signal':_fed_signal,'confidence':_confidence(_fed_signal, _ff is not None, _y2_f is not None, v_walcl is not None, v_rrp2 is not None),
        'description':f'政策利率 {f2(val("ffr_lo"))}%-{f2(val("ffr_up"))}% {_pm_regime_txt}, 市场通过 2Y 国债定价未来政策路径。缩表 (WALCL {comma(v_walcl/1000000,1)}T, 周 {bp(tfm("walcl")["w"]/1000, "$B")}) 持续推进, RRP 缓冲 (${f2(v_rrp2)}B) 已耗尽, 未来 QT 将更直接影响准备金。'},
    'keySignals': [
        {'title':f'RRP 余额 ${f2(v_rrp2)}B',
         'meaning':(
             '货币市场基金可搬回美联储的钱持续耗尽, 未来缩表冲击无缓冲。'
             if (tfm('rrp').get('w') or 0) < 0
             else ('RRP 回升, 缓冲边际增厚。'
                   if (tfm('rrp').get('w') or 0) > 0
                   else 'RRP 持平。')),
         'direction':_msig(dir_of(tfm('rrp').get('w')), False)},
        {'title':f'WALCL {comma(v_walcl/1000000,1)}T',
         'meaning':(
             'QT 每周缩减, 净流动性的稳定逆风。'
             if (tfm('walcl').get('w') or 0) < 0
             else ('扩表, 净流动性顺风。'
                   if (tfm('walcl').get('w') or 0) > 0
                   else '资产负债表规模持平。')),
         'direction':_msig(dir_of(tfm('walcl').get('w')), False)},
        {'title':f'银行准备金 {comma(v_res/1000000,2)}T',
         'meaning':(
             '准备金回落, 充裕度下滑。'
             if (tfm('resbal').get('w') or 0) < 0
             else ('准备金回升, 充裕度改善。'
                   if (tfm('resbal').get('w') or 0) > 0
                   else '准备金持平, 仍处充裕区间。')),
         'direction':_msig(dir_of(tfm('resbal').get('w')), True)},
    ],
    'metrics': [
        {'label':'总资产','value':f'${comma(v_walcl/1000000,2)}T','change':wk('walcl'),'dir':'down','tag':'WALCL','percentile':pct('walcl'),'signal':_msig(dir_of(tfm("walcl")["w"]), False),'meaning':'缩表持续推进','changes':wk_dict('walcl'),'sparkline':series30('walcl')},
        {'label':'联邦基金利率(上限)','value':f'{f2(val("ffr_up"))}%','change':_pm_chg,'dir':_pm_dir,'tag':'FFR','percentile':pct('ffr_up'),'signal':_msig(dir_of(tfm("ffr_up")["w"]), False),'meaning':_pm_meaning,'changes':{k:(bp(tfm("ffr_up")[k]*100) if tfm("ffr_up")[k] is not None else '—') for k in ('d','w','m','h6')},'sparkline':series30('ffr_up')},
        {'label':'国债持仓','value':f'${comma(val("treast")/1000000,2)}T','change':wk('treast'),'dir':'down','tag':'TREAST','percentile':pct('treast'),'signal':_msig(dir_of(tfm("treast")["w"]), False),'meaning':'被动缩表, 节奏可控','changes':wk_dict('treast'),'sparkline':series30('treast')},
        {'label':'MBS 持仓','value':f'${comma(val("mbst")/1000000,2)}T','change':wk('mbst'),'dir':'down','tag':'MBST','percentile':pct('mbst'),'signal':_msig(dir_of(tfm("mbst")["w"]), False),'meaning':'提前还款低迷, MBS缩减慢','changes':wk_dict('mbst'),'sparkline':series30('mbst')},
        {'label':'银行准备金','value':f'${comma(v_res/1000000,2)}T','change':f'+${comma(tfm("resbal")["w"]/1000,0)}B/周','dir':'up','tag':'WRESBAL','percentile':pct('resbal'),'signal':_msig(dir_of(tfm("resbal")["w"]), True),'meaning':'充裕区间','changes':wk_dict('resbal'),'sparkline':series30('resbal')},
        {'label':'RRP 余额','value':f'${f2(v_rrp2)}B','change':f'{bp(tfm("rrp")["w"], "$B")}', 'dir':dir_of(tfm("rrp")["w"]),'tag':'RRP','percentile':pct('rrp'),'signal':_msig(dir_of(tfm("rrp")["w"]), False),'meaning':'缓冲耗尽','changes':{k:(bp(tfm("rrp")[k], "$B") if tfm("rrp")[k] is not None else '—') for k in ('d','w','m','h6')},'sparkline':series30('rrp')},
        {'label':'IORB','value':f'{f2(val("iorb"))}%','change':rate_chg_bp('iorb'),'dir':dir_of(tfm("iorb")["d"]),'tag':'IORB','percentile':pct('iorb'),'signal':_msig(dir_of(tfm("iorb")["w"]), False),'meaning':_iorb_meaning,'changes':{k:(bp(tfm("iorb")[k]*100) if tfm("iorb")[k] is not None else '—') for k in ('d','w','m','h6')},'sparkline':series30('iorb')},
        {'label':'SOFR','value':f'{f2(val("sofr"))}%','change':rate_chg_bp('sofr'),'dir':dir_of(tfm("sofr")["d"]),'tag':'SOFR','percentile':pct('sofr'),'signal':_msig(dir_of(tfm("sofr")["d"]), False),'meaning':_sofr_meaning,'changes':{k:(bp(tfm("sofr")[k]*100) if tfm("sofr")[k] is not None else '—') for k in ('d','w','m','h6')},'sparkline':series30('sofr')},
    ],
    'trendData': [
        {'name':'美联储总资产','unit':'$B','current':f'${comma(v_walcl/1000000,2)}T','changes':{k:(round(tfm("walcl")[k]/1000,1) if tfm("walcl")[k] else None) for k in ('d','w','m','h6')},'meaning':'缩表速度恒定, 净流动性的稳定逆风'},
        {'name':'银行准备金','unit':'$B','current':f'${comma(v_res/1000000,2)}T','changes':{k:(round(tfm("resbal")[k]/1000,1) if tfm("resbal")[k] else None) for k in ('d','w','m','h6')},'meaning':'近月回升但半年仍低, 3万亿关口是关键'},
        {'name':'RRP 余额','unit':'$B','current':f'${f2(v_rrp2)}B','changes':{k:(round(tfm("rrp")[k],3) if tfm("rrp")[k] is not None else None) for k in ('d','w','m','h6')},'meaning':'缓冲实质归零的结构事件'},
        {'name':'TGA 余额','unit':'$B','current':f'${comma(v_tga2,1)}B' if v_tga2 else '—','changes':{k:(round(tfm("tga")[k],1) if tfm("tga")[k] is not None else None) for k in ('d','w','m','h6')},'meaning':'财政部现金, 上升则抽水'},
    ],
    'chartData': {'labels': _dates_for('walcl'), 'series': {
        '总资产': [round(x/1e6,2) for x in series90('walcl')], '国债': [round(x/1e6,2) for x in series90('treast')], 'MBS': [round(x/1e6,2) for x in series90('mbst')]}},
    'policyTable': [
        {'item':'联邦基金利率目标区间','value':f'{f2(val("ffr_lo"))}% - {f2(val("ffr_up"))}%','change':_pm_chg,'note':_pm_note},
        {'item':'IORB (准备金利息)','value':f'{f2(val("iorb"))}%','change':rate_chg_bp('iorb'),'note':f'SOFR-IORB = {_sofr_iorb_str}'},
        {'item':'ON RRP 利率','value':f'{f2(val("iorb")-0.1)}%','change':rate_chg_bp('iorb'),'note':f'RRP 余额仅 ${f2(v_rrp2)}B'},
        {'item':'QT 国债月度上限','value':'$250亿','change':'维持','note':'被动缩减'},
        {'item':'QT MBS 月度上限','value':'$150亿','change':'维持','note':'被动缩减'},
    ],
    'fomcTimeline': build_fomc_timeline(),
    'speeches': [
        {'date':'07-22','speaker':'Powell 鲍威尔','title':'半年度货币政策报告','stance':'neutral','key':'通胀仍高于目标但取得进展; 就业降温; 数据支持则可能降息','hawkishScore':5},
        {'date':'07-19','speaker':'Waller 沃勒','title':'通胀前景','stance':'dovish','key':'通胀向2%靠拢趋势明确, 降息时机已近','hawkishScore':3},
        {'date':'07-18','speaker':'Bostic 博斯蒂克','title':'经济展望','stance':'hawkish','key':'通胀粘性犹存, 不应急于降息','hawkishScore':7},
        {'date':'07-15','speaker':'Bowman 鲍曼','title':'银行业会议','stance':'hawkish','key':'通胀上行风险仍存, 降息需谨慎','hawkishScore':8},
        {'date':'07-12','speaker':'Goolsbee 古尔斯比','title':'芝加哥经济俱乐部','stance':'dovish','key':'就业正常化, 利率需随通胀回落下降','hawkishScore':3},
        {'date':'07-10','speaker':'Daly 戴利','title':'旧金山联储访谈','stance':'neutral','key':'对降息持开放态度, 取决于数据','hawkishScore':5},
    ],
    'hawkishDovish': {'score':_hawk_score_data,'label':_hawk_label_data,
        'isDataDriven': True,
        'method': f'基于2Y利率变化(周{_v_2y_week:+.0f}bp/月{_v_2y_month:+.0f}bp)自动计算',
        'officials':[
            {'name':'Warsh','role':'主席','score':7,'stance':'hawkish'},
            {'name':'Powell','role':'理事','score':5,'stance':'neutral'},
            {'name':'Williams','role':'纽约联储','score':5,'stance':'neutral'},
            {'name':'Waller','role':'理事','score':3,'stance':'dovish'},
            {'name':'Bowman','role':'理事','score':8,'stance':'hawkish'},
            {'name':'Bostic','role':'亚特兰大','score':7,'stance':'hawkish'},
            {'name':'Daly','role':'旧金山','score':5,'stance':'neutral'},
            {'name':'Goolsbee','role':'芝加哥','score':3,'stance':'dovish'},
        ],
        # 'ratePath' 在 _econ_regime 定义后填充 (2169行后)
        'ratePath': {'nextMeeting': _NEXT_FOMC or '2026-09-15', 'pending': True},
    },

    # ===== 美联储政策 → 资产传导机制 (2026-08-17) =====
    'transmissionMap': {
        'hub': '政策利率路径 (降息/维持/加息) + 资产负债表操作 (QT) — 改变全市场折现率与流动性',
        'channels': [
            {'key': 'discount', 'label': '通道A · 利率路径', 'color': '#a32d2d',
             'desc': '政策预期 → 短端利率 → 折现率 → 全资产估值'},
            {'key': 'liquidity', 'label': '通道B · 资产负债表', 'color': '#185FA5',
             'desc': 'QT/扩表 → 准备金/流动性 → 风险资产水位'},
            {'key': 'guidance', 'label': '通道C · 前瞻指引', 'color': '#0F6E56',
             'desc': '官员表态/点阵图 → 预期差 → 波动率'},
        ],
        'indicators': [
            {
                'tag': 'RatePath', 'name': '政策利率路径', 'freq': 'FOMC 8次/年',
                'channel': 'discount', 'primary': '折现率中枢',
                'impact': [
                    {'asset': '短债', 'dir': 'up', 'when': '降息', 'why': '政策利率↓直接传导'},
                    {'asset': '股市', 'dir': 'up', 'when': '降息', 'why': '折现率↓→估值扩张'},
                    {'asset': '美元', 'dir': 'down', 'when': '降息', 'why': '利差收窄'},
                    {'asset': '黄金', 'dir': 'up', 'when': '降息', 'why': '实际利率↓'},
                    {'asset': '加密', 'dir': 'up', 'when': '降息', 'why': '流动性预期↑'},
                ],
                'longTerm': '降息周期 = 股债双牛(温和衰退除外); 加息周期 = 成长/长久期承压, 价值/现金占优; 当前市场定价维持 {_hold_prob:.0f}% / 加息 {_hike_prob:.0f}% / 降息 {_cut_prob:.0f}%',
                'current': f'下次会议 {_NEXT_FOMC or "9/15"} · 维持 {_hold_prob:.0f}% / 加息 {_hike_prob:.0f}% / 降息 {_cut_prob:.0f}%' if _hold_prob else '数据暂缺',
            },
            {
                'tag': 'QT', 'name': '缩表 QT', 'freq': '周度',
                'channel': 'liquidity', 'primary': '流动性抽水',
                'impact': [
                    {'asset': '准备金', 'dir': 'down', 'when': '继续', 'why': '每缩一美元直击准备金 (RRP 耗尽后)'},
                    {'asset': '长债', 'dir': 'down', 'when': '继续', 'why': '供给↑+久期溢价↑'},
                    {'asset': '银行股', 'dir': 'down', 'when': '加速', 'why': '准备金稀缺→融资成本↑'},
                    {'asset': '风险资产', 'dir': 'down', 'when': '加速', 'why': '流动性收缩逆风'},
                ],
                'longTerm': 'QT 终点 = 准备金接近稀缺区(3万亿) 或 RRP 耗尽后融资压力出现; 停止 QT 是流动性拐点的关键信号',
                'current': 'WALCL ' + (f'${comma(v_walcl/1000000,1)}T' if v_walcl else '—') + ' · 周' + (wk('walcl') if 'wk' in dir() else ''),
            },
            {
                'tag': 'RRP', 'name': 'RRP 缓冲', 'freq': '日度',
                'channel': 'liquidity', 'primary': 'QT 缓冲垫',
                'impact': [
                    {'asset': '准备金', 'dir': 'down', 'when': '耗尽', 'why': '货币基金资金回流美联储停止→QT 直接冲击准备金'},
                    {'asset': '回购', 'dir': 'up', 'when': '耗尽', 'why': '资金争夺风险↑'},
                ],
                'longTerm': 'RRP 耗尽是结构性转折: 此后 QT 每缩 1 美元 = 准备金 -1 美元 (此前由 RRP 吸收), 融资市场敏感度倍增',
                'current': '$' + (f'{v_rrp2:.0f}B' if v_rrp2 is not None else '—') + ' (已耗尽)',
            },
            {
                'tag': 'Guidance', 'name': '前瞻指引/官员表态', 'freq': '持续',
                'channel': 'guidance', 'primary': '预期管理',
                'impact': [
                    {'asset': '2Y 国债', 'dir': 'down', 'when': '鸽派', 'why': '降息定价↑'},
                    {'asset': '股市', 'dir': 'up', 'when': '鸽派', 'why': '宽松确认'},
                    {'asset': '波动率', 'dir': 'down', 'when': '清晰', 'why': '不确定性下降'},
                    {'asset': '美元', 'dir': 'down', 'when': '鸽派', 'why': '利差收窄'},
                ],
                'longTerm': '点阵图与发布会是季度级路径重定价窗口; 鹰鸽分化公开化 = 政策不确定性上升 = 波动率溢价抬升',
                'current': (f'{_fomc_md} FOMC · 沃什(主席)表态为核心变量' if _fomc_md else '沃什(主席)表态为核心变量'),
            },
            {
                'tag': 'FFR', 'name': '联邦基金利率', 'freq': '会议',
                'channel': 'discount', 'primary': '政策现状',
                'impact': [
                    {'asset': '现金/短债', 'dir': 'up', 'when': '高位', 'why': '无风险收益有吸引力'},
                    {'asset': '高估值成长', 'dir': 'down', 'when': '高位', 'why': '折现率高企'},
                    {'asset': '银行净息差', 'dir': 'up', 'when': '高位', 'why': '贷款利率跟随'},
                ],
                'longTerm': '利率绝对水平决定"现金为王的吸引力" (5%+ 时资金存现金/短债); 是长期风险资产性价比的锚',
                'current': f'{f2(val("ffr_lo"))}%-{f2(val("ffr_up"))}%' if val('ffr_up') else '—',
            },
        ],
    },
    # 'analystView' 在 core_pce_yoy / 超级核心同比算出后填充 (见下方), 避免把通胀数值硬编码进叙事
    'analystView': '',
    'whatToWatch': [
        {'trigger':(f'<span class="watch-threshold">{_fomc_md}</span> FOMC会议' if _fomc_md else '下次 FOMC 会议'),
         'implication':'关注对油价的定性: transitory=利多, persistent risk=利空',
         'status':(f'{_fomc_days}天后' if (_fomc_days is not None and _fomc_days>0) else ('今天' if _fomc_days==0 else ('已召开' if _fomc_days is not None else '即将')))},
        {'trigger':(f'<span class="watch-threshold">{_jh_md}</span> 杰克逊霍尔' if _jh_md else '杰克逊霍尔年会'),
         'implication':(f'主席 {_jh_chair_md} 讲话 · 历史重大政策转向信号窗口' if _jh_chair_md else '历史重大政策转向信号窗口'),
         'status':_jh_status},
        {'trigger':'SRF 使用量突破 <span class="watch-threshold">$50B</span>','implication':'银行主动向美联储借钱, 准备金稀缺确认','status':'当前极少'},
    ],
    'chartNotes': {
        'hawkNote': f'0=极度鸽派 / 10=极度鹰派 · 当前 {_hawk_score_data} {_hawk_label_data} (基于2Y利率自动计算 · 月Δ{_v_2y_month:+.0f}bp)',
        'probNote': '日/周/月/半年变化 → 识别政策预期重定价',  # 占位: 在 ratePath 5 段概率算完后覆盖, 保证与概率条同口径
    },
    'impliedPath': {
        'points': _impl_pts,                       # [{tenor, rate}]
        'currentFF': _ff_up_v,                     # 当前联邦基金目标上限
        'cuts12m': _impl_cuts12,                   # 未来12个月隐含降息次数(每次25bp)
        'hikes12m': _impl_hikes12,                 # 未来12个月隐含加息次数
        'terminal2y': _impl_terminal,              # 2Y=市场隐含~2年后的政策利率
        'signal': _impl_signal,
        'note': '基于收益率曲线短端(3M/6M/1Y/2Y)反推的市场隐含政策利率路径; 2Y相对当前上限的偏离折算为隐含降息/加息次数(每次25bp)'
    },
}

# ====== 流动性 ======
v_nl = val('netliq'); v_rrpn = val('rrp'); v_tgan = val('tga')
# SOFR-IORB 用共同交易日对齐后的利差 (见文件上方 _sofr_iorb_series 说明), 避免决议日伪利差
v_sofr_iorb = _sofr_iorb_gap if _sofr_iorb_gap is not None else (val('sofr')-val('iorb'))
# 流动性 chart 用 TGA 日度日期做 X 轴 (netliq 在 build_data.py 已日度化到 TGA 最新日期; resbal 为周度, 前向填充)
_liq_labels = _dates_for('tga')
# 流动性 regime (2026-08-12 优化): 净流动性水平+趋势 + SOFR-IORB + RRP 缓冲
_nl_m = tfm('netliq')['m']            # 净流动性月变
_nl_v = v_nl                          # 净流动性水平 ($B)
_rrp_w = tfm('rrp').get('w') or 0     # RRP 周变 ($B)
_sofr_gap = (v_sofr_iorb or 0)        # SOFR - IORB 百分点差 (如 0.03 = 3bp), >0 融资紧张
_liq_score = 0
if _nl_m is not None:
    _liq_score += 1 if _nl_m > 0 else -1
if _nl_v is not None:
    _liq_score += 1 if _nl_v > TV('net_liq_easy') else 0   # 净流动性 > $3T 算宽松 (阈值 THRESHOLDS.net_liq_easy)
if _sofr_gap > 0.0001:
    _liq_score -= 1
elif _sofr_gap < -0.0001:
    _liq_score += 1
if _rrp_w > 0:
    _liq_score += 1
elif _rrp_w < 0:
    _liq_score -= 0
_liq_signal = 'risk-on' if _liq_score >= 2 else ('risk-off' if _liq_score <= -2 else 'mixed')
_liq_label = ('流动性充裕 (' + ('数量端回升, 价格端边际偏紧' if _sofr_gap > 0.0001 else '净流动性回升, 资金价格宽松') + ')'
              if _liq_signal == 'risk-on' else
              ('流动性收缩 (净流动性下降 / 融资紧张)' if _liq_signal == 'risk-off' else '流动性中性 (缓冲偏薄但资金价格平静)'))

# LPI (流动性压力指数): 数据驱动合成, 替代硬编码 3.8
# 三子维度各 0-10 分 (越高=压力越大), 权重 45%/35%/20% (与 UI 展示一致)
_lpi_buf = 0.0
if pct('rrp') is not None:
    _lpi_buf = (100 - pct('rrp')) / 100 * 8          # RRP 分位越低=缓冲越薄
if pct('tga') is not None:
    _lpi_buf += pct('tga') / 100 * 2                 # TGA 分位越高=抽水越多
_lpi_buf = min(round(_lpi_buf, 1), 9)
_lpi_fund = 5.0
if v_sofr_iorb is not None:
    _lpi_fund = 8.0 if v_sofr_iorb > 0.0005 else (6.0 if v_sofr_iorb > 0 else (3.0 if v_sofr_iorb > -0.0005 else 1.0))
_lpi_risk = 3.0
if v_vix is not None:
    _lpi_risk = max(_lpi_risk, min(10.0, (v_vix - 12) / 1.5))
if v_hy is not None:
    _lpi_risk = max(_lpi_risk, min(9.0, (v_hy - 3) / 0.7))
_lpi_risk = round(_lpi_risk, 1)
_lpi_score_dyn = round(_lpi_buf * 0.45 + _lpi_fund * 0.35 + _lpi_risk * 0.20, 1)
_lpi_level = '偏紧' if _lpi_score_dyn >= TV('lpi_tight') else ('中性偏紧' if _lpi_score_dyn >= TV('lpi_neutral_tight') else '中性宽松')
_nl_latest = val('netliq'); _nl_m_chg = tfm('netliq')['m']
_lpi_trend = round((_nl_m_chg / _nl_latest) * 100, 1) if (_nl_latest and _nl_m_chg is not None) else 0.0
_lpi_block = {
    'score': _lpi_score_dyn, 'level': _lpi_level, 'trend': f'{_lpi_trend:+.1f}',
    'components': [
        {'name': '结构性缓冲', 'score': _lpi_buf, 'weight': '45%',
         'note': f'RRP 分位 {pct("rrp")}, TGA 分位 {pct("tga")}, 缓冲垫变薄' if (pct('rrp') is not None and pct('tga') is not None) else 'RRP/TGA 数据缺失'},
        {'name': '融资确认', 'score': _lpi_fund, 'weight': '35%',
         'note': f'SOFR-IORB {bp(v_sofr_iorb*100)}, {"已转正(>1bp)" if (v_sofr_iorb or 0) > 0.0001 else ("归零/接近零, 价格平静" if abs(v_sofr_iorb or 0) <= 0.0001 else "为负, 价格无压力")}'},
        {'name': '风险传导', 'score': _lpi_risk, 'weight': '20%',
         'note': f'VIX {f2(v_vix) if v_vix is not None else "—"}, HY OAS {f2(v_hy)+"%" if v_hy is not None else "—"}'},
    ],
    'confirmationConditions': [
        {'name': 'SOFR-IORB 连续转正(>1bp)', 'current': bp(v_sofr_iorb*100),
         'status': '已触发' if (v_sofr_iorb or 0) > 0.0001 else '未触发', 'triggered': (v_sofr_iorb or 0) > 0.0001},
        {'name': 'SRF 出现数十亿级使用', 'current': '无数据', 'status': '未监测', 'triggered': False},
        {'name': 'HY OAS 明显走阔', 'current': f2(v_hy)+'%' if v_hy is not None else '—',
         'status': '已触发' if (v_hy or 0) > TV('hy_oas_wide') else '未触发', 'triggered': (v_hy or 0) > TV('hy_oas_wide')},
        {'name': 'NFCI 转正', 'current': f2(val('nfci')) if val('nfci') is not None else '—',
         'status': '已触发' if (val('nfci') or 0) > 0 else '未触发', 'triggered': (val('nfci') or 0) > 0},
        {'name': 'VIX 升至 20 上方', 'current': f2(v_vix) if v_vix is not None else '—',
         'status': '已触发' if (v_vix or 0) > TV('vix_confirm') else ('接近触发' if (v_vix or 0) > TV('vix_approach') else '未触发'),
         'triggered': (v_vix or 0) > TV('vix_confirm')},
    ],
}
# ===== 2026-09-03 新增: SOFR-IORB 利差历史走势图数据 =====
def _sofr_iorb_spread_chart():
    """SOFR-IORB 利差历史走势 (bp) — 共同交易日对齐 (SOFR 工作日序列 ∩ IORB 日度序列交集)。
    负=准备金充裕, 0附近=充裕与压力分水岭, 转正(>+1bp)=融资紧张第一价格信号。
    SOFR 自 2026-02 起抓取窗口扩至 500 期 (build_data nyfed_sofr(500))。"""
    sofr = s('sofr'); iorb = s('iorb')
    out = {'labels': [], 'series': {'SOFR-IORB': []}, 'latest': None, 'min': None, 'max': None, 'window': ''}
    if not (sofr and iorb):
        return out
    sm = {d: v for d, v in sofr}; im = {d: v for d, v in iorb}
    dates = sorted(set(sm) & set(im))[-500:]
    if len(dates) < 20:
        return out
    vals = []
    for d in dates:
        sv, iv = sm[d], im[d]
        vals.append(round((sv - iv) * 100, 2) if (sv is not None and iv is not None) else None)
    nz = [v for v in vals if v is not None]
    if nz:
        out.update(latest=nz[-1], min=min(nz), max=max(nz),
                   window=f'{dates[0]} → {dates[-1]} · {len(dates)} 个共同交易日 (约{max(1, round(len(dates)/21))}个月)')
    out['labels'] = dates
    out['series'] = {'SOFR-IORB': vals}
    return out

DATA['liquidity'] = {
    'regime': {'label':_liq_label,'signal':_liq_signal,'confidence':_confidence(_liq_signal, v_rrpn is not None, v_nl is not None, v_sofr_iorb is not None),
        'description':f'RRP 仅 ${f2(v_rrpn)}B, 货币市场基金可搬回美联储的钱基本耗尽。TGA 上升与 QT 收缩将更直接影响银行准备金——流动性框架从"有缓冲"切换到"无缓冲"阶段。当前 SOFR-IORB ({bp(v_sofr_iorb*100)}){(" 仍为负, 融资市场尚未出现真实资金争夺" if (v_sofr_iorb or 0) < -0.0001 else (" 接近归零, 价格信号平静但处于分水岭" if abs(v_sofr_iorb or 0) <= 0.0001 else " 已转正(>1bp), 价格信号发出边际争夺压力, 但数量收缩尚未传导为真实流动性事件"))}。'},
    'keySignals': [
        {'title':f'RRP 余额 ${f2(v_rrpn)}B',
         'meaning':(
             'RRP 持续下降, 货币市场基金可搬回美联储的缓冲持续耗尽, 未来 QT 缩表将更直接冲击银行准备金。'
             if (tfm('rrp').get('w') or 0) < 0
             else (f'RRP 边际回升, 资金短暂回流美联储, 银行体系可用流动性边际收紧; 但余额仅 ${f2(v_rrpn)}B, 仍处历史极低水平, 缓冲实质耗尽。'
                   if (tfm('rrp').get('w') or 0) > 0
                   else 'RRP 持平, 缓冲实质归零, QT 已无处可躲。')),
         'direction':_msig(dir_of(tfm('rrp').get('w')), False)},
        {'title':(f'TGA 余额 ${comma(v_tgan,1)}B' if v_tgan else 'TGA 数据缺失'),
         'meaning':(
             f'财政部现金上升=从银行体系抽水; 当前余额 ${comma(v_tgan,1)}B 已处高位, 需警惕后续发债进一步回收流动性。'
             if (tfm('tga').get('w') or 0) > 0
             else (f'财政部现金边际下降=向银行体系回注流动性; 但绝对水平仍处高位 (${comma(v_tgan,1)}B), 宽松幅度受限。'
                   if (tfm('tga').get('w') or 0) < 0
                   else 'TGA 持平。')),
         'direction':_msig(dir_of(tfm('tga').get('w') if v_tgan else None), False)},
        {'title':f'SOFR-IORB {bp(v_sofr_iorb*100)}',
         'meaning':(
             '回购利率转正, 融资市场出现真实资金争夺压力。'
             if (v_sofr_iorb or 0) > 0.0001
             else ('SOFR-IORB 利差归零, 融资市场处于充裕与压力的分水岭; 持续转正才是压力第一确认。'
                   if abs(v_sofr_iorb or 0) <= 0.0001
                   else '回购利率低于准备金利率, 融资充裕; 转正才是压力第一确认信号。')),
         'direction':_msig(('down' if (v_sofr_iorb or 0) < -0.0001 else ('up' if (v_sofr_iorb or 0) > 0.0001 else 'neutral')), False)},
    ],
    'metrics': [
        {'label':'净流动性','value':f'${comma(v_nl/1000,2)}T' if v_nl else '—','change':f'{bp(tfm("netliq")["w"], "$B") if tfm("netliq")["w"] else "—"}','dir':dir_of(tfm("netliq")["w"]) if tfm("netliq")["w"] else 'neutral','tag':'NetLiq','percentile':pct('netliq'),'signal':_msig(dir_of(tfm("netliq")["w"]) if tfm("netliq")["w"] else None, False),'meaning':'WALCL−RRP−TGA','changes':{k:(bp(tfm("netliq")[k], "$B") if tfm("netliq")[k] is not None else '—') for k in ('d','w','m','h6')},'sparkline':series30('netliq')},
        {'label':'美联储总资产','value':f'${comma(v_walcl/1000000,2)}T','change':wk('walcl'),'dir':'down','tag':'WALCL','percentile':pct('walcl'),'signal':_msig(dir_of(tfm("walcl")["w"]), False),'meaning':'QT 第一驱动','changes':wk_dict('walcl'),'sparkline':series30('walcl')},
        {'label':'RRP 余额','value':f'${f2(v_rrpn)}B','change':bp(tfm("rrp")["w"], "$B"),'dir':dir_of(tfm("rrp")["w"]),'tag':'RRP','percentile':pct('rrp'),'signal':_msig(dir_of(tfm("rrp")["w"]), False),'meaning':'缓冲垫耗尽','changes':{k:(bp(tfm("rrp")[k], "$B") if tfm("rrp")[k] is not None else '—') for k in ('d','w','m','h6')},'sparkline':series30('rrp')},
        {'label':'TGA 余额','value':f'${comma(v_tgan,1)}B' if v_tgan else '—','change':(f'{"-" if tfm("tga")["w"]<0 else "+"}${comma(abs(tfm("tga")["w"]),0)}B' if (v_tgan and tfm("tga")["w"] is not None) else '—'),'dir':dir_of(tfm("tga")["w"]) if v_tgan else 'neutral','tag':'TGA','percentile':pct('tga'),'signal':_msig(dir_of(tfm("tga")["w"]) if v_tgan else None, False),'meaning':'财政部抽水','changes':{k:(f'{"-" if tfm("tga")[k]<0 else "+"}${comma(abs(tfm("tga")[k]),0)}B' if (v_tgan and tfm("tga")[k] is not None) else '—') for k in ('d','w','m','h6')},'sparkline':series30('tga')},
        {'label':'银行准备金','value':f'${comma(v_res/1000000,2)}T','change':f'{"-" if tfm("resbal")["w"]<0 else "+"}${comma(abs(tfm("resbal")["w"]/1000),0)}B/周','dir':dir_of(tfm("resbal")["w"]),'tag':'Reserves','percentile':pct('resbal'),'signal':_msig(dir_of(tfm("resbal")["w"]), True),'meaning':'充裕区间下沿','changes':wk_dict('resbal'),'sparkline':series30('resbal')},
        {'label':'SOFR-IORB','value':bp(v_sofr_iorb*100),
         'change': (bp(_sofr_iorb_tf['w']*100) if _sofr_iorb_tf.get('w') is not None else '—'),
         'dir': dir_of(_sofr_iorb_tf.get('w')),
         'tag':'Spread',
         'percentile': (_sofr_iorb_pct if _sofr_iorb_pct is not None else 50),
         'signal':_msig(dir_of(_sofr_iorb_tf.get('w')), False),
         'meaning': f'负值=充裕 (共同交易日 {_md(_sofr_iorb_asof)})',
         # 关键: change/changes/百分位/迷你序列全部取自"共同交易日对齐"的利差序列。
         # 旧写法用 tfm('sofr')-tfm('iorb') 直接相减 → 决议日 IORB 先跳 25bp 而 SOFR 未动,
         # 卡片会显示 -25bp 的幻影日变化; 分位与 sparkline 还错用了 SOFR 价格本身。
         'changes': {k:(bp(_sofr_iorb_tf[k]*100) if _sofr_iorb_tf.get(k) is not None else '—') for k in ('d','w','m','h6')},
         'sparkline': _sofr_iorb_spark},
    ],
    'trendData': [
        {'name':'净流动性','unit':'$B','current':f'${comma(v_nl/1000,2)}T' if v_nl else '—','changes':{k:(round(tfm("netliq")[k],1) if tfm("netliq")[k] is not None else None) for k in ('d','w','m','h6')},'meaning':'收缩趋势, RRP耗尽后斜率变陡'},
        {'name':'RRP 余额','unit':'$B','current':f'${f2(v_rrpn)}B','changes':{k:(round(tfm("rrp")[k],3) if tfm("rrp")[k] is not None else None) for k in ('d','w','m','h6')},'meaning':'缓冲消耗已完成的结构事件'},
        {'name':'TGA 余额','unit':'$B','current':f'${comma(v_tgan,1)}B' if v_tgan else '—','changes':{k:(round(tfm("tga")[k],1) if (v_tgan and tfm("tga")[k] is not None) else None) for k in ('d','w','m','h6')},'meaning':'财政部持续抽水' if (v_tgan and tfm("tga")["w"]) else '—'},
        {'name':'银行准备金','unit':'$B','current':f'${comma(v_res/1000000,2)}T','changes':{k:(round(tfm("resbal")[k]/1000,1) if tfm("resbal")[k] is not None else None) for k in ('d','w','m','h6')},'meaning':'近月回升但半年仍低, 3万亿关键'},
        {'name':'SOFR-IORB','unit':'bp','current':bp(v_sofr_iorb*100),'changes':{k:(round(_sofr_iorb_tf[k]*100,1) if _sofr_iorb_tf.get(k) is not None else None) for k in ('d','w','m','h6')},'meaning':'缓慢向零靠拢, 充裕度边际减弱'},
    ],

    # ===== 流动性 → 资产传导机制 (2026-08-17) =====
    'transmissionMap': {
        'hub': '银行体系准备金水平 (充裕度) — 决定融资市场是否出现真实资金争夺',
        'channels': [
            {'key': 'funding', 'label': '通道A · 融资', 'color': '#a32d2d',
             'desc': '准备金稀缺 → 回购/拆借利率跳升 → 资金成本传导'},
            {'key': 'leverage', 'label': '通道B · 杠杆', 'color': '#185FA5',
             'desc': '流动性收缩 → 对冲基金/做市商去杠杆 → 抛售高流动性资产'},
            {'key': 'haven', 'label': '通道C · 避险', 'color': '#0F6E56',
             'desc': '流动性事件 → 风险偏好骤降 → 涌向美元/国债'},
        ],
        'indicators': [
            {
                'tag': 'RRP', 'name': 'RRP 余额', 'freq': '日度',
                'channel': 'funding', 'primary': '缓冲垫',
                'impact': [
                    {'asset': '短债', 'dir': 'up', 'when': '耗尽', 'why': 'QT 每缩一美元直击准备金'},
                    {'asset': '银行股', 'dir': 'down', 'when': '耗尽', 'why': '准备金稀缺→融资成本↑'},
                    {'asset': '美元', 'dir': 'up', 'when': '耗尽', 'why': '流动性紧→美元稀缺'},
                    {'asset': '高 beta', 'dir': 'down', 'when': '耗尽', 'why': '去杠杆抛售'},
                ],
                'longTerm': 'RRP 归零后 QT 与 TGA 每变化一美元都直接冲击准备金 → 准备金充裕度是未来 6-12 个月融资市场的核心变量',
                'current': '仅 $' + (f'{v_rrpn:.0f}B' if v_rrpn is not None else '—') + ', 缓冲实质耗尽',
            },
            {
                'tag': 'TGA', 'name': 'TGA 财政部现金', 'freq': '日度',
                'channel': 'funding', 'primary': '抽水/注水',
                'impact': [
                    {'asset': '回购利率', 'dir': 'up', 'when': '上升', 'why': '现金回笼→银行体系流动性↓'},
                    {'asset': '短债', 'dir': 'up', 'when': '上升', 'why': '发债供给↑+流动性↓'},
                    {'asset': '风险资产', 'dir': 'down', 'when': '上升', 'why': '流动性收缩传导'},
                ],
                'longTerm': 'TGA 高企+发债高峰 = 从市场抽水; 发债淡季/支出高峰 = 回注流动性。季度末/税期是季节性收紧窗口',
                'current': '$' + (f'{v_tgan:.0f}B' if v_tgan else '—') + ' (高位)',
            },
            {
                'tag': 'SOFR', 'name': 'SOFR-IORB 利差', 'freq': '日度',
                'channel': 'funding', 'primary': '融资压力确认',
                'impact': [
                    {'asset': '美元', 'dir': 'up', 'when': '转正', 'why': '资金争夺→美元稀缺'},
                    {'asset': '股市', 'dir': 'down', 'when': '转正', 'why': '流动性事件前兆 (2019/2019式)'},
                    {'asset': '新兴市场', 'dir': 'down', 'when': '转正', 'why': '美元强+资金回流'},
                ],
                'longTerm': '持续转正 (多日>1bp) = 真实资金争夺, 历史上是流动性事件的先行确认 (2019.9 回购风暴、2020.3 流动性危机均如此)',
                'current': (bp(v_sofr_iorb*100) if v_sofr_iorb is not None else '—') + ' (负值=充裕)',
            },
            {
                'tag': 'NetLiq', 'name': '净流动性', 'freq': '周度',
                'channel': 'leverage', 'primary': '风险资产水位',
                'impact': [
                    {'asset': '股市', 'dir': 'up', 'when': '回升', 'why': '流动性宽松→风险偏好↑'},
                    {'asset': '加密', 'dir': 'up', 'when': '回升', 'why': '最敏感的高 beta 流动性资产'},
                    {'asset': '黄金', 'dir': 'up', 'when': '回升', 'why': '实际利率↓+流动性↑'},
                    {'asset': '美元', 'dir': 'down', 'when': '回升', 'why': '流动性宽松→美元走弱'},
                ],
                'longTerm': '净流动性 (WALCL−RRP−TGA) 是风险资产最重要的流动性水位计; 转正回升=顺风, 加速收缩=逆风 (2022-2023 美股下跌主因)',
                'current': '$' + (f'{v_nl/1000:.2f}T' if v_nl else '—') + (' (月' + (f'{tfm("netliq")["m"]:+.0f}B' if tfm("netliq")["m"] is not None else '') + ')' if v_nl else ''),
            },
            {
                'tag': 'Res', 'name': '银行准备金', 'freq': '周度',
                'channel': 'funding', 'primary': '充裕度底线',
                'impact': [
                    {'asset': '回购', 'dir': 'up', 'when': '低于3万亿', 'why': '充裕度下沿→利率波动↑'},
                    {'asset': '货币基金', 'dir': 'up', 'when': '低于3万亿', 'why': '收益率吸引力↑'},
                ],
                'longTerm': '准备金 <3万亿 → 进入稀缺区 (Fed 会启动 QE/放缓 QT 干预); 是 QT 终点的前瞻指标',
                'current': '$' + (f'{v_res/1000000:.2f}T' if v_res else '—'),
            },
        ],
    },
    'formula': {'totalAssets':round(v_walcl/1e6,2),'rrp':round(v_rrpn/1000,4),'tga':round(v_tgan/1000,4) if v_tgan else 0,'netLiquidity':round(v_nl/1000,2) if v_nl else 0,
        'components':[
            {'name':'美联储总资产','value':round(v_walcl/1e6,2),'unit':'T$','sign':'+','color':'#4361ee','note':'Fed H.4.1 周度 · QT中'},
            {'name':'RRP 余额','value':round(v_rrpn/1000,4),'unit':'T$','sign':'−','color':'#2a9d8f','note':'NY Fed · 已耗尽'},
            {'name':'TGA 余额','value':round(v_tgan/1000,4) if v_tgan else 0,'unit':'T$','sign':'−','color':'#e63946','note':'FRED WTREGEN / Treasury DTS · 财政侧抽水'},
        ]},
    'chartData': {'labels': _liq_labels, 'series': {
        '净流动性': [round(x/1000,2) for x in series90('netliq')] if v_nl else [],
        '准备金': _align_to_dates('resbal', _liq_labels, scale=1/1e6, digits=2),
        'TGA': [round(x/1000,2) for x in series90('tga')] if v_tgan else []}},
    'weeklyChanges': [
        {'component':'美联储总资产 (WALCL)','current':f'${comma(v_walcl/1000000,2)}T','weekChange':cell('walcl','w'),'monthChange':cell('walcl','m'),'source':'Fed H.4.1','signal':_msig(dir_of(tfm("walcl")["w"]), False)},
        {'component':'RRP 余额','current':f'${f2(v_rrpn)}B','weekChange':bp(tfm("rrp")["w"],"$B"),'monthChange':bp(tfm("rrp")["m"],"$B"),'source':'NY Fed','signal':_msig(dir_of(tfm("rrp")["w"]), False)},
        {'component':'TGA 余额','current':f'${comma(v_tgan,1)}B' if v_tgan else '—','weekChange':(f'{"-" if tfm("tga")["w"]<0 else "+"}${comma(abs(tfm("tga")["w"]),0)}B' if (v_tgan and tfm("tga")["w"] is not None) else '—'),'monthChange':(f'{"-" if tfm("tga")["m"]<0 else "+"}${comma(abs(tfm("tga")["m"]),0)}B' if (v_tgan and tfm("tga")["m"] is not None) else '—'),'source':'FRED WTREGEN / Treasury DTS','signal':_msig(dir_of(tfm("tga")["w"]) if v_tgan else None, False)},
        {'component':'银行准备金 (WRESBAL)','current':f'${comma(v_res/1000000,2)}T','weekChange':cell('resbal','w'),'monthChange':cell('resbal','m'),'source':'Fed H.4.1','signal':_msig(dir_of(tfm("resbal")["w"]), True)},
        {'component':'净流动性(计算值)','current':f'${comma(v_nl/1000,2)}T' if v_nl else '—','weekChange':(bp(tfm("netliq")["w"],"$B") if tfm("netliq")["w"] else '—'),'monthChange':(bp(tfm("netliq")["m"],"$B") if tfm("netliq")["m"] else '—'),'source':'计算','signal':_msig(dir_of(tfm("netliq")["w"]), False)},
    ],
    'lpi': _lpi_block,
    'analystView': {
        'risk-off': f'流动性真实压力确认: 净流动性月变化转负且 SOFR-IORB 已转正 ({bp(v_sofr_iorb*100)}), 价格信号先于数量信号恶化。RRP 耗尽 (${f2(v_rrpn)}B) 是结构性事件, 但 SOFR 与 SRF 的走阔才是压力确认。历史参照 2019年9月回购危机: 先 RRP 耗尽, 再 SOFR 突然飙升。盯住 SOFR-IORB 持续转正与 SRF 放量。',
        'risk-on': f'融资充裕: SOFR-IORB ({bp(v_sofr_iorb*100)}) 为负, 准备金管道通畅。RRP 耗尽 (${f2(v_rrpn)}B) 是结构性事件, 但价格信号平静。类比: 水库水位下降(结构)但下游供水未停(价格)。历史参照 2019年9月回购危机作为尾部情景。',
        'mixed': f'流动性处于"缓冲变薄"阶段: RRP 耗尽 (${f2(v_rrpn)}B) 是结构性事件, 但 SOFR-IORB ({bp(v_sofr_iorb*100)})、SRF、信用利差全部平静——数量收缩尚未传导为价格压力。类比: 水库水位下降(结构)但下游供水未停(价格)。历史参照 2019年9月回购危机: 先 RRP 耗尽, 再 SOFR 突然飙升。盯住 SOFR-IORB 转正、SRF 放量两个价格信号。',
    }[_liq_signal],
    'whatToWatch': [
        {'trigger':'SOFR-IORB <span class="watch-threshold">连续3日转正</span>','implication':'融资市场真实压力第一确认, 流动性主题升级为主线','status':f'当前 {bp(v_sofr_iorb*100)}'},
        {'trigger':'TGA 突破 <span class="watch-threshold">$9,000亿</span>','implication':'财政部持续抽水, 净流动性单周收缩数百亿','status':f'距离 {max(0,(900-v_tgan)/9):.0f}%' if v_tgan else '—'},
        {'trigger':'准备金跌破 <span class="watch-threshold">$3.0T</span>','implication':'进入"充足"下沿, 美联储或讨论放缓 QT','status':f'距离 {max(0,(v_res/1000-3000)/30):.0f}%'},
    ],
    'chartNotes': {
        'trendNote': f'RRP 半年Δ{bp(tfm("rrp")["h6"],"$B") if tfm("rrp")["h6"] is not None else "—"} · 净流动性 月Δ{bp(tfm("netliq")["m"],"$B") if tfm("netliq")["m"] is not None else "—"} / 半年Δ{bp(tfm("netliq")["h6"],"$B") if tfm("netliq")["h6"] is not None else "—"}',
    },
    # SOFR-IORB 利差历史走势 (2026-09-03 新增)
    'sofrIorbChart': _sofr_iorb_spread_chart(),
}

# 经济数据 (同比用 NSA 未季调口径, 与 BLS 官方公布一致; SA 序列仅用于环比/分位)
cpi_yoy = yoy('cpi_nsa'); core_cpi_yoy = yoy('core_cpi_nsa'); pce_yoy = yoy('pce'); core_pce_yoy = yoy('core_pce')
gdp_val = val('gdp'); gdp_yoy = yoy('gdp')
unrate = val('unrate'); payems = val('payems'); payems_mom = mom_level('payems')
retail = val('retail'); umich = val('umich')

# —— 真实同比序列 (760d 月度 / 1500d 季度窗口保证基期存在; 同比用 NSA 官方口径) ——
cpi_ys  = yoy_series('cpi_nsa', 10)
core_ys = yoy_series('core_cpi_nsa', 10)
pce_ys  = yoy_series('core_pce', 10)
gdp_ys  = yoy_series('gdp', 6)
gdpr_ys = yoy_series('gdp_real', 6)

def _delta(ys, back):
    return round(ys[-1][1] - ys[-1 - back][1], 2) if len(ys) > back else None

cpi_d1, cpi_d6   = _delta(cpi_ys, 1), _delta(cpi_ys, 6)
core_d1, core_d6 = _delta(core_ys, 1), _delta(core_ys, 6)
pce_d1, pce_d6   = _delta(pce_ys, 1), _delta(pce_ys, 6)
gdp_d1, gdp_d4   = _delta(gdp_ys, 1), _delta(gdp_ys, 4)
gdpr_yoy         = gdpr_ys[-1][1] if gdpr_ys else None

# 实际GDP 环比年化 (新闻口径): 与 FRED GDPC1 季度水平相邻两季计算 ((q_t/q_{t-1})^4 - 1)
def qoq_annualized_series(arr):
    out = []
    for i in range(1, len(arr)):
        p, c = arr[i-1][1], arr[i][1]
        if p:
            out.append((arr[i][0], ((c / p) ** 4 - 1) * 100))
    return out
gdp_qoq_ys  = qoq_annualized_series(s('gdp_real'))
gdp_qoq     = gdp_qoq_ys[-1][1] if gdp_qoq_ys else None
gdp_qoq_d1  = _delta(gdp_qoq_ys, 1) if len(gdp_qoq_ys) > 1 else None
gdp_qoq_d2  = _delta(gdp_qoq_ys, 2) if len(gdp_qoq_ys) > 2 else None
_gdp_date   = s('gdp_real')[-1][0] if s('gdp_real') else None
_gdp_vintage = qlabel(_gdp_date) if _gdp_date else '—'

# 月度序列的诚实四尺度: d/w 不适用, m=Δ1个月, h6=Δ6个月
def monthly_tf(key, nd=2, mode='diff'):
    arr = s(key)
    def dlt(b):
        if len(arr) <= b: return None
        if mode == 'pct':
            prev = arr[-1 - b][1]
            return round((arr[-1][1] / prev - 1) * 100, nd) if prev else None
        return round(arr[-1][1] - arr[-1 - b][1], nd)
    return {'d': None, 'w': None, 'm': dlt(1), 'h6': dlt(6)}
def monthly_tf_str(key, nd=1, mode='diff', unit='pt'):
    t = monthly_tf(key, nd, mode)
    fmt = (lambda v: ret(v)) if mode == 'pct' else (lambda v: pctpt(v) if unit == 'pt' else (f'{v:+,.0f}{unit}' if v is not None else '—'))
    return {'d': '—', 'w': '—', 'm': fmt(t['m']), 'h6': fmt(t['h6'])}

nfp_diffs    = diff_series('payems', 6)                 # 非农月增 (K, 真实)
nfp_h6       = round(sum(v for _, v in nfp_diffs), 0) if nfp_diffs else None
nfp_avg6     = round(nfp_h6 / len(nfp_diffs), 0) if nfp_diffs else None
unrate_map   = dict(s('unrate'))
unrate_tf    = monthly_tf('unrate', 1)
umich_tf     = monthly_tf('umich', 1)
retail_mom   = mom_pct_series('retail', 2)
pce_real_mom = mom_pct_series('pce_real', 2)
dur_mom      = mom_pct_series('durables', 2)
claims_w     = tfm('claims')['d']                       # 周度初请: 1点=1周
_claims_4wk  = sum(v for _, v in s('claims')[-4:]) / 4 if len(s('claims')) >= 4 else None

def align_yoy(ref, other):
    m = dict(other)
    return [m.get(d) for d, _ in ref]

def comp_row(key, name, note):
    ys = yoy_series(key, 2)
    if not ys: return None
    cur = ys[-1][1]; prev = ys[-2][1] if len(ys) > 1 else None
    d1 = round(cur - prev, 2) if prev is not None else None
    trend = 'up' if (d1 is not None and d1 > 0.05) else ('down' if (d1 is not None and d1 < -0.05) else 'flat')
    # 水平等级: 颜色按同比绝对水平(直观反映通胀压力), 趋势独立用箭头+文字
    if cur >= 4:    level = 'high'    # >4% 高通胀
    elif cur >= 2:  level = 'mid'     # 2-4% 中度
    elif cur > 0:   level = 'low'     # 0-2% 低位
    else:           level = 'flat'    # 负值/通缩
    return {'component': name, 'yoy': f'{cur:+.1f}%', 'contribution': pctpt(d1), 'trend': trend, 'level': level, 'note': note}
infl_rows = [r for r in [
    comp_row('cpi_energy', '能源', 'WTI 传导主渠道, 弹性最大'),
    comp_row('cpi_food', '食品', '家庭通胀感知核心'),
    comp_row('cpi_core_goods', '核心商品', '商品通缩/再通胀风向标'),
    comp_row('cpi_shelter', '住房 Shelter', '权重最大, 滞后指标'),
    comp_row('cpi_core_svcs', '核心服务(除能源)', '工资驱动, 最后一英里战场'),
] if r]

def trend_of(v):
    return 'up' if (v is not None and v > 0) else 'down'

# 用真实事件数据覆盖 DATA['fed'] 中的硬编码占位 (FOMC 官方日程 + 真实官员讲话)
# build_fomc_timeline / build_speeches 见文件顶部, 数据来自 events.json (build_data.py 实时抓取)
DATA['fed']['fomcTimeline'] = build_fomc_timeline()
DATA['fed']['speeches'] = build_speeches()

# 利率路径"下次会议"动态化 (取自 FOMC 官方日程的未来首场, 排除杰克逊霍尔)
_next_fomc = next((it['date'].split('~')[0] for it in build_fomc_timeline()
                   if it['type'] in ('decision', 'meeting') and it['status'] in ('即将召开', '待定', '进行中')), None)
if _next_fomc:
    DATA['fed']['hawkishDovish']['ratePath']['nextMeeting'] = _next_fomc

# 超级核心通胀(PCE服务除住房) 序列与最新同比, 供经济板块指标使用
_sc_all = supercore_pce_yoy()
_sc_ys = _sc_all[-24:]
_sc_yoy = _sc_all[-1][1] if _sc_all else None
_sc_d1 = (_sc_all[-1][1] - _sc_all[-2][1]) if len(_sc_all) >= 2 else None

# 分析师视角填充: 通胀数值取真实同比序列 (原先把 "核心PCE 3.3% / 超级核心 3.8%" 写死在叙事里, 会随数据漂移)
_cp_yoy_txt = f'{core_pce_yoy:.1f}%' if core_pce_yoy is not None else '—'
_sc_yoy_txt = f'{_sc_yoy:.1f}%' if _sc_yoy is not None else '—'
DATA['fed']['analystView'] = {
    'risk-on': f'市场定价宽松路径: 短端曲线隐含未来12个月约 {_fed_cuts} 次降息 (2Y {f2(_y2_f)}% vs 政策利率 {f2(_ff)}%)。政策传导链: 降息预期 → 短端下行 → 实际利率回落 → 权益估值扩张 + 长久期债券资本利得。但 {_fomc_md if _fomc_md else "下次会议"} 是重新定价窗口——若联储鹰派表态(尤其对油价)或核心通胀环比二次抬头, 宽松定价将被压缩; RRP 耗尽 (${f2(v_rrp2)}B) 意味着 QT 后续直击准备金, 是流动性端结构性约束。',
    'risk-off': f'市场定价收紧路径: 短端曲线隐含约 {_fed_hikes} 次加息 (2Y {f2(_y2_f)}% > 政策利率 {f2(_ff)}%)。政策传导链: 加息预期 → 短端上行 → 贴现率抬升 → 权益估值压缩 (对高久期成长/未盈利资产最重) + 信用利差走阔风险。{_fomc_md if _fomc_md else "下次会议"} 是关键窗口; 若核心 PCE {_cp_yoy_txt} 的粘性促使联储上调点阵图, 收紧预期强化。RRP 耗尽后 QT 直击准备金, 流动性约束叠加政策收紧 = 最不利组合。',
    'mixed': f'美联储处于政策拉锯: 短端曲线未形成单边定价 ({_fed_cuts} 次降息 / {_fed_hikes} 次加息)。政策传导链看两点: ① 核心 PCE {_cp_yoy_txt} + 超级核心 {_sc_yoy_txt} 的通胀粘性决定"更高更久"基线; ② {_fomc_md if _fomc_md else "下次会议"} 对油价的定性决定边际方向。资产配置含义: 政策不明朗期, 权益与长债的久期风险同向, 降低组合 beta + 维持现金/短债缓冲是合理选择; 一旦路径明朗, 再沿方向加仓。RRP 耗尽 (${f2(v_rrp2)}B) 是结构性转折, 后续 QT 每缩一美元直击准备金。',
}[_fed_signal]

# 经济 regime: 由 劳动力/通胀/增长 三块评分 + 市场预期差 动态判定
# (2026-08-12 优化: 见 _build_econ_regime 函数, 在 economic_releases 载入后计算)
# 占位默认值: DATA['economy'] dict 定义时引用, 后续被 _build_econ_regime() 覆盖
_e_signal = 'mixed'
_e_label = '数据计算中'

def _build_labor_panel():
    """劳动力市场'需求-供给-价格'三角框架面板 (卡片数据)。
    时薪同比从 CES0500000003(水平$/hr) 序列换算, 避免把 37.6$/hr 误当 37.6%。"""
    _wage_ys = yoy_series('wage_yoy', 14)
    _wage_cur = _wage_ys[-1][1] if _wage_ys else None
    _wage_d = (_wage_cur - _wage_ys[-2][1]) if len(_wage_ys) >= 2 and _wage_cur is not None and _wage_ys[-2][1] is not None else None
    _gap = wage_inflation_gap()
    return {
        'demand': [
            {'indicator':'JOLTS职位空缺', 'value':(f'{val("jolts")/1000:.1f}M' if val('jolts') else '—'), 'prev':(f'{raw_calc_diff("jolts",1)/1000:+.1f}M 月变' if val('jolts') and raw_calc_diff('jolts',1) else '—'), 'trend':('up' if raw_calc_diff('jolts',1) and raw_calc_diff('jolts',1) > 0 else 'down'), 'note':'企业招聘需求, 美联储最关注的劳动力需求指标'},
            {'indicator':'非农就业(月增)', 'value':(f'{payems_mom:+.0f}K' if payems_mom is not None else '—'), 'prev':(f'6月均 {nfp_avg6:+.0f}K' if nfp_avg6 is not None else '—'), 'trend':('up' if payems_mom and payems_mom > 180 else 'down'), 'note':f'6个月累计 {nfp_h6:+.0f}K' if nfp_h6 else '月度变化'},
            {'indicator':'初请失业金(周)', 'value':(f'{val("claims")/1000:.0f}K' if val('claims') else '—'), 'trend':('down' if claims_w and claims_w < 0 else 'up'), 'prev':(f'{claims_w/1000:+.0f}K 周变' if claims_w else '—'), 'note':'最敏感就业指标, 4周均' + (f'{_claims_4wk/1000:.0f}K' if _claims_4wk else '')},
        ],
        'supply': [
            {'indicator':'劳动参与率', 'value':(f'{val("participation"):.1f}%' if val('participation') else '—'), 'trend':('up' if raw_calc_diff('participation',1) and raw_calc_diff('participation',1) > 0 else 'down'), 'prev':(f'{raw_calc_diff("participation",1):+.1f}pt 月变' if raw_calc_diff('participation',1) else '—'), 'note':'劳动力供给池大小, 区分失业率下降的质量'},
            {'indicator':'失业率', 'value':f'{unrate:.1f}%' if unrate else '—', 'trend':('down' if unrate_tf['m'] and unrate_tf['m'] < 0 else 'up'), 'prev':(f'{unrate_tf["m"]:+.1f}pt 月变' if unrate_tf['m'] else '—'), 'note':f'Sahm Rule: {_sahm["value"]}' if _sahm['value'] else '劳动力供给收缩或需求走弱'},
            {'indicator':'续请失业金', 'value':(f'{val("cont_claims")/1000:.0f}K' if val('cont_claims') else '—'), 'trend':('up' if raw_calc_diff('cont_claims',1) and raw_calc_diff('cont_claims',1) > 0 else 'down'), 'prev':(f'{raw_calc_diff("cont_claims",1)/1000:+.0f}K 月变' if raw_calc_diff('cont_claims',1) else '—'), 'note':'比初请更滞后的确认信号'},
        ],
        'price': [
            {'indicator':'时薪同比', 'value':(f'{_wage_cur:.1f}%' if _wage_cur is not None else '—'), 'trend':('up' if _wage_d is not None and _wage_d > 0 else 'down'), 'prev':(f'{_wage_d:+.1f}pt 月变' if _wage_d is not None else '—'), 'note':'工资-通胀螺旋的核心验证 (CES0500000003 水平序列换算同比)'},
            {'indicator':'辞职率(Quits)', 'value':(f'{val("quits_rate"):.1f}%' if val('quits_rate') else '—'), 'trend':('up' if raw_calc_diff('quits_rate',1) and raw_calc_diff('quits_rate',1) > 0 else 'down'), 'prev':(f'{raw_calc_diff("quits_rate",1):+.1f}pt 月变' if raw_calc_diff('quits_rate',1) else '—'), 'note':'自愿离职=对劳动力市场有信心, 议价能力'},
            {'indicator':'工资-通胀差', 'value':(f'{_gap:+.1f}pt' if _gap is not None else '—'), 'trend':('up' if _gap is not None and _gap > 0 else 'down'), 'note':'时薪同比-核心服务CPI同比 · 正=实际工资增长'},
        ],
        'analystNote': f'劳动力市场"需求-供给-价格"三角框架。Sahm Rule 当前 {_sahm["value"]} ({ "触发" if _sahm["triggered"] else "未触发"})。失业率 {unrate:.1f}%' + ('从低点回升' if (unrate_tf.get('m') or 0) > 0 else ('回落' if (unrate_tf.get('m') or 0) < 0 else '走平')) + ', 美联储关注劳动参与率与JOLTS的交叉信号。'
    }

# 通胀深化(通胀温度计)的前置量。
# ⚠️ 同比一律用 yoy()(按日期就近匹配): CPI 系列缺 2025-10(BLS 政府停摆未发布),
#    raw_calc_pct(k,12) 按索引回退 12 期会落到 2025-08, 把核心CPI 同比 2.56% 抬成 2.82%、
#    核心服务 3.16% 抬成 3.40%(超级核心同源)。
_idp_3m   = infl_annualized('core_cpi', 3)
_idp_6m   = infl_annualized('core_cpi', 6)
_idp_yoy  = yoy('core_cpi_nsa')
_idp_svcs = yoy('cpi_core_svcs')

DATA['economy'] = {
    'regime': {'label':_e_label,'signal':_e_signal,'confidence':_confidence(_e_signal, gdp_qoq is not None, unrate_tf.get('m') is not None, cpi_yoy is not None),
        'description':f'就业消费 (非农月增 {(f"{payems_mom:+.0f}K" if payems_mom is not None else "—")}, 失业率 {f2(unrate)}%) 与通胀 (CPI 同比 {f1(cpi_yoy)}%) 组合决定经济所处阶段。'},
    'keySignals': [
        {'title':f'CPI 同比 {f1(cpi_yoy)}% ({("回升" if (cpi_d1 or 0)>0 else ("回落" if (cpi_d1 or 0)<0 else "持平"))})',
         'meaning':(
             '能源推升整体通胀, 方向与美联储目标背离。'
             if (cpi_d1 or 0) > 0
             else ('通胀回落, 向美联储目标靠近。'
                   if (cpi_d1 or 0) < 0
                   else '通胀横盘。')),
         'direction':_msig(dir_of(cpi_d1), False)},
        {'title':f'核心 PCE 同比 {f2(core_pce_yoy)}% ({("回升" if (pce_d1 or 0)>0 else ("回落" if (pce_d1 or 0)<0 else "持平"))})',
         'meaning':(
             '美联储首选指标上行, 通胀最后一英里停滞。'
             if (pce_d1 or 0) > 0
             else ('美联储首选指标回落, 通胀向目标收敛。'
                   if (pce_d1 or 0) < 0
                   else '美联储首选指标横盘。')),
         'direction':_msig(dir_of(pce_d1), False)},
        {'title':f'失业率 {f2(unrate)}% ({("回升" if (unrate_tf.get("m") or 0)>0 else ("回落" if (unrate_tf.get("m") or 0)<0 else "持平"))})',
         'meaning':(
             '失业率走高, 劳动力市场走弱, 鸽派论据累积。'
             if (unrate_tf.get('m') or 0) > 0
             else ('失业率走低, 劳动力市场走强。'
                   if (unrate_tf.get('m') or 0) < 0
                   else '失业率持平。')),
         'direction':_msig(dir_of(unrate_tf.get('m')), False)},
    ],
    'metrics': [
        {'label':'GDP 环比年化 (实际)','value':(f2(gdp_qoq)+'%' if gdp_qoq is not None else '—'),'change':pctpt(gdp_qoq_d1),'dir':dir_of(gdp_qoq_d1),'tag':'GDP','percentile':pct('gdp_real'),'signal':('bullish' if (gdp_qoq or 0) >= 2 else ('mixed' if (gdp_qoq or 0) > 0 else 'bearish')),'meaning':f'季度环比年化, 新闻口径; 数据截至 {_gdp_vintage}' + (f' · 实时动能 WEI {f2(val("wei"))}%' if val('wei') is not None else '') + (f' · GDPNow本季预估 {f2(val("gdpnow"))}%' if val('gdpnow') is not None else ''),'changes':{'d':'—','w':'—','m':'—','h6':pctpt(gdp_qoq_d2)},'sparkline':[v for _, v in gdp_qoq_ys]},
        {'label':'CPI 同比','value':(f1(cpi_yoy)+'%' if cpi_yoy else '—'),'change':pctpt(cpi_d1),'dir':dir_of(cpi_d1),'tag':'CPI','percentile':pct('cpi'),'signal':_msig(dir_of(cpi_d1), False),'meaning':'月度频率: 月格=上月Δ, 半年格=6月Δ','changes':{'d':'—','w':'—','m':pctpt(cpi_d1),'h6':pctpt(cpi_d6)},'sparkline':[v for _, v in cpi_ys]},
        {'label':'核心 CPI 同比','value':(f1(core_cpi_yoy)+'%' if core_cpi_yoy else '—'),'change':pctpt(core_d1),'dir':dir_of(core_d1),'tag':'Core','percentile':pct('core_cpi'),'signal':_msig(dir_of(core_d1), False),'meaning':'服务粘性对冲商品通缩','changes':{'d':'—','w':'—','m':pctpt(core_d1),'h6':pctpt(core_d6)},'sparkline':[v for _, v in core_ys]},
        {'label':'核心 PCE 同比','value':(f2(core_pce_yoy)+'%' if core_pce_yoy else '—'),'change':pctpt(pce_d1),'dir':dir_of(pce_d1),'tag':'PCE','percentile':pct('core_pce'),'signal':_msig(dir_of(pce_d1), False),'meaning':'美联储首选, 距目标仍有路程 (滞后1月)','changes':{'d':'—','w':'—','m':pctpt(pce_d1),'h6':pctpt(pce_d6)},'sparkline':[v for _, v in pce_ys]},
        {'label':'失业率','value':f2(unrate)+'%','change':pctpt(unrate_tf['m']),'dir':dir_of(unrate_tf['m']),'tag':'UNRATE','percentile':pct('unrate'),'signal':_msig(dir_of(unrate_tf['m']), False),'meaning':'从低点爬升, Sahm规则未触发','changes':{'d':'—','w':'—','m':pctpt(unrate_tf['m']),'h6':pctpt(unrate_tf['h6'])},'sparkline':series30('unrate')},
        {'label':'劳动参与率','value':(f'{val("participation"):.1f}%' if val('participation') is not None else '—'),'change':pctpt(raw_calc_diff('participation',1)),'dir':dir_of(raw_calc_diff('participation',1)),'tag':'LPR','percentile':pct('participation'),'signal':_msig(dir_of(raw_calc_diff('participation',1)), True),'meaning':'劳动力供给池; 持续下滑(五年低位)使失业率读数失真, 参与率降→失业率降≠就业改善','changes':{'d':'—','w':'—','m':pctpt(raw_calc_diff('participation',1)),'h6':pctpt(raw_calc_diff('participation',6))},'sparkline':series30('participation')},
        {'label':'非农就业 (月增)','value':(f'{payems_mom:+.0f}K' if payems_mom is not None else '—'),'change':(f'6月均 {nfp_avg6:+.0f}K' if nfp_avg6 is not None else '—'),'dir':dir_of(payems_mom),'tag':'NFP','percentile':pct('payems'),'signal':_msig(dir_of(payems_mom), True),'meaning':'200K以下为降温区','changes':{'d':'—','w':'—','m':(f'{payems_mom:+.0f}K' if payems_mom is not None else '—'),'h6':(f'{nfp_h6:+.0f}K/6月' if nfp_h6 is not None else '—')},'sparkline':[v for _, v in nfp_diffs]},
        {'label':'零售销售 (环比)','value':(ret(retail_mom[-1][1]) if retail_mom else '—'),'change':(pctpt(round(retail_mom[-1][1]-retail_mom[-2][1],2))+' vs上月' if len(retail_mom)>1 else '—'),'dir':dir_of(retail_mom[-1][1] if retail_mom else None),'tag':'Retail','percentile':pct('retail'),'signal':_msig(dir_of(retail_mom[-1][1] if retail_mom else None), True),'meaning':'名义零售月环比','changes':monthly_tf_str('retail',2,'pct','%'),'sparkline':[v for _, v in mom_pct_series('retail', 10)]},
        {'label':'消费者信心','value':f2(umich),'change':pctpt(umich_tf['m']),'dir':dir_of(umich_tf['m']),'tag':'Conf','percentile':pct('umich'),'signal':_msig(dir_of(umich_tf['m']), True),'meaning':'通胀预期压制信心','changes':{'d':'—','w':'—','m':pctpt(umich_tf['m']),'h6':pctpt(umich_tf['h6'])},'sparkline':series30('umich')},
        {'label':'制造业 PMI','value':(f2(val('mfg_pmi')) if val('mfg_pmi') is not None else '—'),'change':pctpt(tfm('mfg_pmi')['m']),'dir':dir_of(tfm('mfg_pmi')['m']),'tag':'MfgPMI','percentile':pct('mfg_pmi'),'signal':('bullish' if (val('mfg_pmi') or 0) >= 50 else 'bearish'),'meaning':'S&P Global制造业景气: >50扩张 / <50收缩, 荣枯线50','changes':{'d':'—','w':pctpt(tfm('mfg_pmi')['w']),'m':pctpt(tfm('mfg_pmi')['m']),'h6':pctpt(tfm('mfg_pmi')['h6'])},'sparkline':series30('mfg_pmi')},
        {'label':'服务业 PMI','value':(f2(val('svc_pmi')) if val('svc_pmi') is not None else '—'),'change':pctpt(tfm('svc_pmi')['m']),'dir':dir_of(tfm('svc_pmi')['m']),'tag':'SvcPMI','percentile':pct('svc_pmi'),'signal':('bullish' if (val('svc_pmi') or 0) >= 50 else 'bearish'),'meaning':'S&P Global服务业景气(占经济~80%): >50扩张 / <50收缩, 荣枯线50','changes':{'d':'—','w':pctpt(tfm('svc_pmi')['w']),'m':pctpt(tfm('svc_pmi')['m']),'h6':pctpt(tfm('svc_pmi')['h6'])},'sparkline':series30('svc_pmi')},
        {'label':'超级核心通胀 (PCE服务除住房)','value':(f2(_sc_yoy)+'%' if _sc_yoy is not None else '—'),'change':pctpt(_sc_d1),'dir':dir_of(_sc_d1),'tag':'SuperCore','percentile':None,'signal':('bearish' if (_sc_yoy or 0) > 3.5 else 'mixed'),'meaning':'美联储最看重的通胀口径(服务除住房), >3.5%为压力区','changes':{'d':'—','w':'—','m':pctpt(_sc_d1),'h6':'—'},'sparkline':[v for _, v in _sc_ys]},
        {'label':'纽约联储制造业指数','value':(f2(val('empire')) if val('empire') is not None else '—'),'change':pctpt(tfm('empire')['m']),'dir':dir_of(tfm('empire')['m']),'tag':'Empire','percentile':pct('empire'),'signal':('bullish' if (val('empire') or 0) >= 0 else 'bearish'),'meaning':'扩散指数 >0扩张; 最高频增长先行指标(每月中旬)','changes':{'d':'—','w':pctpt(tfm('empire')['w']),'m':pctpt(tfm('empire')['m']),'h6':pctpt(tfm('empire')['h6'])},'sparkline':series30('empire')},
        {'label':'费城联储制造业指数','value':(f2(val('philly')) if val('philly') is not None else '—'),'change':pctpt(tfm('philly')['m']),'dir':dir_of(tfm('philly')['m']),'tag':'Philly','percentile':pct('philly'),'signal':('bullish' if (val('philly') or 0) >= 0 else 'bearish'),'meaning':'扩散指数 >0扩张; 与 Empire 互补的软数据','changes':{'d':'—','w':pctpt(tfm('philly')['w']),'m':pctpt(tfm('philly')['m']),'h6':pctpt(tfm('philly')['h6'])},'sparkline':series30('philly')},
    ],
    'trendData': [
        {'name':'CPI 同比','tag':'CPI','unit':'pt','current':(f1(cpi_yoy)+'%' if cpi_yoy else '—'),'changes':{'d':None,'w':None,'m':cpi_d1,'h6':cpi_d6},'meaning':'月格=同比的上月Δ, 半年格=6个月Δ'},
        {'name':'核心 PCE 同比','tag':'PCE','unit':'pt','current':(f2(core_pce_yoy)+'%' if core_pce_yoy else '—'),'changes':{'d':None,'w':None,'m':pce_d1,'h6':pce_d6},'meaning':'美联储首选指标的方向'},
        {'name':'失业率','tag':'UNRATE','unit':'pt','current':f2(unrate)+'%','changes':{'d':None,'w':None,'m':unrate_tf['m'],'h6':unrate_tf['h6']},'meaning':'月格=上月Δ, 半年格=6月Δ'},
        {'name':'非农就业(月增)','tag':'NFP','unit':'K','current':(f'{payems_mom:+.0f}K' if payems_mom is not None else '—'),'changes':{'d':None,'w':None,'m':(round(payems_mom,0) if payems_mom is not None else None),'h6':(round(nfp_h6,0) if nfp_h6 is not None else None)},'meaning':'半年格=6个月累计新增'},
        {'name':'消费者信心','tag':'Conf','unit':'pt','current':f2(umich),'changes':{'d':None,'w':None,'m':umich_tf['m'],'h6':umich_tf['h6']},'meaning':'消费前瞻指标'},
        {'name':'制造业 PMI','tag':'MfgPMI','unit':'pt','current':(f2(val('mfg_pmi')) if val('mfg_pmi') is not None else '—'),'changes':{'d':None,'w':tfm('mfg_pmi')['w'],'m':tfm('mfg_pmi')['m'],'h6':tfm('mfg_pmi')['h6']},'meaning':'>50扩张/<50收缩, 荣枯线50'},
        {'name':'服务业 PMI','tag':'SvcPMI','unit':'pt','current':(f2(val('svc_pmi')) if val('svc_pmi') is not None else '—'),'changes':{'d':None,'w':tfm('svc_pmi')['w'],'m':tfm('svc_pmi')['m'],'h6':tfm('svc_pmi')['h6']},'meaning':'占经济~80%, >50扩张/<50收缩'},
        {'name':'超级核心通胀','tag':'SuperCore','unit':'pt','current':(f2(_sc_yoy)+'%' if _sc_yoy is not None else '—'),'changes':{'d':None,'w':None,'m':_sc_d1,'h6':None},'meaning':'PCE服务除住房同比, 美联储首选通胀口径'},
        {'name':'纽约联储制造业','tag':'Empire','unit':'pt','current':(f2(val('empire')) if val('empire') is not None else '—'),'changes':{'d':None,'w':tfm('empire')['w'],'m':tfm('empire')['m'],'h6':tfm('empire')['h6']},'meaning':'扩散指数 >0扩张, 最高频增长先行指标'},
        {'name':'费城联储制造业','tag':'Philly','unit':'pt','current':(f2(val('philly')) if val('philly') is not None else '—'),'changes':{'d':None,'w':tfm('philly')['w'],'m':tfm('philly')['m'],'h6':tfm('philly')['h6']},'meaning':'扩散指数 >0扩张, 与 Empire 互补的软数据'},
    ],
    'inflationChart': {'labels':[mlabel(d) for d, _ in cpi_ys],
        'series':{'CPI同比':[v for _, v in cpi_ys],'核心CPI同比':align_yoy(cpi_ys, core_ys),'核心PCE同比':align_yoy(cpi_ys, pce_ys)}},
    'gdpChart': {'labels':[qlabel(d) for d, _ in gdp_ys],
        'series':{'名义GDP同比':[v for _, v in gdp_ys],'实际GDP同比':align_yoy(gdp_ys, gdpr_ys)}},
    'employmentChart': {'labels':[mlabel(d) for d, _ in s('unrate')[-6:]],
        'series':{'失业率(%)':[v for _, v in s('unrate')[-6:]],'劳动参与率(%)':[dict(s('participation')).get(d) for d, _ in s('unrate')[-6:]]}},
    'pmiChart': {'labels':[mlabel(d) for d, _ in s('mfg_pmi')[-24:]],
        'series':{'制造业PMI':[v for _, v in s('mfg_pmi')[-24:]],
                  '服务业PMI':[dict(s('svc_pmi')[-24:]).get(d) for d, _ in s('mfg_pmi')[-24:]],
                  '荣枯线(50)':[50]*len(s('mfg_pmi')[-24:])}} if s('mfg_pmi') else {'labels':[],'series':{}},
    'inflationBreakdown': infl_rows,
    # 平均时薪同比 (从 CES0500000003 水平序列换算): 最新值 + 月差
    'laborPanel': _build_labor_panel(),
    # Phase2: 通胀深化 (3M/6M年化)
    'inflationDeepening': {
        'annualized3m': _idp_3m,
        'annualized6m': _idp_6m,
        'supercore': (round(_idp_svcs, 2) if _idp_svcs is not None else None),  # 超级核心(核心服务除住房)
        'wage_inflation_gap': wage_inflation_gap(),
        'analystNote': (
            f'核心CPI 3月年化 {_idp_3m:.1f}% ({"高于" if _idp_3m > _idp_yoy else "收敛于"}同比的 {_idp_yoy:.1f}%) '
            f'— 3月年化是美联储内部最看重的口径。'
            if (_idp_3m is not None and _idp_yoy is not None) else '数据暂缺'),
    },
    'consumptionTable': [
        {'indicator':'零售销售 (名义)','value':(f'${comma(retail/1000,1)}B' if retail else '—'),'prev':(ret(retail_mom[-1][1])+' 环比' if retail_mom else '—'),'trend':trend_of(retail_mom[-1][1] if retail_mom else None),'note':'消费第一高频指标'},
        {'indicator':'实际PCE','value':(f'${comma(val("pce_real")/1000,2)}T' if val('pce_real') else '—'),'prev':(ret(pce_real_mom[-1][1])+' 环比' if pce_real_mom else '—'),'trend':trend_of(pce_real_mom[-1][1] if pce_real_mom else None),'note':'剔除通胀的真实消费'},
        {'indicator':'耐用品订单','value':(f'${comma(val("durables")/1000,1)}B' if val('durables') else '—'),'prev':(ret(dur_mom[-1][1])+' 环比' if dur_mom else '—'),'trend':trend_of(dur_mom[-1][1] if dur_mom else None),'note':'大件消费+企业开支前瞻'},
        {'indicator':'消费者信心 (UMich)','value':f2(umich),'prev':pctpt(umich_tf['m'])+' 月Δ','trend':trend_of(umich_tf['m']),'note':'通胀预期压制'},
        {'indicator':'初请失业金 (周)','value':(comma(val('claims')/1000,0)+'K' if val('claims') else '—'),'prev':(f'{claims_w/1000:+.0f}K 周Δ' if claims_w is not None else '—'),'trend':trend_of(-(claims_w or 0)),'note':'升=就业走弱 (收入-消费链领先)'},
    ],
    'chartNotes': {
        'inflNote': f'CPI {f1(cpi_yoy)}% (月Δ{pctpt(cpi_d1)}) / 核心CPI {f1(core_cpi_yoy)}% / 核心PCE {f2(core_pce_yoy)}% (滞后1月) · 真实同比序列',
        'gdpNote': f'实际环比年化 {f2(gdp_qoq)}% ({_gdp_vintage}, BEA最新) · 名义同比 {f2(gdp_yoy)}% · 实际同比 {f2(gdpr_yoy)}%' + (f' · 实时动能 WEI {f2(val("wei"))}%' if val('wei') is not None else '') + (f' · GDPNow本季预估 {f2(val("gdpnow"))}%' if val('gdpnow') is not None else ''),
        'empNote': f'失业率 {f2(unrate)}% · 劳动参与率 {f2(val("participation"))}% (非农变化见上方指标卡/对比面板)',
        'pmiNote': f'S&P Global终值 · 制造业PMI {f2(val("mfg_pmi"))} / 服务业PMI {f2(val("svc_pmi"))} · 截至 {(s("mfg_pmi")[-1][0][:7] if s("mfg_pmi") else "—")} · 荣枯线50: 上=扩张 下=收缩',
        'trendNote': f'CPI同比半年Δ{pctpt(cpi_d6)} · 非农6个月累计{(f"{nfp_h6:+.0f}K" if nfp_h6 is not None else "—")} · 失业率半年Δ{pctpt(unrate_tf["h6"])}',
        'breakdownSub': '分项真实同比 · 颜色=通胀水平(红>4% 橙2-4% 绿<2%) · 箭头=边际方向(↑加速/↓回落) · 最右列为上月Δ',
    },

    # ===== 经济数据 → 资产传导机制 (2026-08-17) =====
    # 每类数据: 公布的偏离方向 → 三条传导通道 → 各类资产长/短期影响
    # 前端渲染为"数据卡"列表, 便于数据发布后快速查对市场影响
    'transmissionMap': {
        'hub': '市场对美联储利率路径的预期 (降息/维持/加息定价)',
        'channels': [
            {'key': 'discount', 'label': '通道A · 折现率', 'color': '#a32d2d',
             'desc': '利率预期 → 贴现率 → 估值分母 (影响所有资产, 尤重长久期/成长)'},
            {'key': 'earnings', 'label': '通道B · 盈利', 'color': '#185FA5',
             'desc': '增长预期 → EPS → 顺周期资产 (股市/商品/高收益债)'},
            {'key': 'haven', 'label': '通道C · 避险', 'color': '#0F6E56',
             'desc': '数据意外 → 风险偏好 → 风险/避险资产切换'},
        ],
        'indicators': [
            {
                'tag': 'CPI', 'name': 'CPI / 核心 CPI', 'freq': '月度',
                'channel': 'discount', 'primary': '通胀路径',
                'impact': [
                    {'asset': '股市', 'dir': 'down', 'when': '高于预期', 'why': '加息定价→折现率↑'},
                    {'asset': '长债', 'dir': 'down', 'when': '高于预期', 'why': '利率预期↑→收益率↑'},
                    {'asset': '美元', 'dir': 'up', 'when': '高于预期', 'why': '利差走阔→美元强'},
                    {'asset': '黄金', 'dir': 'up', 'when': '低于预期', 'why': '实际利率↓→无息资产受益'},
                    {'asset': '加密', 'dir': 'up', 'when': '低于预期', 'why': '折现率↓+流动性预期↑'},
                ],
                'longTerm': '连续高于预期 → 加息周期延长/重启, 成长股估值系统性压缩, 黄金实际利率锚失效风险; 连续低于预期 → 降息周期打开, 利长久期债与高估值成长',
                'current': None,  # 由 economic_releases + 本地现算序列回填, 禁止硬编码期次
            },
            {
                'tag': 'NFP', 'name': '非农就业', 'freq': '月度',
                'channel': 'earnings', 'primary': '就业拐点',
                'impact': [
                    {'asset': '长债', 'dir': 'up', 'when': '低于预期', 'why': '衰退担忧→降息定价'},
                    {'asset': '短债', 'dir': 'up', 'when': '低于预期', 'why': '政策宽松预期↑'},
                    {'asset': '美元', 'dir': 'down', 'when': '低于预期', 'why': '降息预期→利差收窄'},
                    {'asset': '黄金', 'dir': 'up', 'when': '低于预期', 'why': '避险+实际利率↓'},
                    {'asset': '股市', 'dir': 'down', 'when': '大幅低于预期', 'why': '盈利下修主导(超衰退阈值时)'},
                ],
                'longTerm': '连续 miss → 衰退交易主导 (股债双杀→避险独强); 连续 beat → 软着陆定价 (股涨债跌, 美元强)',
                'current': None,  # 动态回填
            },
            {
                'tag': 'GDP', 'name': 'GDP / 增长类', 'freq': '季度',
                'channel': 'earnings', 'primary': '盈利周期',
                'impact': [
                    {'asset': '股市', 'dir': 'down', 'when': '低于预期', 'why': 'EPS 下修'},
                    {'asset': '长债', 'dir': 'up', 'when': '低于预期', 'why': '增长弱→利率预期↓'},
                    {'asset': '商品', 'dir': 'down', 'when': '低于预期', 'why': '需求预期↓'},
                    {'asset': '黄金', 'dir': 'up', 'when': '低于预期', 'why': '避险+宽松预期'},
                    {'asset': '美元', 'dir': 'down', 'when': '低于预期', 'why': '增长差→货币弱'},
                ],
                'longTerm': '连续 miss → 衰退确认 (利好债/黄金, 利空股/商品); 连续 beat → 金发姑娘 (股债双牛)',
                'current': None,  # 动态回填
            },
            {
                'tag': 'PCE', 'name': '核心 PCE / 超级核心', 'freq': '月度',
                'channel': 'discount', 'primary': 'Fed 最关注通胀',
                'impact': [
                    {'asset': '股市', 'dir': 'down', 'when': '高于预期', 'why': '加息尾部风险'},
                    {'asset': '长债', 'dir': 'down', 'when': '高于预期', 'why': '利率路径上修'},
                    {'asset': '黄金', 'dir': 'up', 'when': '低于预期', 'why': '实际利率↓'},
                    {'asset': '加密', 'dir': 'up', 'when': '低于预期', 'why': '风险偏好修复'},
                ],
                'longTerm': '超级核心(除住房服务)是 Fed 内部最关注口径, 其粘性决定"higher for longer"时长',
                'current': None,  # 动态回填
            },
            {
                'tag': 'UNRATE', 'name': '失业率 / 初请', 'freq': '月度/周度',
                'channel': 'haven', 'primary': '衰退触发器',
                'impact': [
                    {'asset': '长债', 'dir': 'up', 'when': '高于预期', 'why': '衰退→久期受益'},
                    {'asset': '股市', 'dir': 'down', 'when': '高于预期', 'why': '衰退担忧'},
                    {'asset': '黄金', 'dir': 'up', 'when': '高于预期', 'why': '避险'},
                    {'asset': '美元', 'dir': 'down', 'when': '高于预期', 'why': '宽松预期'},
                ],
                'longTerm': '触发 Sahm 规则 (3个月均升0.5pt) → 衰退交易全面启动; 初请4周均>280K 是先行确认',
                'current': None,  # 动态回填
            },
        ],
    },
    'analystView': '占位(regime 计算后按 signal 覆盖)',
    'whatToWatch': [
        {'trigger':'<span class="watch-threshold">下月 CPI 报告</span>','implication':'将完整体现油价冲击, 核心环比>0.3%冲击降息定价','status':'关键事件'},
        {'trigger':f'失业率触及 <span class="watch-threshold">4.4%</span>','implication':'接近 Sahm 衰退规则, 鸽派论据压倒鹰派','status':f'距离 {max(0,4.4-unrate):.1f}pt'},
        {'trigger':'<span class="watch-threshold">下月非农</span>','implication':'若连续<180K, 就业降温趋势确认','status':'关键事件'},
    ]
}


# 经济指标: 增补"最新公布 / 下次公布" + 数据源 (基于发布频率规律推算, 标注预计)
for _m in DATA['economy']['metrics'] + DATA['economy'].get('trendData', []):
    _ri = release_info(_m.get('tag'))
    if _ri:
        _m['release'] = _ri
    _rk = RELEASE_MAP.get(_m.get('tag'))
    if _rk:
        _m['source'] = SOURCE_MAP.get(_rk[0], '')

# ===== 经济数据公布对比：公布值 vs 市场预期值（策展） =====
# 载入 economic_releases.json（公布值来自BLS/BEA，市场预期为彭博/路透一致预期中值），
# 计算 预期差 与 结论（好于/差于/符合预期，按市场反应方向），供前端对比面板与指标卡使用。
try:
    _ER = json.load(open(SCRIPT_DIR / 'economic_releases.json', encoding='utf-8'))
    print('[gen_datajs] loaded economic_releases.json', file=sys.stderr, flush=True)
except Exception:
    _ER = None
    print('[gen_datajs] economic_releases.json 缺失, 公布对比面板留空', file=sys.stderr, flush=True)

_ER_RELEASES = []
_ER_BY_TAG = {}
if _ER:
    for _r in _ER.get('releases', []):
        _unit = _r.get('unit', '%')
        _hib = _r.get('higherIsBetter', True)
        _tol = float(_r.get('tolerance', 0.1))
        _act, _con, _prev = _r.get('actual'), _r.get('consensus'), _r.get('previous')

        def _fmt(v):
            if v is None:
                return '—'
            if _unit == 'K':
                return ('+' if v >= 0 else '') + ('%.0f' % v) + 'K'
            return ('%.1f' % v) + '%'

        _surp = (None if (_act is None or _con is None) else _act - _con)
        if _surp is None:
            _verdict = 'na'
        elif abs(_surp) <= _tol:
            _verdict = 'inline'
        else:
            _verdict = 'beat' if ((_act > _con) if _hib else (_act < _con)) else 'miss'
        _item = dict(_r)
        _item['actualStr'] = _fmt(_act)
        _item['consensusStr'] = _fmt(_con)
        _item['previousStr'] = _fmt(_prev)
        _item['surprise'] = _surp
        if _surp is None:
            _item['surpriseStr'] = '—'
        elif _verdict == 'inline':
            _item['surpriseStr'] = '符合预期'
        elif _unit == 'K':
            _item['surpriseStr'] = ('低于预期 ' if _surp < 0 else '高于预期 ') + ('%.0f' % abs(_surp)) + 'K'
        else:
            _item['surpriseStr'] = ('低于预期 ' if _surp < 0 else '高于预期 ') + ('%.1f' % abs(_surp)) + 'pt'
        _item['verdict'] = _verdict
        _ER_RELEASES.append(_item)
        _ER_BY_TAG[_r.get('tag')] = _item
    _ER_RELEASES.sort(key=lambda x: x.get('releaseDate', ''), reverse=True)

DATA['economy']['releases'] = _ER_RELEASES
DATA['economy']['releasesMeta'] = {
    'asOf': (_ER or {}).get('asOf'),
    'source': (_ER or {}).get('source', ''),
}

# ===== 经济数据→资产传导机制: 卡片 current 动态回填 (原为 2026-07 硬编码文本) =====
# 口径: NFP/UNRATE/GDP 用 ER 最新期次+一致预期差; PCE/SuperCore 无同期一致预期 -> 写前值,
# 不编造"符合预期"; CPI/Core 的 ER 条目参考期可能落后于本地序列末尾 -> 用本地现算同比,
# 前值按 ER 期次是否等于现算期次决定取 actual 还是 previous, 避免把旧预期配到新数据上。
_TM_IND = {x['tag']: x for x in DATA['economy']['transmissionMap']['indicators']}

def _tm_er(tag):
    return _ER_BY_TAG.get(tag) or {}

def _tm_prev(e, cur_period):
    """前值标签: ER 与现算同期则取 previous, 否则 ER 的 actual 就是现算值的前一月。"""
    if not e:
        return '前值 —'
    if e.get('periodLabel') == cur_period:
        return (e.get('previousLabel') or '前值') + ' ' + str(e.get('previousStr') or '—')
    return (e.get('periodLabel') or '前值') + ' ' + str(e.get('actualStr') or '—')

_cpi_ser = s('cpi') or s('core_cpi')
_cpi_period = (_cpi_ser[-1][0][5:7].lstrip('0') + '月') if _cpi_ser else '最新'
_ec, _ecc = _tm_er('CPI'), _tm_er('Core')
_TM_IND['CPI']['current'] = (
    '%s CPI %.1f%% / 核心 %.1f%% (%s / %s)'
    % (_cpi_period, cpi_yoy, core_cpi_yoy, _tm_prev(_ec, _cpi_period), _tm_prev(_ecc, _cpi_period))
) if (cpi_yoy is not None and core_cpi_yoy is not None) else None

_e = _tm_er('NFP')
if _e.get('actual') is not None:
    _TM_IND['NFP']['current'] = '%s %s (一致预期 %s, %s)' % (
        _e.get('periodLabel') or '', _e.get('actualStr'), _e.get('consensusStr'), _e.get('surpriseStr'))

_e = _tm_er('GDP')
if _e.get('actual') is not None:
    _TM_IND['GDP']['current'] = '%s 实际 %s (预期 %s, %s)' % (
        _e.get('periodLabel') or '', _e.get('actualStr'), _e.get('consensusStr'), _e.get('surpriseStr'))

_ep, _es = _tm_er('PCE'), _tm_er('SuperCore')
def _tm_p2(v):
    return ('%.2f%%' % v) if isinstance(v, (int, float)) else '—'
if _ep.get('actual') is not None and _es.get('actual') is not None:
    _TM_IND['PCE']['current'] = '%s 核心 PCE %s / 超级核心 %s (前值 %s / %s)' % (
        _ep.get('periodLabel') or '', _tm_p2(_ep['actual']), _tm_p2(_es['actual']),
        _tm_p2(_ep.get('previous')), _tm_p2(_es.get('previous')))

_e = _tm_er('UNRATE')
_claims = val('claims')
_claim_s = ('%.0fK' % (_claims / 1000)) if _claims is not None else '—'
if _e.get('actual') is not None:
    _TM_IND['UNRATE']['current'] = '%s %s (预期 %s, %s) · 初请 %s' % (
        _e.get('periodLabel') or '', _e.get('actualStr'), _e.get('consensusStr'),
        _e.get('surpriseStr'), _claim_s)

_tm_missing = [x['tag'] for x in DATA['economy']['transmissionMap']['indicators'] if not x.get('current')]
if _tm_missing:
    print('[gen_datajs] transmissionMap current 回填缺失: %s' % ','.join(_tm_missing), file=sys.stderr, flush=True)
else:
    print('[gen_datajs] transmissionMap current 回填 OK: %s' % ' | '.join(
        x['tag'] + ':' + x['current'] for x in DATA['economy']['transmissionMap']['indicators']),
        file=sys.stderr, flush=True)

# 用策展真实发布日校正指标卡的"最新公布"标记 (数据驱动, 覆盖 release_info 的规则近似日)
# 例: PCE 规则估算 latest≈月末最后交易日(8/31), 实为 BEA 报告日 8/26; 以 economic_releases.json 的
# releaseDate 为准, 避免"标记公布日"滞后/错位。此时 _ER_BY_TAG 已加载, 重算 release_info 同时拿到
# 基于真实发布日顺延的 next (如 PCE next=9/30, 而非规则误推的 8/31)。
for _m in DATA['economy']['metrics'] + DATA['economy'].get('trendData', []):
    _er = _ER_BY_TAG.get(_m.get('tag'))
    if _er and _er.get('releaseDate'):
        _ri2 = release_info(_m.get('tag'))
        _m['release'] = {
            'latest': (_ri2 or {}).get('latest') or _er['releaseDate'],
            'next': (_ri2 or {}).get('next'),
            'estimated': False,
        }

def _build_econ_regime():
    """经济 regime 判定 (2026-08-12 优化版)。
    三块评分 (劳动力 0-100 健康 / 通胀 0-100 压力 / 增长 0-100 强劲) + 市场预期差修正,
    输出 risk-on / risk-off / stagflation / reflation / disinflation / mixed。"""
    # ---------- 1. 劳动力市场评分 (高=健康) ----------
    labor = 50.0
    labor_pts = []
    _u = unrate_tf.get('m')
    if _u is not None:
        if _u < -0.05: labor += 12; labor_pts.append(f'失业率回落 ({_u:+.1f}pt)')
        elif _u > 0.05: labor -= 15; labor_pts.append(f'失业率回升 ({_u:+.1f}pt)')
        else: labor_pts.append('失业率走平')
    if payems_mom is not None:
        if payems_mom >= 180: labor += 12; labor_pts.append(f'非农 {payems_mom:+.0f}K 强劲')
        elif payems_mom >= 50: labor += 4; labor_pts.append(f'非农 {payems_mom:+.0f}K 温和')
        else: labor -= 12; labor_pts.append(f'非农 {payems_mom:+.0f}K 偏弱')
    if _claims_4wk is not None:
        if _claims_4wk < 220000: labor += 6; labor_pts.append('初请低位')
        elif _claims_4wk > 280000: labor -= 12; labor_pts.append('初请走高')
        else: labor_pts.append('初请中性')
    if _sahm.get('triggered'):
        labor -= 25; labor_pts.append('⚠ Sahm 规则触发!')
    if val('quits_rate'):
        if val('quits_rate') >= 2.0: labor += 6; labor_pts.append('辞职率回升(信心)')
        elif val('quits_rate') <= 1.5: labor -= 5; labor_pts.append('辞职率低位')
    if val('participation'):
        if val('participation') >= 63: labor += 4; labor_pts.append('参与率健康')
        elif val('participation') <= 61.5: labor -= 6; labor_pts.append('参与率走低')
    labor = max(0.0, min(100.0, round(labor)))

    # ---------- 2. 通胀评分 (高=压力大) ----------
    infl = 50.0
    infl_pts = []
    if cpi_yoy is not None:
        if cpi_yoy > 4: infl += 20; infl_pts.append(f'CPI {cpi_yoy:.1f}% 高位')
        elif cpi_yoy > 3: infl += 10; infl_pts.append(f'CPI {cpi_yoy:.1f}% 偏高')
        elif cpi_yoy < 2.5: infl -= 12; infl_pts.append(f'CPI {cpi_yoy:.1f}% 低位')
        else: infl_pts.append(f'CPI {cpi_yoy:.1f}% 中性')
    if core_cpi_yoy is not None:
        infl += 0 if core_cpi_yoy <= 3 else (8 if core_cpi_yoy <= 4 else 15)
        infl_pts.append(f'核心CPI {core_cpi_yoy:.1f}%')
    if core_pce_yoy is not None:
        infl += 0 if core_pce_yoy <= 2.6 else (6 if core_pce_yoy <= 3.3 else 12)
        infl_pts.append(f'核心PCE {core_pce_yoy:.1f}%')
    if _sc_yoy is not None:
        if _sc_yoy > 3.5: infl += 10; infl_pts.append(f'超级核心 {_sc_yoy:.1f}% 压力')
        elif _sc_yoy < 3.0: infl -= 6; infl_pts.append(f'超级核心 {_sc_yoy:.1f}% 缓和')
    if cpi_d1 is not None:
        if cpi_d1 < -0.2: infl -= 8; infl_pts.append(f'CPI 环比 {cpi_d1:+.1f}pt 回落')
        elif cpi_d1 > 0.2: infl += 8; infl_pts.append(f'CPI 环比 {cpi_d1:+.1f}pt 回升')
    if val('bei10'):
        if val('bei10') > 2.6: infl += 6; infl_pts.append('通胀预期走高')
        elif val('bei10') < 2.2: infl -= 5; infl_pts.append('通胀预期回落')
    infl = max(0.0, min(100.0, round(infl)))

    # ---------- 3. 增长评分 (高=强劲) ----------
    growth = 50.0
    growth_pts = []
    if gdp_qoq is not None:
        if gdp_qoq >= 2.5: growth += 15; growth_pts.append(f'GDP {gdp_qoq:.1f}% 强劲')
        elif gdp_qoq >= 1: growth += 5; growth_pts.append(f'GDP {gdp_qoq:.1f}% 温和')
        else: growth -= 15; growth_pts.append(f'GDP {gdp_qoq:.1f}% 疲弱')
    if val('gdpnow') is not None:
        if val('gdpnow') >= 2.5: growth += 8; growth_pts.append(f'GDPNow {val("gdpnow"):.1f}%')
        elif val('gdpnow') <= 0.5: growth -= 10; growth_pts.append(f'GDPNow {val("gdpnow"):.1f}% 低迷')
    if val('wei') is not None:
        if val('wei') >= 2: growth += 6; growth_pts.append('WEI 动能强')
        elif val('wei') <= -1: growth -= 10; growth_pts.append('WEI 转负')
    if val('mfg_pmi') is not None:
        if val('mfg_pmi') >= 52: growth += 6; growth_pts.append(f'制造业PMI {val("mfg_pmi"):.1f} 扩张')
        elif val('mfg_pmi') < 48: growth -= 10; growth_pts.append(f'制造业PMI {val("mfg_pmi"):.1f} 收缩')
    if val('svc_pmi') is not None:
        if val('svc_pmi') >= 52: growth += 5; growth_pts.append(f'服务业PMI {val("svc_pmi"):.1f} 扩张')
        elif val('svc_pmi') < 48: growth -= 8; growth_pts.append(f'服务业PMI {val("svc_pmi"):.1f} 收缩')
    if retail is not None:
        if retail_mom and retail_mom[-1][1] is not None:
            if retail_mom[-1][1] >= 0.4: growth += 4; growth_pts.append('零售环比强')
            elif retail_mom[-1][1] <= -0.3: growth -= 6; growth_pts.append('零售环比弱')
    growth = max(0.0, min(100.0, round(growth)))

    # ---------- 4. 市场预期差修正 (最近 5 条发布) ----------
    exp_pts = []
    for _r in _ER_RELEASES[:5]:
        v = _r.get('verdict')
        tag = _r.get('tag', '')
        if v not in ('beat', 'miss'):
            continue
        nm = _r.get('indicator', tag)
        if tag in ('NFP', 'UNRATE', 'LPR', 'GDP'):
            if v == 'beat': growth += 6; labor += 4; exp_pts.append(f'{nm} 好于预期')
            else: growth -= 6; labor -= 4; exp_pts.append(f'{nm} 差于预期')
        elif tag in ('CPI', 'Core', 'PCE', 'SuperCore'):
            # 通胀指标: 公布值低=好消息(降通胀), 公布值高=坏消息
            if v == 'beat': infl -= 8; exp_pts.append(f'{nm} 低于预期(利好)')
            else: infl += 8; exp_pts.append(f'{nm} 高于预期(利空)')
    growth = max(0.0, min(100.0, growth))
    labor = max(0.0, min(100.0, labor))
    infl = max(0.0, min(100.0, infl))

    # ---------- 5. 综合判定 ----------
    _ir = THRESHOLDS['inflation_regime']
    if labor <= _ir['labor_stagflation_max'] and infl >= _ir['infl_stagflation_min']:
        signal, label = 'stagflation', '滞胀风险：就业走弱 + 通胀高企'
    elif growth <= _ir['growth_slow_max']:
        signal = 'risk-off' if labor <= _ir['labor_riskoff_max'] else 'mixed'
        label = '增长放缓 + 就业转弱' if signal == 'risk-off' else '增长分化（动能不足）'
    elif infl >= _ir['infl_reflation_min']:
        signal = 'reflation' if growth >= _ir['growth_reflation_min'] else 'stagflation'
        label = '再通胀：增长回升 + 通胀升温' if signal == 'reflation' else '滞胀风险：增长乏力 + 通胀高企'
    elif growth >= _ir['growth_goldilocks_min'] and labor >= _ir['labor_goldilocks_min'] and infl <= _ir['infl_goldilocks_max']:
        signal, label = 'risk-on', '金发女孩：增长稳健 + 就业健康 + 通胀温和'
    elif infl <= _ir['infl_disinflation_max'] and growth >= _ir['growth_disinflation_min']:
        signal, label = 'disinflation', '通胀回落：增长平稳 + 通胀趋势下行'
    else:
        signal, label = 'mixed', '多因子分化：无单一主导'
    confidence = _confidence(signal, gdp_qoq is not None, unrate_tf.get('m') is not None, cpi_yoy is not None,
                             _claims_4wk is not None, _sc_yoy is not None, bool(_ER_RELEASES))
    desc = (f'劳动力 {labor}/100 · 通胀 {infl}/100 · 增长 {growth}/100。'
            + (' / '.join((labor_pts + infl_pts + growth_pts + exp_pts)[:6]) or '数据待更新'))
    return {'signal': signal, 'label': label, 'confidence': confidence, 'description': desc,
            'scores': {'labor': labor, 'inflation': infl, 'growth': growth}, 'drivers': (labor_pts + infl_pts + growth_pts + exp_pts)}

# 计算经济 regime (需在 economic_releases 载入后, 以便纳入市场预期差)
_econ_regime = _build_econ_regime()
_e_signal = _econ_regime['signal']
_e_label = _econ_regime['label']
DATA['economy']['regime'] = _econ_regime

# ====== 利率路径多维度算法 (2026-08-13 优化) ======
# 融合 ①隐含路径(1Y-FF, 单次会议) ②短端波动(2Y周std) ③经济regime ④鹰鸽积分 → 完整 5 段概率
_e_sig_path = _econ_regime.get('signal', 'mixed')
if _e_sig_path == 'stagflation':   _regime_bias_path = +0.6
elif _e_sig_path == 'reflation':   _regime_bias_path = +0.3
elif _e_sig_path == 'risk-off':    _regime_bias_path = +0.2
elif _e_sig_path == 'disinflation': _regime_bias_path = -0.6
elif _e_sig_path == 'risk-on':     _regime_bias_path = -0.3
else:                              _regime_bias_path = 0.0
_hawk_bias_path = (_hawk_score_data - 5) * 0.06
# mean: 单次会议隐含变动 (单位: 次25bp), 正=降息, 负=加息; 1Y 含12月预期 → /12 单次会议
_mean_cuts = ((_impl_cuts_1m or 0) / 12.0) - _regime_bias_path - _hawk_bias_path
_std_cuts = max(0.4, (_v_2y_vol or 12) / 25.0)

def _norm_cdf_path(x, mu=0, sigma=1):
    return 0.5 * (1 + _math.erf((x - mu) / (sigma * _math.sqrt(2))))
def _seg_path(mu, sigma, lo, hi):
    return max(0, _norm_cdf_path(hi, mu, sigma) - _norm_cdf_path(lo, mu, sigma))

# 概率段: 正 mean → 降息; 负 mean → 加息; 5 段按 ±1.5/±0.5 划分
# cut50  = P(0.5 < N < 1.5)   强烈降息
# cut25  = P(0   < N < 0.5)   中等降息
# hold   = P(-0.5≤ N ≤ 0.5)   维持 ±0.5 步 (≈12bp 范围内)
# hike25 = P(-1.5 < N < -0.5)  中等加息
# hike50 = P(N ≤ -1.5)        强烈加息
_hold_p  = round(_seg_path(_mean_cuts, _std_cuts, -0.5, 0.5) * 100, 1)
_cut25_p = round(_seg_path(_mean_cuts, _std_cuts,  0,   0.5) * 100, 1)
_cut50_p = round(_seg_path(_mean_cuts, _std_cuts,  0.5, 1.5) * 100, 1)
_h25_p   = round(_seg_path(_mean_cuts, _std_cuts, -1.5, -0.5) * 100, 1)
_h50_p   = round(max(0, 100 - _hold_p - _cut25_p - _cut50_p - _h25_p), 1)  # 兜底
_total_p = _hold_p + _cut25_p + _cut50_p + _h25_p + _h50_p
if _total_p and abs(_total_p - 100) > 0.05:
    _adj = 100 / _total_p
    _hold_p, _cut25_p, _cut50_p, _h25_p, _h50_p = [round(p*_adj, 1) for p in (_hold_p, _cut25_p, _cut50_p, _h25_p, _h50_p)]

DATA['fed']['hawkishDovish']['ratePath'] = {
    'nextMeeting':  _NEXT_FOMC or '2026-09-15',
    'cut50bpProb':  _cut50_p,
    'cut25bpProb':  _cut25_p,
    'holdProb':     _hold_p,
    'hike25bpProb': _h25_p,
    'hike50bpProb': _h50_p,
    'meanCuts': round(_mean_cuts, 2),
    'stdCuts':   round(_std_cuts, 2),
    'note': f'多维度正态分布: 1Y 隐含路径 {round(_impl_cuts_1m or 0,2)} 次/12月 → 下次会议 {round(_mean_cuts,2)} 次 · 短端波动 2Y 周std {_v_2y_vol:.0f}bp · 经济regime {_e_sig_path} (偏置 {_regime_bias_path:+.1f}) · 鹰鸽积分 {round(_hawk_score_data,1)} ({_hawk_label_data})'
}
# chartNotes.probNote 与 ratePath 5 段概率保持同口径
# (原实现引用 _cut_prob/_hike_prob 占位模型, 且完全不含加息项——刚好在加息周期里给出误导性描述)
DATA['fed'].setdefault('chartNotes', {})['probNote'] = (
    f'{_fomc_md or "下次会议"}会议: 维持 {_hold_p:.0f}% / 降息 {_cut25_p+_cut50_p:.0f}% / '
    f'加息 {_h25_p+_h50_p:.0f}% · 由短端曲线+2Y波动+经济regime动态推算')
# 同步: transmissionMap 中的 RatePath current 用真实 5 段概率
try:
    _rp_tm = DATA['fed'].get('transmissionMap', {}).get('indicators', [])
    for _ind in _rp_tm:
        if _ind.get('tag') == 'RatePath':
            _ind['current'] = (f'下次会议 {_NEXT_FOMC or "9/15"} · 维持 {_hold_p:.0f}% / 加息 {_h25_p+_h50_p:.0f}% / 降息 {_cut25_p+_cut50_p:.0f}%')
            _ind['longTerm'] = ('降息周期 = 股债双牛(温和衰退除外); 加息周期 = 成长/长久期承压, 价值/现金占优; 当前市场定价维持 '
                                f'{_hold_p:.0f}% / 加息 {_h25_p+_h50_p:.0f}% / 降息 {_cut25_p+_cut50_p:.0f}%')
except Exception:
    pass

# 按实际 signal 选择分析师解读文案 (覆盖占位)
_ANALYST_VIEWS = {
    'risk-on': f'数据偏暖: 增长 (GDP 同比 {f2(gdp_yoy)}%) 稳健、就业 (失业率 {f2(unrate)}%) 健康、通胀 (CPI 同比 {f1(cpi_yoy)}%) 受控。对美联储, 降息窗口相对从容; 变量仍是油价: WTI 回落则 Q4 通胀回 2.5% 轨道、降息顺理成章, 站稳高位则"higher for longer"构成上行风险。',
    'risk-off': f'数据转弱: 增长 (GDP 同比 {f2(gdp_yoy)}%) 放缓、就业 (失业率 {f2(unrate)}%) 走高、通胀 (CPI 同比 {f1(cpi_yoy)}%) 回升。对美联储, 滞胀式组合压缩政策空间; 变量是油价: WTI 站稳高位则"higher for longer", 构成主要下行风险场景。',
    'mixed': f'数据分化: 增长 (GDP 同比 {f2(gdp_yoy)}%) 与就业 (失业率 {f2(unrate)}%) 一强一弱、通胀 (CPI 同比 {f1(cpi_yoy)}%) 能源推升核心横盘。对美联储无压倒性论据, 政策取决于边际变化; 变量是油价: WTI 回落则 Q4 通胀回 2.5% 轨道、9月降息顺理成章, 站稳高位则"higher for longer"是下行风险场景。',
    'stagflation': f'滞胀组合: 增长 (GDP 同比 {f2(gdp_yoy)}%) 乏力 + 通胀 (CPI 同比 {f1(cpi_yoy)}%, 核心 {f1(core_cpi_yoy)}%) 高企 + 就业边际转弱 (失业率 {f2(unrate)}%)。美联储最被动的场景——加息压通胀伤增长、降息稳增长助通胀; 政策空间极小, 股债双杀风险高, 黄金/能源相对占优。',
    'reflation': f'再通胀组合: 增长 (GDP 同比 {f2(gdp_yoy)}%) 回升 + 通胀 (CPI 同比 {f1(cpi_yoy)}%) 重新上行, 就业 (失业率 {f2(unrate)}%) 仍有韧性。名义增长上行利好商品/顺周期/价值股; 对美联储意味着"higher for longer", 长端利率与收益率曲线陡峭化是主要交易。',
    'disinflation': f'通胀回落组合: 通胀 (CPI 同比 {f1(cpi_yoy)}%, 核心 {f1(core_cpi_yoy)}%) 趋势下行, 增长 (GDP 同比 {f2(gdp_yoy)}%) 与就业 (失业率 {f2(unrate)}%) 尚稳。美联储最可能"维持观望→转鸽", 利好长久期债券与成长股; 风险是若就业失速则切向衰退交易。',
}
DATA['economy']['analystView'] = _ANALYST_VIEWS.get(_e_signal, _ANALYST_VIEWS['mixed'])

# 交叉链接到指标卡：在 CPI/核心CPI/非农/失业率/GDP 卡上显示"市场预期 + 结论"
for _m in DATA['economy']['metrics']:
    _ri = _ER_BY_TAG.get(_m.get('tag'))
    if _ri:
        _m['consensusInfo'] = {
            'consensus': _ri['consensusStr'],
            'verdict': _ri['verdict'],
            'periodLabel': _ri.get('periodLabel', ''),
        }

# 数据获取时间 (全局, 用于板块内统一标注)
DATA['economy']['generatedAt'] = GEN_AT
# PMI 数据源元信息 (是否静态兜底): 供前端打"数据可能过期"警告标
DATA['economy']['pmi_meta'] = C.get('pmi_meta', {})
DATA['economy']['empire_meta'] = C.get('empire_meta', {})
# 劳动力市场供需价格三角框架 (近 3 年月度 9 序列, 3 panel)
DATA['economy']['laborTriangleChart'] = _build_labor_triangle()

# 信用市场
print('[gen_datajs] generating credit section...', file=sys.stderr, flush=True)
ccc=val('ccc'); hyv=val('hy'); igv=val('ig'); bbb=val('bbb'); bb=val('bb'); b=val('b'); aaa=val('aaa'); aa=val('aa'); av=val('a')

# 信用 regime (2026-08-12 优化): HY 利差分位 + CCC 分层 + NFCI + 利差变化方向
# HY 整体窄通常代表风险偏好, 但如果 CCC 已同时处于历史高位,
# 说明信用市场内部分层, 应判为 risk-off/信用分层而非风险偏好。
_cr_hy_pct = pct('hy'); _cr_ccc_pct = pct('ccc'); _cr_nfci = val('nfci')
_cr_hy_w = tfm('hy').get('w') or 0     # HY OAS 周变
_cr_ig_w = tfm('ig').get('w') or 0     # IG OAS 周变
_cr_signal = 'mixed'
if _cr_hy_pct is not None and _cr_hy_pct > 70: _cr_signal = 'risk-off'
elif _cr_nfci is not None and _cr_nfci > 0: _cr_signal = 'risk-off'
elif _cr_hy_pct is not None and _cr_hy_pct < 30:
    if _cr_ccc_pct is not None and _cr_ccc_pct > 80:
        _cr_signal = 'risk-off'
    else:
        _cr_signal = 'risk-on'
# 方向修正: 利差快速走阔 (周变 > 10bp) 即使分位不高也提示风险
if _cr_signal == 'mixed' and (_cr_hy_w > 10 or _cr_ig_w > 5):
    _cr_signal = 'risk-off'
elif _cr_signal == 'risk-on' and _cr_hy_w > 8:
    _cr_signal = 'mixed'   # 利差低位但开始走阔 → 降级
_cr_label = '信用分层, 低评级承压' if _cr_signal=='risk-off' else ('利差极窄, 风险偏好' if _cr_signal=='risk-on' else '利差平静但内部分化')

DATA['credit'] = {
    # 资本分配容忍度子信号 (2026-10-23): 资金对企业「狂热扩张 vs 回报股东」还剩多少容忍
    'capitalAllocation': _CATI,
    'regime': {'label':_cr_label,'signal':_cr_signal,'confidence':_confidence(_cr_signal, _cr_hy_pct is not None, _cr_nfci is not None, ccc is not None, igv is not None),
        'description':f'HY OAS {f2(hyv)}% (历史分位 {_cr_hy_pct}), CCC 利差 {f2(ccc)}% (分位 {pct("ccc")}), IG {f2(igv)}%。信用市场内部是否分层是风险偏好的关键观察。'},
    'keySignals': [
        {'title':f'CCC 利差 {f2(ccc)}% ({("走阔" if (tfm("ccc").get("w") or 0)>0 else ("收窄" if (tfm("ccc").get("w") or 0)<0 else "持平"))})',
         'meaning':(
             '最弱信用率先承压是周期中后期特征, 分层说明聪明钱撤离最弱信用。'
             if (tfm('ccc').get('w') or 0) > 0
             else ('最弱信用利差收敛, 风险偏好改善。'
                   if (tfm('ccc').get('w') or 0) < 0
                   else 'CCC 利差持平。')),
         'direction':_msig(dir_of(tfm('ccc').get('w')), False)},
        {'title':f'HY OAS {f2(hyv)}% 处历史 {pct("hy")} 分位',
         'meaning':(
             '利差走阔, 信用市场开始为坏消息定价。'
             if (tfm('hy').get('w') or 0) > 0
             else ('利差收窄, 风险偏好稳健。'
                   if (tfm('hy').get('w') or 0) < 0
                   else '利差极窄, 信用市场未为任何坏消息定价——这是脆弱性而非安全性。')),
         'direction':_msig(dir_of(tfm('hy').get('w')), False)},
        {'title':f'IG OAS {f2(igv)}% 处历史 {pct("ig")} 分位',
         'meaning':(
             '高质量信用利差走阔, 冲击开始触及核心信用。'
             if (tfm('ig').get('w') or 0) > 0
             else ('高质量信用利差收窄, 核心信用稳健。'
                   if (tfm('ig').get('w') or 0) < 0
                   else '高质量信用纹丝不动, 冲击尚未触及核心信用。')),
         'direction':_msig(dir_of(tfm('ig').get('w')), False)},
    ],
    'metrics': [
        {'label':'IG OAS','value':f2(igv)+'%','change':bp(tfm('ig')['d']*100),'dir':dir_of(tfm('ig')['d']),'tag':'IG','percentile':pct('ig'),'signal':_msig(dir_of(tfm('ig')['d']), False),'meaning':'投资级利差极窄','changes':{k:(bp(tfm('ig')[k]*100) if tfm('ig')[k] is not None else '—') for k in ('d','w','m','h6')},'sparkline':series30('ig')},
        {'label':'BBB OAS','value':f2(bbb)+'%','change':bp(tfm('bbb')['d']*100),'dir':dir_of(tfm('bbb')['d']),'tag':'BBB','percentile':pct('bbb'),'signal':_msig(dir_of(tfm('bbb')['d']), False),'meaning':'堕落天使风险区','changes':{k:(bp(tfm('bbb')[k]*100) if tfm('bbb')[k] is not None else '—') for k in ('d','w','m','h6')},'sparkline':series30('bbb')},
        {'label':'BB OAS','value':f2(bb)+'%','change':bp(tfm('bb')['d']*100),'dir':dir_of(tfm('bb')['d']),'tag':'BB','percentile':pct('bb'),'signal':_msig(dir_of(tfm('bb')['d']), False),'meaning':'HY最高档仍稳定','changes':{k:(bp(tfm('bb')[k]*100) if tfm('bb')[k] is not None else '—') for k in ('d','w','m','h6')},'sparkline':series30('bb')},
        {'label':'B OAS','value':f2(b)+'%','change':bp(tfm('b')['d']*100),'dir':dir_of(tfm('b')['d']),'tag':'B','percentile':pct('b'),'signal':_msig(dir_of(tfm('b')['d']), False),'meaning':'中间地带轻微走阔','changes':{k:(bp(tfm('b')[k]*100) if tfm('b')[k] is not None else '—') for k in ('d','w','m','h6')},'sparkline':series30('b')},
        {'label':'CCC OAS','value':f2(ccc)+'%','change':bp(tfm('ccc')['d']*100),'dir':dir_of(tfm('ccc')['d']),'tag':'CCC','percentile':pct('ccc'),'signal':_msig(dir_of(tfm('ccc')['d']), False),'meaning':'最弱信用率先承压','changes':{k:(bp(tfm('ccc')[k]*100) if tfm('ccc')[k] is not None else '—') for k in ('d','w','m','h6')},'sparkline':series30('ccc')},
        {'label':'HY OAS (整体)','value':f2(hyv)+'%','change':bp(tfm('hy')['d']*100),'dir':dir_of(tfm('hy')['d']),'tag':'HY','percentile':pct('hy'),'signal':_msig(dir_of(tfm('hy')['d']), False),'meaning':'整体利差极窄','changes':{k:(bp(tfm('hy')[k]*100) if tfm('hy')[k] is not None else '—') for k in ('d','w','m','h6')},'sparkline':series30('hy')},
        {'label':'NFCI','value':f2(val('nfci')),'change':f'{tfm("nfci")["d"]:+.2f}','dir':dir_of(tfm('nfci')['d']),'tag':'NFCI','percentile':pct('nfci'),'signal':_msig(dir_of(val('nfci')), False),'meaning':'金融条件宽松, 转正是风险信号','changes':{k:(round(tfm('nfci')[k],2) if tfm('nfci')[k] is not None else '—') for k in ('d','w','m','h6')},'sparkline':series30('nfci')},
        {'label':'违约率 TTM','value':_default_rate_display,'change':('+0.1pt' if _default_rate_val else '+0.3pt'),'dir':'up' if (_default_rate_val and _default_rate_val > 3) else 'mixed','tag':'Default','percentile':_default_rate_pct if _default_rate_pct else 40,'signal':'bearish' if (_default_rate_val and _default_rate_val > 4) else 'mixed','meaning':'商业银行违约率(FRED实时)' if _default_rate_val else '低于4.5%均值但向上','changes':{'d':'—','w':'—','m':('+0.1pt' if _default_rate_val else '+0.3pt'),'h6':('+0.3pt' if _default_rate_val else '+0.5pt')},'sparkline':series30('default_rate') if _default_rate_val else series30('ccc')},
    ],
    'trendData': [
        {'name':'HY OAS (整体高收益)','unit':'bp','current':f2(hyv)+'%','changes':{k:(round(tfm('hy')[k]*100,1) if tfm('hy')[k] is not None else None) for k in ('d','w','m','h6')},'meaning':'四尺度压缩——信用未定价股市下跌'},
        {'name':'CCC OAS (最弱信用)','unit':'bp','current':f2(ccc)+'%','changes':{k:(round(tfm('ccc')[k]*100,1) if tfm('ccc')[k] is not None else None) for k in ('d','w','m','h6')},'meaning':'近月反转走阔——聪明钱撤离最弱环节'},
        {'name':'IG OAS (投资级)','unit':'bp','current':f2(igv)+'%','changes':{k:(round(tfm('ig')[k]*100,1) if tfm('ig')[k] is not None else None) for k in ('d','w','m','h6')},'meaning':'高质量信用纹丝不动'},
        {'name':'CCC-BB 分层利差','unit':'bp','current':f2(ccc-bb)+'%','changes':{k:(round((tfm('ccc')[k]-tfm('bb')[k])*100,1) if (tfm('ccc')[k] is not None and tfm('bb')[k] is not None) else None) for k in ('d','w','m','h6')},'meaning':'分层走阔——风险偏好退潮的结构证据'},
    ],
    'chartData': {'labels': _dates_for('ig'), 'series': {'IG':series90('ig'),'BBB':series90('bbb'),'BB':series90('bb'),'CCC':series90('ccc')}},
    'ladder': {'ratings':['AAA','AA','A','BBB','BB','B','CCC'],
        'oas':[f2(aaa),f2(aa),f2(av),f2(bbb),f2(bb),f2(b),f2(ccc)],
        'histMedian':_credit_ladder_median,
        'histP10':_credit_ladder_p10},
    'ratingTable': [
        {'rating':'AAA','oas':f2(aaa)+'%','median':f'{_credit_ladder_median[0]:.2f}%' if _credit_ladder_median[0] else '0.55%','vsMedian':'偏窄' if (aaa and _credit_ladder_median[0] and aaa < _credit_ladder_median[0]) else '正常','default5y':'0.0%','note':'无定价意义'},
        {'rating':'AA','oas':f2(aa)+'%','median':f'{_credit_ladder_median[1]:.2f}%' if _credit_ladder_median[1] else '0.75%','vsMedian':'偏窄' if (aa and _credit_ladder_median[1] and aa < _credit_ladder_median[1]) else '正常','default5y':'0.0%','note':'高质量'},
        {'rating':'A','oas':f2(av)+'%','median':f'{_credit_ladder_median[2]:.2f}%' if _credit_ladder_median[2] else '1.00%','vsMedian':'偏窄' if (av and _credit_ladder_median[2] and av < _credit_ladder_median[2]) else '正常','default5y':'0.1%','note':'中上质量'},
        {'rating':'BBB','oas':f2(bbb)+'%','median':f'{_credit_ladder_median[3]:.2f}%' if _credit_ladder_median[3] else '1.50%','vsMedian':'偏窄' if (bbb and _credit_ladder_median[3] and bbb < _credit_ladder_median[3]) else '正常','default5y':'0.3%','note':'堕落天使风险区'},
        {'rating':'BB','oas':f2(bb)+'%','median':f'{_credit_ladder_median[4]:.2f}%' if _credit_ladder_median[4] else '3.00%','vsMedian':'偏窄' if (bb and _credit_ladder_median[4] and bb < _credit_ladder_median[4]) else '正常','default5y':'1.2%','note':'HY最高档'},
        {'rating':'B','oas':f2(b)+'%','median':f'{_credit_ladder_median[5]:.2f}%' if _credit_ladder_median[5] else '5.50%','vsMedian':'偏窄' if (b and _credit_ladder_median[5] and b < _credit_ladder_median[5]) else '正常','default5y':'4.5%','note':'开始走阔'},
        {'rating':'CCC','oas':f2(ccc)+'%','median':f'{_credit_ladder_median[6]:.2f}%' if _credit_ladder_median[6] else '12.0%','vsMedian':'偏窄' if (ccc < (_credit_ladder_median[6] or 12)) else '偏宽','default5y':'15.0%','note':f'分位{pct("ccc")}, 最弱信用率先承压'},
    ],
    'analystView': {
        'risk-off': f'信用压力确认: HY OAS 分位 {pct("hy")} 进入高位、NFCI ({f2(val("nfci"))}) 转正, 风险偏好退潮已在最弱环节 (CCC {f2(ccc)}%, 分位 {pct("ccc")}) 发生。信用对股市下跌反应通常滞后 5-10 个交易日, 当前应警惕利差补跌; 低评级 (CCC/B) 承压最明显。',
        'risk-on': f'风险偏好高涨: HY OAS 分位 {pct("hy")} 处于低位, 信用利差极窄。CCC ({f2(ccc)}%, 分位 {pct("ccc")}) 未现分层, 可作适当信用下潜, 但仍需盯住股市与利率的边际变化。',
        'mixed': f'平静下的分层: 利差整体仍窄, 但最弱环节 (CCC {f2(ccc)}%, 分位 {pct("ccc")}) 已现走阔苗头。股票已部分定价利率冲击, 信用市场反应滞后约 5-10 个交易日; 关注 HY OAS 分位 ({pct("hy")}) 是否突破阈值。',
    }[_cr_signal],
    'whatToWatch': [
        {'trigger':'HY OAS 突破 <span class="watch-threshold">3.0%</span>','implication':'信用市场开始为冲击定价, 反身性压制股市','status':f'距离 {max(0,3.0-hyv):.2f}'},
        {'trigger':'CCC-BB 利差突破 <span class="watch-threshold">7%</span>','implication':'信用分层加速, 预示违约周期启动','status':f'当前 {f2(ccc-bb)}%'},
        {'trigger':'杠杆贷款指数跌破 <span class="watch-threshold">97</span>','implication':'浮动利率贷款承压, 定价"higher for longer"','status':'当前98.3'},
    ],
    'chartNotes': {
        'ladderNote': f'CCC {f2(ccc)}% vs 历史中位 12.0% —— 最弱环节离中位最近, 分层已在发生',
        'trendNote': f'HY 月Δ{bp(tfm("hy")["m"]*100 if tfm("hy")["m"] is not None else None)} vs CCC 月Δ{bp(tfm("ccc")["m"]*100 if tfm("ccc")["m"] is not None else None)} —— 内部背离是关键信号',
    },

    # ===== 风险传导图 (利差走阔 → 实体/股市/避险) =====
    # 结构化数据, 前端渲染为 SVG 流程图 (点击节点高亮链路)
    'transmission': {
        'trigger': {
            'label': '利差快速走阔', 'threshold': '周走阔 >10bp = 系统预警',
            'icon': '⚡', 'color': '#a32d2d',
        },
        'chains': [
            {
                'id': 'financing', 'num': '①',
                'link': '企业融资成本↑', 'icon': '💰',
                'detail': '再融资困难, 利息覆盖率下降',
                'endpoint': '违约率↑', 'epColor': '#a32d2d', 'epNote': '尾部风险实化',
                'asset': '高收益债 / 个股', 'dir': 'down',
            },
            {
                'id': 'credit_creation', 'num': '②',
                'link': '银行收紧信贷', 'icon': '🏦',
                'detail': '信用创造收缩, 资产负债表受损',
                'endpoint': '实体经济降温', 'epColor': '#854f0b', 'epNote': 'GDP下修, 失业率↑',
                'asset': '小盘股 / 银行', 'dir': 'down',
            },
            {
                'id': 'deleverage', 'num': '③',
                'link': '对冲/信用基金去杠杆', 'icon': '📉',
                'detail': '强制减仓, 抛售高流动性资产',
                'endpoint': '流动性收紧', 'epColor': '#854f0b', 'epNote': '风险资产抛售蔓延',
                'asset': '高 beta 资产 / 股票', 'dir': 'down',
            },
            {
                'id': 'flight', 'num': '④',
                'link': '资金涌向避险资产', 'icon': '🛡',
                'detail': '从风险资产流向国债/黄金/美元',
                'endpoint': '避险资产走强', 'epColor': '#0f6e56', 'epNote': '正凸性: 利率下行+避险溢价',
                'asset': '美债 / 黄金 / 美元', 'dir': 'up',
            },
        ],
    },

    # ===== 各等级利差对风险传导的重要性矩阵 =====
    # 4 个重要性维度 × 7 个评级, 评分 0-5 (5=最重要)
    'importance': {
        'dimensions': [
            {'key': 'leading', 'label': '领先性',
             'desc': '率先发出系统风险信号', 'icon': '⏱'},
            {'key': 'systemic', 'label': '系统性',
             'desc': '走阔=全局风险偏好恶化', 'icon': '🌐'},
            {'key': 'tailRisk', 'label': '尾部风险',
             'desc': '定价违约/重组最敏感', 'icon': '⚠'},
            {'key': 'cycle', 'label': '周期信号',
             'desc': '反映盈利/衰退周期', 'icon': '🔄'},
        ],
        # 重要性评分 (5=极高, 0=无意义), 实际数据驱动
        'ratings': ['AAA', 'AA', 'A', 'BBB', 'BB', 'B', 'CCC'],
        'scores': {
            'AAA': {'leading': 1, 'systemic': 1, 'tailRisk': 1, 'cycle': 1, 'note': '无定价意义, 接近无风险利率'},
            'AA':  {'leading': 1, 'systemic': 2, 'tailRisk': 1, 'cycle': 1, 'note': '系统性风险先行指标'},
            'A':   {'leading': 2, 'systemic': 3, 'tailRisk': 1, 'cycle': 2, 'note': '主流投资级, 周期性敏感'},
            'BBB': {'leading': 3, 'systemic': 4, 'tailRisk': 2, 'cycle': 3, 'note': '堕落天使前沿, 系统性最强信号'},
            'BB':  {'leading': 3, 'systemic': 3, 'tailRisk': 3, 'cycle': 4, 'note': 'HY最高档, 周期信号最清晰'},
            'B':   {'leading': 4, 'systemic': 3, 'tailRisk': 4, 'cycle': 4, 'note': '中位HY, 周期+尾部'},
            'CCC': {'leading': 5, 'systemic': 3, 'tailRisk': 5, 'cycle': 4, 'note': '尾部最敏感, 周期顶部信号'},
        },
        'currentOAS': {  # 用于前端在热力图上叠加当前 OAS
            'AAA': aaa, 'AA': aa, 'A': av, 'BBB': bbb, 'BB': bb, 'B': b, 'CCC': ccc,
        },
    },
}

print('[gen_datajs] credit section OK', file=sys.stderr, flush=True)

# 波动率 —— 全部真实序列: VIX/OVX/GVZ (FRED) + VVIX/MOVE/SKEW/VIX9D/VIX3M (Yahoo)
print('[gen_datajs] generating volatility section...', file=sys.stderr, flush=True)
vix=val('vix'); vvix=val('vvix'); move=val('move'); ovx=val('ovx'); gvz=val('gvz'); skew=val('skew')
vix9d=val('vix9d'); vix3m=val('vix3m')

def rebase(arr):
    """归一化到累计收益率(起点=0%), 便于跨资产同图比较 (真实形状, 非伪造)"""
    if not arr: return []
    v0 = next((x for x in arr if x), None)
    if not v0: return []
    return [round((x / v0 - 1) * 100, 1) if x else None for x in arr]

def pt_str(x, nd=2):
    if x is None: return '—'
    return f'{x:+.{nd}f}'

def vol_metric(label, key, tag, meaning, norm, stress):
    v = val(key)
    if v is None: return None
    return {'label':label,'value':f2(v),'change':pt_str(tfm(key)['d']),
            'dir':dir_of(tfm(key)['d']),'tag':tag,'percentile':pct(key),
            'signal':'bearish' if v >= stress else ('mixed' if v >= norm else 'bullish'),
            'meaning':meaning,
            'changes':{k: pt_str(tfm(key)[k]) for k in ('d','w','m','h6')},
            'sparkline':series30(key)}
vol_metrics = [m for m in [
    vol_metric('VIX (股票)','vix','VIX','20是系统性风险确认线', TV('vol_vix_norm'), TV('vol_vix_stress')),
    vol_metric('VVIX (波动率的波动)','vvix','VVIX','>110 表示对冲VIX本身的需求激增', TV('vol_vvix_norm'), TV('vol_vvix_stress')),
    vol_metric('MOVE (债券)','move','MOVE','利率波动率, >120 债市失序', TV('vol_move_norm'), TV('vol_move_stress')),
    vol_metric('OVX (原油)','ovx','OVX','>50 供应冲击定价', TV('vol_ovx_norm'), TV('vol_ovx_stress')),
    vol_metric('GVZ (黄金)','gvz','GVZ','>25 避险需求激增', TV('vol_gvz_norm'), TV('vol_gvz_stress')),
    vol_metric('SKEW (尾部偏度)','skew','SKEW','>150 尾部保护极贵', TV('vol_skew_norm'), TV('vol_skew_stress')),
] if m]

def vol_trend(name, key, meaning):
    if val(key) is None: return None
    return {'name':name,'unit':'pt','current':f2(val(key)),
            'changes':{k:(round(tfm(key)[k],2) if tfm(key)[k] is not None else None) for k in ('d','w','m','h6')},
            'meaning':meaning}
vol_trends = [t for t in [
    vol_trend('VIX 股票波动率','vix','四尺度方向即风险偏好的温度计'),
    vol_trend('OVX 原油波动率','ovx','供给冲击定价的纯净信号'),
    vol_trend('MOVE 债券波动率','move','利率不确定性的直接度量'),
    vol_trend('VVIX','vvix','波动率市场自身的恐慌度'),
    vol_trend('SKEW 尾部偏度','skew','尾部保护需求的中期趋势'),
] if t]

# 真实期限结构: 9D / 1M(VIX) / 3M (9D与3M来自Yahoo ^VIX9D/^VIX3M)
ts_points = [(lb, v) for lb, v in [('9D', vix9d), ('1M', vix), ('3M', vix3m)] if v is not None]
ts_state = '—'
if vix is not None and vix3m is not None:
    ts_state = '倒挂(Backwardation)' if vix > vix3m else 'Contango(升水)'

# 跨资产仪表盘 (阈值=分析师判断区间, 当前值与分位=真实数据)
_ca_defs = [('VIX 股票','vix', TV('vol_vix_norm'), TV('vol_vix_stress')),('MOVE 债券','move', TV('vol_move_norm'), TV('vol_move_stress')),('OVX 原油','ovx', TV('vol_ovx_norm'), TV('vol_ovx_stress')),
            ('GVZ 黄金','gvz', TV('vol_gvz_norm'), TV('vol_gvz_stress')),('VVIX','vvix', TV('vol_vvix_norm'), TV('vol_vvix_stress')),('SKEW','skew', TV('vol_skew_norm'), TV('vol_skew_stress'))]
ca_rows = [(lb, val(k), pct(k), n, st) for lb, k, n, st in _ca_defs if val(k) is not None]
ovx_vix_gap = round(ovx - vix, 1) if (ovx is not None and vix is not None) else None
stress_assets = [lb for lb, v, p, n, st in ca_rows if v >= st]

# 波动率 regime (2026-08-12 优化): 压力区资产数量 + VIX 水平 + VIX 期限结构 + 变化方向
_n_stress = len(stress_assets)
_vix_v = vix or 0
_vix_w = tfm('vix').get('w') or 0     # VIX 周变
# VIX 期限结构: 近月>远月 (backwardation) = 压力
_ts_back = (vix is not None and vix3m is not None and vix > vix3m)
_vol_score = 0
if _n_stress >= 2: _vol_score -= 2
elif _n_stress == 1: _vol_score -= 1
if _vix_v >= TV('vol_score_high'): _vol_score -= 2
elif _vix_v >= TV('vol_score_mid'): _vol_score -= 1
elif _vix_v < TV('vol_score_low'): _vol_score += 1
if _ts_back: _vol_score -= 1
if _vix_w > 3: _vol_score -= 1
elif _vix_w < -3: _vol_score += 1
_vol_signal = 'risk-off' if _vol_score <= -2 else ('risk-on' if _vol_score >= 2 else 'mixed')
_vol_label = ('波动率压力扩散 (VIX 高位 / 期限结构倒挂)' if _vol_signal == 'risk-off' else
              ('波动率平静 (VIX 低位 + 期限结构正常)' if _vol_signal == 'risk-on' else '波动率分化'))
DATA['volatility'] = {
    'regime': {'label':_vol_label,'signal':_vol_signal,'confidence':_confidence(_vol_signal, vix is not None, vix3m is not None, len(ca_rows) >= 3),
        'description':f'当前处于压力区的资产: {(",".join(stress_assets) if stress_assets else "无")}。VIX {f2(vix)}' + (f', OVX {f2(ovx)}' if ovx else '') + (f', MOVE {f2(move)}' if move else '') + '。波动率分化形态反映压力是否从单一资产外溢。'},
    'keySignals': [s for s in [
        ({'title':f'OVX {f2(ovx)} vs VIX {f2(vix)} 剪刀差 {ovx_vix_gap}pt','meaning':'油股波动率极端分化, 历史上多以油价回落或 VIX 补涨收敛。','direction':('bearish' if (ovx_vix_gap or 0) > TV('vol_ovx_vix_gap') else 'mixed')} if ovx_vix_gap is not None else None),
        {'title':f'VIX {f2(vix)}, 周 {bp(tfm("vix")["w"],"pt")}','meaning':'站上20将触发波动率目标基金被动减仓, 抛压自我强化。','direction':'bearish' if (vix or 0) >= 18 else 'mixed'},
        ({'title':f'SKEW {f1(skew)} 尾部偏度','meaning':'机构对深度虚值看跌的定价, >150 说明尾部保护需求极贵。','direction':'bearish' if (skew or 0) >= TV('vol_skew_bear') else 'mixed'} if skew is not None else None),
    ] if s],
    'metrics': vol_metrics,
    'trendData': vol_trends,
    'chartData': {'labels': _dates_for('vix'),
        'series': {lb: rebase(series90(k)) for lb, k in [('VIX','vix'),('VVIX','vvix'),('MOVE','move'),('OVX','ovx')] if series90(k)}},
    'termStructure': {'labels':[lb for lb, _ in ts_points],'values':[round(v,1) for _, v in ts_points],'state':ts_state},
    'crossAsset': {'labels':[r[0] for r in ca_rows],'current':[round(r[1],1) for r in ca_rows],
        'pctRank30d':[r[2] for r in ca_rows],'normal':[r[3] for r in ca_rows],'stress':[r[4] for r in ca_rows],
        'note':(f'OVX-VIX剪刀差 {ovx_vix_gap}pt' if ovx_vix_gap is not None else '跨资产波动率分化追踪') + (f' · 压力区: {",".join(stress_assets)}' if stress_assets else ' · 无资产进入压力区')},
    'regimeTable': [
        r for r in [
            {'indicator':'VIX 股票','value':f2(vix),'current':('压力区' if (vix or 0)>=25 else ('警戒' if (vix or 0)>=20 else ('中性' if (vix or 0)>=15 else '低位'))),'range':'<15 低 / 15-20 中 / 20+ 警戒','note':'系统性风险确认线=20'},
            ({'indicator':'VVIX','value':f2(vvix),'current':('偏高' if vvix>=110 else '中性'),'range':'<90 低 / 90-110 中 / 110+ 高','note':'对冲VIX本身的需求'} if vvix is not None else None),
            ({'indicator':'MOVE 债券','value':f2(move),'current':('压力区' if move>=120 else ('中性' if move>=90 else '低位')),'range':'<90 低 / 90-120 中 / 120+ 高','note':'利率波动率'} if move is not None else None),
            ({'indicator':'OVX 原油','value':f2(ovx),'current':('压力区' if ovx>=50 else ('中性' if ovx>=35 else '低位')),'range':'<35 低 / 35-50 中 / 50+ 高','note':'供应冲击定价'} if ovx is not None else None),
            ({'indicator':'GVZ 黄金','value':f2(gvz),'current':('偏高' if gvz>=25 else ('中性' if gvz>=15 else '低位')),'range':'<15 低 / 15-25 中 / 25+ 高','note':'避险需求'} if gvz is not None else None),
            ({'indicator':'SKEW','value':f1(skew),'current':('极高' if skew>=150 else ('偏高' if skew>=130 else '正常')),'range':'<130 低 / 130-150 中 / 150+ 高','note':'尾部保护定价'} if skew is not None else None),
        ] if r],
    # ===== 波动率 → 资产传导机制 (2026-08-17) =====
    'transmissionMap': {
        'hub': '波动率水平 + 期限结构 + 跨资产压力区 — 市场恐慌与流动性状况的温度计',
        'channels': [
            {'key': 'delever', 'label': '通道A · 去杠杆', 'color': '#a32d2d',
             'desc': 'VIX 飙升 → 目标波动率基金/风控砍仓 → 抛售加剧'},
            {'key': 'hedge', 'label': '通道B · 对冲需求', 'color': '#185FA5',
             'desc': 'VIX 高 → 看跌保护成本↑ → 保险资金流向'},
            {'key': 'regime', 'label': '通道C · 风险偏好', 'color': '#0F6E56',
             'desc': '波动率持续高位 → 风险偏好收缩 → 资金回流避险'},
        ],
        'indicators': [
            {
                'tag': 'VIX', 'name': 'VIX (股票波动率)', 'freq': '实时',
                'channel': 'delever', 'primary': '系统性风险确认',
                'impact': [
                    {'asset': '股市', 'dir': 'down', 'when': '>20', 'why': '目标波动率基金触发砍仓'},
                    {'asset': '高 beta', 'dir': 'down', 'when': '>20', 'why': '最先被抛售'},
                    {'asset': '国债', 'dir': 'up', 'when': '飙升', 'why': '避险资金流入'},
                    {'asset': '黄金', 'dir': 'up', 'when': '飙升', 'why': '避险+波动率溢价'},
                ],
                'longTerm': 'VIX 站上 20 = 系统性风险确认 (目标波动率基金阈值); >30 = 危机模式 (2018/2020 式流动性事件)',
                'current': f'VIX {f2(vix) if vix is not None else "—"}' + (f' ({("压力区" if vix>=25 else ("警戒" if vix>=20 else "中性"))})' if vix is not None else ''),
            },
            {
                'tag': 'Term', 'name': '期限结构 (9D/1M/3M)', 'freq': '实时',
                'channel': 'hedge', 'primary': '近端恐慌',
                'impact': [
                    {'asset': '近月期权', 'dir': 'up', 'when': '倒挂', 'why': '近端恐慌定价'},
                    {'asset': '股市', 'dir': 'down', 'when': '倒挂', 'why': '短期抛压集中'},
                    {'asset': 'VIX期货', 'dir': 'up', 'when': '倒挂', 'why': '远月贴水=危机预期'},
                ],
                'longTerm': 'Contango (远月>近月) = 平静; 倒挂 (近月>远月) = 极端压力 (2020.3 曾现), 往往接近局部底部',
                'current': f'{ts_state} ({", ".join(f"{lb} {v:.1f}" for lb, v in ts_points)})',
            },
            {
                'tag': 'VVIX', 'name': 'VVIX (波动率的波动率)', 'freq': '实时',
                'channel': 'hedge', 'primary': '对冲恐慌',
                'impact': [
                    {'asset': 'VIX期权', 'dir': 'up', 'when': '>110', 'why': '对冲VIX需求↑'},
                    {'asset': '波动率策略', 'dir': 'down', 'when': '>110', 'why': '卖波动策略亏损↑'},
                ],
                'longTerm': 'VVIX 高 = 市场对"波动率本身"的恐慌 (极端事件预期); 常用于判断 VIX 是否见顶',
                'current': f'VVIX {f2(vvix) if vvix is not None else "—"}' + (f' ({("偏高" if vvix>=110 else "中性")})' if vvix is not None else ''),
            },
            {
                'tag': 'MOVE', 'name': 'MOVE (债券波动率)', 'freq': '实时',
                'channel': 'regime', 'primary': '利率波动',
                'impact': [
                    {'asset': '长债', 'dir': 'down', 'when': '>120', 'why': '利率路径不确定→久期风险溢价↑'},
                    {'asset': '抵押贷款', 'dir': 'down', 'when': '>120', 'why': '凸性对冲抛售'},
                    {'asset': '银行', 'dir': 'down', 'when': '>120', 'why': '利率风险头寸波动↑'},
                ],
                'longTerm': 'MOVE 高 = 债券市场流动性承压 (美债拍卖需求/做市商库存); 常与 VIX 背离 (股债波动率分化)',
                'current': f'MOVE {f2(move) if move is not None else "—"}' + (f' ({("压力区" if move>=120 else "中性")})' if move is not None else ''),
            },
            {
                'tag': 'OVX', 'name': 'OVX (原油波动率)', 'freq': '实时',
                'channel': 'regime', 'primary': '供应冲击',
                'impact': [
                    {'asset': '油价', 'dir': 'down', 'when': '>50', 'why': '高波动→投机资金撤离'},
                    {'asset': '能源股', 'dir': 'down', 'when': '>50', 'why': '盈利不确定性↑'},
                    {'asset': '通胀预期', 'dir': 'up', 'when': '>50', 'why': '供应中断担忧'},
                ],
                'longTerm': 'OVX 高 = 地缘/供应冲击定价 (霍尔木兹/美伊); OVX-VIX 剪刀差是通胀预期传导的先行指标',
                'current': f'OVX {f2(ovx) if ovx is not None else "—"}' + (f' ({("压力区" if ovx>=50 else "中性")})' if ovx is not None else '') + (f' · OVX-VIX {ovx_vix_gap}pt' if ovx_vix_gap is not None else ''),
            },
        ],
    },
    'analystView': {
        'risk-off': f'系统性风险信号浮现: 压力集中在 {(",".join(stress_assets) if stress_assets else "无")}, VIX {f2(vix)}' + (f' 已突破20确认线' if vix and vix>=20 else (f' 距20确认线 {20-vix:.1f}pt' if vix else '')) + f'; 期限结构 {ts_state}——近月高于远月是即时风险定价。' + (f'SKEW {f1(skew)} 显示机构尾部保护需求真实存在。' if skew else '') + '若剪刀差收敛以 VIX 补涨完成, 买入 VIX 看涨价差是对冲选项。',
        'risk-on': f'波动率平静: 无资产进入压力区 (VIX {f2(vix)})' + (f', 距20确认线 {20-vix:.1f}pt' if vix else '') + f'; 期限结构 {ts_state}。' + (f'SKEW {f1(skew)} 中性, 尾部保护需求低。' if skew else '') + '系统性风险未定价, 风险资产 beta 可适度承担。',
        'mixed': f'波动率分化: 压力集中在 {(",".join(stress_assets) if stress_assets else "无——全曲线平静")}; VIX {f2(vix)}' + (f' 距20确认线 {20-vix:.1f}pt' if vix else '') + f'; 期限结构 {ts_state}——近月高于远月才是即时风险定价。' + (f'SKEW {f1(skew)} 说明机构在买尾部保护, 表面平静下对冲需求真实存在。' if skew else '') + '策略: 若剪刀差收敛以 VIX 补涨完成, 买入 VIX 看涨价差是风险回报比好的对冲。',
    }[_vol_signal],
    'whatToWatch': [
        {'trigger':'VIX 收盘站上 <span class="watch-threshold">20</span>','implication':'波动率目标基金强制减仓, 抛压自我强化','status':(f'距离 {20-vix:.1f}' if vix else '—')},
        {'trigger':'VIX期限结构转为 <span class="watch-threshold">倒挂</span>','implication':'近月高于远月=即时风险定价','status':f'当前{ts_state}'},
        {'trigger':'OVX 突破 <span class="watch-threshold">50</span>','implication':'油价波动失控, 传导至所有资产保证金','status':(f'距离 {max(0,50-ovx):.0f}' if ovx else '—')},
    ],
    'chartNotes': {
        'volNote': '四条曲线累计涨跌(起点=0%) · 形状真实, 便于比较相对变化',
        'tsNote': f'VIX期限结构: {ts_state} · 9D/1M/3M 真实读数',
        'dashNote': (f'压力区: {",".join(stress_assets)}' if stress_assets else '无资产进入压力区') + ' —— 冲击源头定位',
        'trendNote': f'VIX周Δ{bp(tfm("vix")["w"],"pt")}' + (f' · OVX月Δ{f1(tfm("ovx")["m"])}pt' if ovx and tfm("ovx")["m"] is not None else '') + (f' · SKEW {f1(skew)}' if skew else ''),
    },
}

print('[gen_datajs] volatility section OK', file=sys.stderr, flush=True)

# ====== 衰退信号仪表盘 (Phase 2) ======
print('[gen_datajs] generating recession section...', file=sys.stderr, flush=True)
def _recession_signal(label, value, threshold, triggered, meaning, color='red'):
    """红绿灯面板每一行; status: triggered / warning / safe / unknown"""
    if value is None:
        status = 'unknown'
    elif triggered:
        status = 'triggered'
    else:
        # 危险方向上逼近阈值 (60%~100% 区间) 但未触发 = warning
        if threshold > 0 and threshold * 0.6 <= value < threshold:
            status = 'warning'
        elif threshold < 0 and threshold < value <= threshold * 0.6:
            status = 'warning'
        else:
            status = 'safe'
    return {'label': label, 'value': round(value, 2) if isinstance(value, (int, float)) else value,
            'threshold': threshold, 'status': status, 'meaning': meaning, 'color': color}

_recession_signals = []
# 10Y-2Y 利差 (转负=衰退信号)
_spread_10_2_val = round((val('dgs10') - val('dgs2')) * 100, 1) if val('dgs10') and val('dgs2') else None
_recession_signals.append(_recession_signal('10Y-2Y 利差', _spread_10_2_val, 0, _spread_10_2_val is not None and _spread_10_2_val < 0,
    '转负领先衰退12-18个月。当前' + (f'{_spread_10_2_val:+.0f}bp' if _spread_10_2_val else '—'), 'red'))

# 3M-10Y 利差 (更可靠衰退指标)
_recession_signals.append(_recession_signal('3M-10Y 利差', _t10y3m_val, 0,
    _t10y3m_val is not None and _t10y3m_val < 0,
    'Fed研究认为比10Y-2Y更可靠，领先10-14个月。当前' + (f'{_t10y3m_val:+.0f}bp' if _t10y3m_val else '—'), 'red'))

# Sahm Rule
_recession_signals.append(_recession_signal('Sahm Rule', _sahm['value'], 0.5, _sahm['triggered'],
    '失业率3M均值-12M低点。触发后历史100%对应衰退。' + (f'当前 {_sahm["value"]}' if _sahm['value'] else '—'), 'red'))

# 纽约联储衰退概率
_recession_signals.append(_recession_signal('衰退概率(纽约联储)', _recession_p, TV('nyfed_recession_p'),
    _recession_p is not None and _recession_p > TV('nyfed_recession_p'),
    '基于3M-10Y利差的12月前瞻衰退概率。>40%为预警。' + (f'当前 {_recession_p}%' if _recession_p else '—'), 'orange'))

# 初请失业金4周均值 (已前置计算)
_recession_signals.append(_recession_signal('初请失业金(4周均)', round(_claims_4wk / 1000, 0) if _claims_4wk else None, TV('initial_claims'),
    _claims_4wk is not None and _claims_4wk > TV('initial_claims') * 1000,
    '突破325K确认就业恶化。当前' + (f'{_claims_4wk/1000:.0f}K' if _claims_4wk else '—'), 'orange'))

# STLFSI 金融压力
_stlfsi_stressed = v_stlfsi is not None and v_stlfsi > 0
_recession_signals.append(_recession_signal('圣路易斯金融压力', v_stlfsi, 0,
    _stlfsi_stressed, '>0 = 高于均值压力。' + (f' {v_stlfsi:+.2f}' if v_stlfsi is not None else '—'), 'orange'))

# 计算综合衰退风险评分
_triggered_count = sum(1 for s in _recession_signals if s['status'] == 'triggered')
_warning_count = sum(1 for s in _recession_signals if s['status'] == 'warning')
_known_count = sum(1 for s in _recession_signals if s['status'] != 'unknown')
_recession_score = round((_triggered_count * 3 + _warning_count) / max(_known_count * 3, 1) * 100)
_recession_level = '高风险' if _recession_score >= TV('recession_high') else ('中风险' if _recession_score >= TV('recession_mid') else '低风险')

# 叙事中的就业数值一律取 ER 最新公布, 不再写死某月数字 (2026-12 前此处为 7 月的 -23K / 199K)
_nfp_er = _ER_BY_TAG.get('NFP') or {}
_nfp_act_s = _nfp_er.get('actualStr') or '—'
_nfp_con_s = _nfp_er.get('consensusStr') or '—'
_nfp_verdict = _nfp_er.get('verdict')
_nfp_warn = ('低于一致预期，是边际警示' if _nfp_verdict == 'miss'
             else ('符合一致预期' if _nfp_verdict == 'inline'
                   else ('好于一致预期' if _nfp_verdict == 'beat' else '一致预期暂缺')))

DATA['recession'] = {
    'regime': {'label': f'衰退风险: {_recession_level}','signal': 'bearish' if _recession_score >= TV('recession_bear') else ('mixed' if _recession_score >= TV('recession_signal_mid') else 'bullish'),'confidence':'数据驱动',
        'description': f'6项先行指标聚合: 触发信号 {_triggered_count} 项, 预警 {_warning_count} 项。综合评分 {_recession_score}/100 ({_recession_level})。周期指标（利率利差）+ 就业即时指标（Sahm/初请/失业率）+ 前瞻指标（衰退概率/金融压力）三维交叉验证。'},
    'signals': _recession_signals,
    'score': _recession_score, 'level': _recession_level,
    'cyclePosition': '扩张后期' if _recession_score >= TV('recession_late') else ('放缓期' if _recession_score >= TV('recession_slow') else '扩张期'),
    'analystView': ('衰退仪表盘 6 项独立信号交叉验证, 综合评分 ' + f'{_recession_score}/100 ({_recession_level})。当前: '
        + f'触发 {_triggered_count} 项 / 预警 {_warning_count} 项 (10Y-2Y {_spread_10_2_val:+.0f}bp, Sahm {_sahm["value"]}, 初请4周均 {_claims_4wk/1000:.0f}K, NYFed 衰退概率 {f1(_recession_p)}%)。'
        + '分析框架: ① 利率信号 (10Y-2Y / 3M-10Y) 是领先约 12 个月的"收益率曲线"指标, 当前未倒挂 = 扩张延续; '
        + f'② 就业即时指标 (Sahm / 初请 / 失业率) 是"确认器"——Sahm 未触发、初请 {_claims_4wk/1000:.0f}K 低位 = 就业未恶化; '
        + f'③ 前瞻指标 (NYFed 概率 / 金融压力) 提供边际方向。当前组合属"增长放缓但不衰退"的扩张后期: 最新非农 {_nfp_act_s} (一致预期 {_nfp_con_s})，{_nfp_warn}；但须失业率月变持续 >0.1pt + 初请上穿 325K 才确认拐点。'
        + '资产含义: 此阶段权益通常仍可持有但降低 beta, 利率下行初期利于长久期债券, 黄金在央行购金托底 + 实际利率见顶假设下具配置价值; 若触发信号 ≥3 项, 应转向防御 (现金/短债/高质量)。'),
    'whatToWatch': [
        {'trigger':'Sahm Rule 触发 <span class="watch-threshold">>0.5</span>','implication':'历史上100%对应衰退, 美联储将快速转向','status': f'当前 {_sahm["value"]}' if _sahm['value'] else '—'},
        {'trigger':'3M-10Y 利差再次 <span class="watch-threshold">转负</span>','implication':'Fed研究的最可靠衰退先行指标','status': f'当前 {_t10y3m_val:+.0f}bp' if _t10y3m_val else '—'},
        {'trigger':'初请突破 <span class="watch-threshold">325K</span>','implication':'就业恶化确认, 消费-收入-就业负反馈启动','status': f'当前 {_claims_4wk/1000:.0f}K' if _claims_4wk else '—'},
    ]
}

print('[gen_datajs] recession section OK', file=sys.stderr, flush=True)

# ====== 全局风险评分 (Phase 4) ======
print('[gen_datajs] generating riskScore section...', file=sys.stderr, flush=True)
# 聚合7板块信号: 利率/美联储/流动性/经济/信用/波动率/衰退
def _risk_factor(score_val, weight, label, status):
    """单个风险因子"""
    color = '#e63946' if status == 'bearish' else ('#f59e0b' if status == 'mixed' else '#2a9d8f')
    return {'label': label, 'score': round(score_val, 1), 'weight': weight, 'status': status, 'color': color}

_risk_factors = []
# ==== 评分基线与各板块优化后的 regime 联动 (2026-08-12) ====
_RR = {'risk-off': 70, 'mixed': 45, 'risk-on': 25}   # signal → 风险分

# 1. 利率环境: 用 rates regime (曲线形态+10Y 分位+方向), 叠加 10Y 历史分位修正
_rate_risk = _RR.get(_rates_signal, 50)
if _r_10y_pct is not None:
    _rate_risk += (_r_10y_pct - 50) * 0.3   # 10Y 分位高 → 风险更高
_rate_risk = max(0, min(100, round(_rate_risk)))
_rate_status = 'bearish' if _rate_risk >= TV('risk_high') else ('mixed' if _rate_risk >= TV('risk_mid') else 'bullish')
_risk_factors.append(_risk_factor(_rate_risk, 14, '利率环境', _rate_status))

# 2. 流动性压力: LPI 评分 (liquidity 板块已数据驱动合成)
_lpi = DATA.get('liquidity', {}).get('lpi', {})
_lpi_score = _lpi.get('score', 5) * 10
_lpi_status = 'bearish' if _lpi_score >= TV('risk_high') else ('mixed' if _lpi_score >= TV('risk_mid') else 'bullish')
_risk_factors.append(_risk_factor(_lpi_score, 14, '流动性压力', _lpi_status))

# 3. 信用市场: 用 credit regime (HY/CCC 分位 + NFCI + 走阔方向), 叠加 CCC 分位修正
_credit_risk = _RR.get(_cr_signal, 50)
if _cr_ccc_pct is not None:
    _credit_risk += (_cr_ccc_pct - 50) * 0.3
_credit_risk = max(0, min(100, round(_credit_risk)))
_credit_status = 'bearish' if _credit_risk >= TV('risk_high') else ('mixed' if _credit_risk >= TV('risk_mid') else 'bullish')
_risk_factors.append(_risk_factor(_credit_risk, 12, '信用市场', _credit_status))

# 4. 波动率风险: 用 volatility 评分 (_vol_score -4..+3 → 0-100)
_vix_risk = max(0, min(100, round(50 - (_vol_score or 0) * 12)))
_vix_status = 'bearish' if _vix_risk >= TV('vol_risk_high') else ('mixed' if _vix_risk >= TV('vol_risk_mid') else 'bullish')
_risk_factors.append(_risk_factor(_vix_risk, 11, '波动率风险', _vix_status))

# 5. 经济基本面: 用 economy regime 三块评分 (劳动力+通胀+增长)
_eS = _econ_regime.get('scores', {})
_econ_risk = round((100 - _eS.get('labor', 50)) * 0.35 + _eS.get('inflation', 50) * 0.35 + (100 - _eS.get('growth', 50)) * 0.30)
_econ_risk = max(0, min(100, _econ_risk))
_econ_status = 'bearish' if _econ_risk >= TV('risk_high') else ('mixed' if _econ_risk >= TV('risk_mid') else 'bullish')
_risk_factors.append(_risk_factor(_econ_risk, 13, '经济基本面', _econ_status))

# 6. 政策路径: 用 fed regime (隐含降/加息次数), 加息定价越多风险越高
_fed_risk = _RR.get(_fed_signal, 50) + (_fed_hikes or 0) * 10
_fed_risk = max(0, min(100, _fed_risk))
_fed_status = 'bearish' if _fed_risk >= TV('risk_high') else ('mixed' if _fed_risk >= TV('risk_mid') else 'bullish')
_risk_factors.append(_risk_factor(_fed_risk, 9, '政策路径', _fed_status))

# 7. 跨资产信号: 股债相关 + OVX-VIX 剪刀差 + 压力资产数
_asset_risk = 35 if (spx_tlt_corr and spx_tlt_corr > 0) else 22
if ovx_vix_gap is not None and ovx_vix_gap > TV('vol_ovx_vix_gap'):
    _asset_risk += 20   # 油股波动率极端分化
if _n_stress >= 2:
    _asset_risk += 20   # 多资产进入压力区
_asset_risk = max(0, min(100, _asset_risk))
_asset_status = 'bearish' if _asset_risk >= TV('risk_high') else ('mixed' if _asset_risk >= TV('risk_mid') else 'bullish')
_risk_factors.append(_risk_factor(_asset_risk, 6, '跨资产信号', _asset_status))

# 8. 衰退风险: 衰退概率评分 (保留, 已含 10Y-2Y/Sahm/初请/金融压力)
_rec_risk = _recession_score * 0.7
_rec_status = 'bearish' if _rec_risk >= TV('recession_bear') else ('mixed' if _rec_risk >= TV('recession_signal_mid') else 'bullish')
_risk_factors.append(_risk_factor(_rec_risk, 13, '衰退风险', _rec_status))

# 9. 结构广度: 市场内部结构 (新高新低/MA50广度/质量多空) —— 「市场结构领先指数」在评分上的落点
_struct_risk = (100.0 - _BREADTH['score']) if _BREADTH.get('score') is not None else _asset_risk
_struct_status = 'bearish' if _struct_risk >= TV('risk_high') else ('mixed' if _struct_risk >= TV('risk_mid') else 'bullish')
_risk_factors.append(_risk_factor(_struct_risk, 8, '结构广度', _struct_status))

# ---- 领先链 → 评分加权: 信用链 / 结构链 先于指数恶化时, riskScore 提前抬升 ----
if ST and _INDEX_STRESS is not None:
    _LEAD = ST.lead_lag(_credit_risk, _struct_risk, _INDEX_STRESS)
else:
    _LEAD = {'ok': False, 'state': 'unknown', 'label': '数据不足', 'premium': 0.0, 'tilt': 0.0,
             'gap': None, 'credit_stress': None, 'structure_stress': None, 'index_stress': None,
             'note': '指数或广度序列不足, 未计算领先缺口', 'enabled': False}

# 加权综合
_total_weight = sum(f['weight'] for f in _risk_factors)
_base_score = sum(f['score'] * f['weight'] for f in _risk_factors) / _total_weight
# 领先溢价: 回测未通过前 LEAD_PREMIUM_ENABLED=False —— 只展示, 不进总分
_applied_premium = float(_LEAD.get('premium') or 0.0) if _LEAD.get('enabled') else 0.0
_total_score = round(max(0, min(100, _base_score + _applied_premium)))
_risk_level = '高风险' if _total_score >= TV('total_risk_high') else ('中等风险' if _total_score >= TV('total_risk_mid') else '低风险')
_risk_color = '#e63946' if _total_score >= TV('total_risk_high') else ('#f59e0b' if _total_score >= TV('total_risk_mid') else '#2a9d8f')

_lead_desc = ''
if _LEAD.get('ok'):
    _lead_desc = (f' 领先链({_LEAD["label"]}): 信用 {_LEAD["credit_stress"]:.0f} / 结构 {_LEAD["structure_stress"]:.0f} / '
                  f'指数 {_LEAD["index_stress"]:.0f}, 领先缺口 {_LEAD["gap"]:.0f} 分, 建议溢价 +{_LEAD["premium"]:.1f} 分'
                  f'（{"已计入总分" if _applied_premium else "回测未通过 · 仅展示不计入"}）。')

DATA['riskScore'] = {
    'score': _total_score, 'baseScore': round(_base_score, 1), 'premium': _applied_premium,
    'level': _risk_level, 'color': _risk_color,
    'leadLag': _LEAD,
    'description': (f'9板块加权聚合风险评分 {_total_score}/100 ({_risk_level})。权重: 利率14% + 流动性14% + 衰退13% + '
                    f'经济13% + 信用12% + 波动率11% + 政策路径9% + 结构广度8% + 跨资产6%。') + _lead_desc,
    'factors': _risk_factors,
    'summary': f'当前宏观风险画像: {"利率+衰退主导" if _rate_risk > 50 or _rec_risk > 40 else ("流动性为主的结构性压力" if _lpi_score > 50 else "风险可控, 关注边际变化")}。核心风险点: ' + 
        (', '.join(f['label'] for f in _risk_factors if f['score'] >= 50) or '无单一板块超警戒线') + '。',
}

print('[gen_datajs] riskScore section OK', file=sys.stderr, flush=True)

# ====== 板块关键信号 · 转向警示注入 (2026-08-12) ======
# 目标: 关键信号不只做状态描述, 而是捕捉"重大变化/转向"——阈值突破、方向反转、极端分位、
# 意外数据等, 前置为 ⚠ 警示信号, 起到预警作用。
def _sig_alert(title, meaning, direction, level=1):
    """构造转向警示信号 (level 1=警示 2=强警示)"""
    return {'title': title, 'meaning': meaning, 'direction': direction,
            'alert': True, 'alertText': meaning, 'alertLevel': level}

def _prepend_section_alerts():
    A = {'rates': [], 'fed': [], 'liquidity': [], 'credit': [], 'volatility': [],
         'economy': [], 'recession': []}
    def _rev(h6, m):
        """由降转升 (半年下行, 最近上行)"""
        return h6 is not None and m is not None and h6 < 0 and m > 0
    def _rev_dn(h6, m):
        """由升转降 (半年上行, 最近下行)"""
        return h6 is not None and m is not None and h6 > 0 and m < 0

    # ---- 利率: 长端趋势反转 / 极端分位 / 曲线形态切换 ----
    _t10_w = tfm('dgs10').get('w') or 0
    _t10_h6 = tfm('dgs10').get('h6') or 0
    _t10_m = tfm('dgs10').get('m') or 0
    if _rev(_t10_h6, _t10_m):
        A['rates'].append(_sig_alert('⚠ 长端利率转向上行', f'10Y 半年 {_t10_h6*100:+.0f}bp 下行后月内转升 ({_t10_m*100:+.0f}bp), 利率趋势反转', 'bearish', 2))
    elif _rev_dn(_t10_h6, _t10_m):
        A['rates'].append(_sig_alert('⚠ 长端利率转向下行', f'10Y 半年 {_t10_h6*100:+.0f}bp 上行后月内转降 ({_t10_m*100:+.0f}bp), 利率趋势反转', 'bullish', 2))
    if _r_10y_pct is not None and _r_10y_pct > 85 and _t10_w > 0:
        A['rates'].append(_sig_alert('⚠ 10Y 极端高分位', f'10Y 历史分位 {_r_10y_pct}%, 周 {_t10_w*100:+.0f}bp 仍在上行, 长端估值压力极值', 'bearish', 2))
    if _r_tips_m > 0.1:
        A['rates'].append(_sig_alert('⚠ 实际利率回升', f'10Y TIPS 月内 +{_r_tips_m*100:.0f}bp, 实际折现率上行压制估值', 'bearish', 1))

    # ---- 美联储: 政策路径转向 / QT 加速 ----
    if _fed_cuts >= 1 or _fed_hikes >= 1:
        A['fed'].append(_sig_alert('⚠ 市场定价政策转向', f'短端曲线隐含未来12个月 {_fed_cuts} 次降息 / {_fed_hikes} 次加息, 政策路径重新定价', 'bearish' if _fed_hikes >= _fed_cuts else 'bullish', 1))
    _wl_w = tfm('walcl').get('w') or 0
    if _wl_w < -20:
        A['fed'].append(_sig_alert('⚠ QT 加速', f'WALCL 周 {comma(abs(_wl_w)/1000,1)}$B 缩减, 缩表速度加快', 'bearish', 1))

    # ---- 流动性: 净流动性转向 / 融资紧张 ----
    _nl_h6 = tfm('netliq').get('h6') if tfm('netliq').get('h6') is not None else None
    _nl_m2 = _nl_m
    if _rev_dn(_nl_h6, _nl_m2):
        A['liquidity'].append(_sig_alert('⚠ 净流动性转向收缩', '半年扩张后月内转降, 流动性环境拐点', 'bearish', 2))
    # 触发阈值 ≥ 1bp (0.01pp) — 与下方 'SOFR-IORB 连续转正(>1bp)' 信号定义一致;
    # 改用 bp() 助手保证与全站 (line 2026 等) 格式一致, 修复 ×10000 单位冗余 (2026-09-02)
    if _sofr_gap > 0.01:
        A['liquidity'].append(_sig_alert('⚠ 融资市场紧张', f'SOFR 高于 IORB {bp(_sofr_gap*100)}, 资金价格上行', 'bearish', 1))

    # ---- 信用: 利差快速走阔 / 低评级极端 ----
    if _cr_hy_w > 10:
        A['credit'].append(_sig_alert('⚠ HY 利差快速走阔', f'HY OAS 周 {_cr_hy_w:+.0f}bp, 信用风险定价加速', 'bearish', 2))
    if _cr_ccc_pct is not None and _cr_ccc_pct > 85:
        A['credit'].append(_sig_alert('⚠ CCC 极端高分位', f'CCC 利差历史分位 {_cr_ccc_pct}%, 低评级承压极值', 'bearish', 2))

    # ---- 波动率: VIX 突破 / 期限结构倒挂 / 压力扩散 ----
    if _vix_v >= TV('vix_confirm') and (_vix_v < 25):
        A['volatility'].append(_sig_alert('⚠ VIX 站上 20', f'VIX {_vix_v:.1f}, 波动率目标基金被动减仓触发, 抛压自我强化', 'bearish', 2))
    if _ts_back:
        A['volatility'].append(_sig_alert('⚠ VIX 期限结构倒挂', '近月 VIX 高于远月 (backwardation), 短期恐慌定价', 'bearish', 1))
    if _n_stress >= 2:
        A['volatility'].append(_sig_alert(f'⚠ 多资产进入压力区', f'{",".join(stress_assets)} 均超压力阈值, 波动率压力扩散', 'bearish', 2))

    # ---- 经济: 失业率/通胀转向 / Sahm 触发 ----
    _ur_h6 = unrate_tf.get('h6')
    _ur_m = unrate_tf.get('m')
    if _rev(_ur_h6, _ur_m):
        A['economy'].append(_sig_alert('⚠ 失业率转向回升', f'半年 {_ur_h6:+.1f}pt 下行后月内转升 ({_ur_m:+.1f}pt), 就业拐点', 'bearish', 2))
    _cpi_h6 = cpi_d6 if 'cpi_d6' in dir() else None
    if _rev(_cpi_h6, cpi_d1):
        A['economy'].append(_sig_alert('⚠ 通胀转向回升', f'CPI 半年下行后月环比转升 ({cpi_d1:+.1f}pt), 通胀拐点', 'bearish', 2))
    if _sahm.get('triggered'):
        A['economy'].append(_sig_alert('⚠ Sahm 规则触发', f'Sahm Rule = {_sahm["value"]}, 历史上 100% 对应衰退', 'bearish', 2))
    if payems_mom is not None and payems_mom < 0:
        A['economy'].append(_sig_alert('⚠ 非农转负', f'非农月增 {payems_mom:+.0f}K, 就业收缩信号', 'bearish', 1))

    # ---- 衰退: 触发信号数 ----
    if _triggered_count >= 2:
        A['recession'].append(_sig_alert(f'⚠ 衰退信号 {_triggered_count} 项触发', f'{_triggered_count} 项独立信号已触发 (+{_warning_count} 项预警), 衰退概率模型当前 {f1(_recession_p)}%', 'bearish', 2))
    elif _warning_count >= 3:
        A['recession'].append(_sig_alert(f'⚠ 衰退预警 {_warning_count} 项', f'{_warning_count} 项信号进入预警区, 距离触发仅一步', 'bearish', 1))

    for _sec, _alerts in A.items():
        if DATA.get(_sec) and DATA[_sec].get('keySignals') and _alerts:
            DATA[_sec]['keySignals'] = _alerts + DATA[_sec]['keySignals']

_prepend_section_alerts()

# ====== 交易机会雷达 (Trade Opportunity Radar) ======
# 目标: 把宏观观测转化为可交易信号——扫描 5 类预期差 (政策路径/数据surprise/regime-价格背离/分位极端/传导断裂),
# 再由规则引擎输出全品类资产映射候选。纯规则, 数据全部来自上面各板块已计算的 regime/评分。
# v4 方法论升级: 双层信息隔离 (Tier A 价格隐含 vs Tier B 基本面判断) + 独立性审计 + 决策漏斗 + 证伪监控
print('[gen_datajs] generating tradeRadar section...', file=sys.stderr, flush=True)

# ---- Tier A 辅助: 滚动相关 / 实现波动 ----
def _aligned_series(m1, m2):
    common = sorted(set(m1) & set(m2))
    return [m1[d] for d in common], [m2[d] for d in common]

def _rolling_corr(key_a, mode_a, key_b, mode_b, win=60):
    """两序列的滚动相关 (win 日)。mode: 'ret'=日度收益 (价格序列), 'chg'=日度变化 (水平型序列)"""
    ma = daily_ret_map(key_a, win) if mode_a == 'ret' else _chg_map(key_a, win)
    mb = daily_ret_map(key_b, win) if mode_b == 'ret' else _chg_map(key_b, win)
    x, y = _aligned_series(ma, mb)
    if len(x) < 20:
        return None
    return corr_pair(x, y)

def _realized_vol(key, win=10):
    """SPX 等价格序列的近期实现波动 (年化%), 用于与 VIX 隐含波动对比。"""
    rets = list(daily_ret_map(key, win).values())
    if len(rets) < 5:
        return None
    m = sum(rets) / len(rets)
    sd = (sum((r - m) ** 2 for r in rets) / len(rets)) ** 0.5
    return round(sd * (252 ** 0.5) * 100, 1)

def _build_price_implied():
    """Tier A 价格隐含信号: 市场用真金白银表达的观点 (独立于基本面判断)。"""
    out = {}
    # ① 金-实际利率 60 日滚动相关: 负=经典锚定; 接近0/转正=脱钩 (黄金定价模式)
    out['goldRealCorr'] = _rolling_corr('gold', 'ret', 'tips10', 'chg', 60)
    # ② 股-债 60 日滚动相关: 负=增长驱动/避险模式(股涨债跌); 正=贴现率冲击(股债同跌)
    out['stockBondCorr'] = _rolling_corr('spx', 'ret', 'tlt', 'ret', 60)
    # ③ 金-美元 60 日滚动相关: 负=传统负相关; 脱钩=相关转正/接近0
    out['goldUsdCorr'] = _rolling_corr('gold', 'ret', 'dxy', 'ret', 60)
    # ④ 隐含-实现波动差: VIX (隐含, 年化) vs SPX 10 日实现波动 (年化); 正大=波动率溢价高估
    _rv = _realized_vol('spx', 10)
    out['realizedVol'] = _rv
    if _rv is not None and vix is not None:
        out['vixImplRealGap'] = round(vix - _rv, 1)
    else:
        out['vixImplRealGap'] = None
    # ⑤ 10Y-2Y 斜率 (曲线形态, 价格结构)
    out['curveSlope'] = spread_10_2
    return out

def _build_catalyst_calendar(gaps):
    """催化剂日历: 未来关键数据/FOMC → 收敛或扩大哪个预期差。
    每个事件的 affect 说明双向触发条件 (数据方向决定收敛/扩大)。
    数据事件: 标签月份/日期从 release_info 动态推导 (跟随最新数据周期), 已发布的过期事件自动剔除。"""
    gap_by_id = {g.get('id'): g for g in gaps}
    cal = []

    def _rel(tag, name, gid, affect, importance='high', src_tag=None):
        """src_tag: 实际用于推算发布日的 tag (如 SuperCore 与 PCE 同日发布 → src_tag='PCE')"""
        ri = release_info(src_tag or tag)
        if ri and ri.get('next') and ri['next'] >= GEN_DATE:
            _pd = _add_months(_iso(ri['next']), -1)     # 下次发布的数据周期 = 发布日 - 1 个月 (月度)
            cal.append({'date': ri['next'], 'event': f'美国 {_pd.month} 月{name}', 'importance': importance,
                        'gapId': gid, 'gapTitle': gap_by_id.get(gid, {}).get('title', ''),
                        'effect': affect})

    # 通胀/政策类 (核心 CPI / PCE / 超级核心; SuperCore 跟随 PCE 同批发布)
    _rel('Core', '核心 CPI', 'policy_gap',
         '核心 CPI 环比 <0.2% → 收敛(加息定价压缩, 利多短端); >0.3% → 扩大(加息尾部定价升温)')
    _rel('CPI', 'CPI', 'infl_surprise',
         'CPI 连续低于预期 → 收敛(通胀降温确认); 高于预期 → 扩大(粘性回归)')
    _rel('SuperCore', 'PCE(含超级核心)', 'policy_gap',
         '超级核心同比 <3.5% → 收敛; >4% → 扩大(服务通胀顽固)', src_tag='PCE')
    # 就业类
    _rel('NFP', '非农就业', 'jobs_surprise',
         '非农再负或 <80K → 收敛(就业拐点确认, 利多短端/黄金); >180K → 扩大(噪音, 软着陆强化)')
    _rel('UNRATE', '失业率', 'jobs_surprise',
         '失业率月变 >0.1pt → 收敛(Sahm 逼近触发); 回落 → 扩大')
    # 增长类
    _rel('Retail', '零售销售', 'pct_10y',
         '零售环比 >0.5% → 扩大(增长强, 利率高位延续); <-0.3% → 收敛(消费转弱)')
    _rel('Conf', '消费者信心', 'pct_10y',
         '信心大幅走弱 → 收敛(衰退式降息预期升温)')

    # FOMC 未来会议
    for _m in EV.get('fomc', []):
        _s = _m.get('start', '')
        if _s and _s >= GEN_DATE:
            cal.append({'date': _s, 'event': _m.get('label', 'FOMC 会议'),
                        'importance': 'high', 'gapId': 'policy_gap',
                        'gapTitle': gap_by_id.get('policy_gap', {}).get('title', ''),
                        'effect': '议息结果 + 点阵图 + 发布会: 对通胀定性(暂时性 vs 持续)决定政策路径差收敛或扩大; SEP 点是关键'})
            break
    # 杰克逊霍尔
    _jh = EV.get('jackson_hole', {})
    if _jh and _jh.get('start', '') >= GEN_DATE:
        cal.append({'date': _jh['start'], 'event': 'Jackson Hole 央行年会', 'importance': 'high',
                    'gapId': 'policy_gap', 'gapTitle': gap_by_id.get('policy_gap', {}).get('title', ''),
                    'effect': 'Warsh 首次央行年会定调: 若重申"higher for longer" → 扩大; 若暗示就业权重上升 → 收敛'})

    cal.sort(key=lambda x: x['date'])
    return cal


def _build_ai_valuation_gap():
    """AI 链条估值预期差: 板块整体估值 vs 盈利增长, 挑出高估/低估候选。"""
    rows = []
    for L in AIC.get('layers', []):
        for c in L.get('companies', []):
            peg = c.get('peg'); fpe = c.get('fwdPe'); rg = c.get('revGrowth')
            if peg is None and fpe is None:
                continue
            rows.append({'name': c.get('name'), 'ticker': c.get('ticker'),
                         'layer': L.get('name', ''), 'peg': peg, 'fwdPe': fpe,
                         'revGrowth': rg, 'mc': c.get('marketCap', 0),
                         'aiExposure': c.get('aiExposure')})
    if len(rows) < 3:
        return {'summary': 'AI 链条数据不足', 'stats': {}, 'overvalued': [], 'undervalued': []}
    fpes = [r['fwdPe'] for r in rows if r['fwdPe']]
    pgs = [r['peg'] for r in rows if r['peg']]
    rgs = [r['revGrowth'] for r in rows if r['revGrowth']]
    stats = {
        'count': len(rows),
        'avgFwdPe': round(sum(fpes) / len(fpes), 1) if fpes else None,
        'medianPeg': round(sorted(pgs)[len(pgs) // 2], 2) if pgs else None,
        'medianGrowth': round(sorted(rgs)[len(rgs) // 2], 1) if rgs else None,
    }
    over, under = [], []
    for r in rows:
        if r['peg'] is not None and r['peg'] > 2.5:
            over.append(r)
        elif r['fwdPe'] is not None and r['fwdPe'] > 40 and r['revGrowth'] is not None and r['revGrowth'] < 25:
            over.append(r)
        if r['peg'] is not None and r['peg'] < 1.2 and r['revGrowth'] is not None and r['revGrowth'] > 30:
            under.append(r)
        elif r['fwdPe'] is not None and r['fwdPe'] < 22 and r['revGrowth'] is not None and r['revGrowth'] > 30:
            under.append(r)
    over.sort(key=lambda x: -(x['peg'] or x['fwdPe'] or 0))
    under.sort(key=lambda x: x['peg'] or 99)
    summary = (f'AI 链条 {stats["count"]} 家公司: 平均远期 PE {stats["avgFwdPe"]}x, PEG 中位 {stats["medianPeg"]}, '
               f'营收增速中位 {stats["medianGrowth"]}%。'
               + (f'高估候选 {len(over)} 家 / 低估候选 {len(under)} 家。' if over or under else '估值与增速基本匹配, 无明显分层。')
               + ' PEG>2.5 或"高 PE+低增速"为高估; PEG<1.2 且增速>30% 为低估。估值预期差须与产业链景气度交叉验证。')

    # ===== AI 交易机会"交易化表达" (2026-08-14) =====
    # 每笔 AI 机会 = 一个可下注的假设卡片: 底层赌注/验证点/证伪条件/因子暴露
    # 核心: AI 链条交易的底层赌注是"AI Capex 超级周期延续 vs 估值泡沫修正"的预期差,
    #       而非单纯的"PE 便宜/贵"。与宏观候选共用 6 维因子暴露 → 参与组合净暴露与独立性审计。
    ai_trades = []

    def _ai_trade(name, side, bet, verify, falsify, conf, asym_score, asym_note,
                  ev_for, ev_against, exposures, driver, asset_label=None):
        ai_trades.append({
            'asset': asset_label or name, 'side': side, 'thesis': bet,
            'bet': bet, 'verify': verify, 'falsify': falsify,
            'trigger': verify, 'confidence': conf,
            'asymmetry': {'score': asym_score, 'note': asym_note},
            'evidenceFor': ev_for, 'evidenceAgainst': ev_against,
            'exposures': exposures, 'driver': driver,
            'falsifyRules': [], 'source': 'ai_chain',
        })

    # ---- 低估候选 → 多头机会 (赌 Capex 周期延续) ----
    _und_names = {u['name'] for u in under[:6]}
    _und_layers = {u['layer'] for u in under[:6]}
    # 产业链核心多头 (芯片/基础设施/网络 低估龙头)
    _chip_und = [u for u in under if u['layer'] in ('芯片层', '基础设施层', '网络连接层')][:3]
    if _chip_und:
        _names = '、'.join(u['name'] for u in _chip_und)
        _pegs = '、'.join((str(u['peg']) if u['peg'] else '—') for u in _chip_und)
        _ai_trade(
            'AI 算力核心供应商 (芯片/基础设施)', '做多',
            f'赌 AI Capex 超级周期延续: 四大云厂 FY26 资本开支仍在扩张, 芯片/基础设施层低估龙头 ({_names}, PEG {_pegs}) 的营收增速将覆盖当前估值——买的是"算力需求持续上修"而非便宜。',
            '验证点: ①NVDA Q2 财报指引 (8月下旬) ②云厂下季度 capex 指引 ③TSM 月营收/CoWoS 产能利用率',
            '证伪: ①云厂下调 capex 指引 ②NVDA 指引 miss ③订单积压增速放缓 ④AI 应用变现不及预期(资本开支转向)',
            'high', 4, '偏凸: 上行有 Capex 上修 + 订单超预期(空间大), 下行有 AI 资本开支周期见顶(估值+盈利双杀)——但周期未见顶前下行有限',
            [f'PEG {_pegs} 增速覆盖估值', 'TSM/NVDA 订单积压创新高', '云厂 capex 仍在上修'],
            ['AI 估值整体偏高 (板块 FwdPE 32x)', '若利率上行压制长久期成长估值', 'CoreWeave 高杠杆放大周期风险'],
            {'growth': +2, 'rate': -1}, 'ai_capex_supercycle', 'AI 算力核心 (芯片/基础设施)')
    # 网络/光模块层
    _net_und = [u for u in under if u['layer'] == '网络连接层'][:2]
    if _net_und:
        _n = '、'.join(u['name'] for u in _net_und)
        _ai_trade(
            'AI 光模块/网络 (数据中心互联)', '做多',
            f'赌数据中心互联需求超线性增长: 800G/1.6T 光模块迭代 + 集群规模扩张, 网络层低估龙头 ({_n}) 受益于"算力集群越大、互联占比越高"。',
            '验证点: ①光模块龙头月度出货/订单 ②云厂数据中心集群扩容公告 ③1.6T 渗透率',
            '证伪: ①光模块价格战/毛利率下滑 ②集群建设放缓 ③技术路线切换(硅光/CPO 替代)',
            'mid', 3, '中性: 高增速 + 高景气, 但技术迭代快(CPO 威胁)与非对称性有限',
            ['800G→1.6T 迭代周期', '集群互联占比提升', '光模块龙头估值低于芯片层'],
            ['CPO/硅光技术替代风险', '云厂 capex 若收缩首先砍网络', '板块波动率大'],
            {'growth': +2, 'rate': -1}, 'ai_networking', f'AI 光模块/网络 ({_n})')

    # ---- 高估候选 → 回避/做空机会 (赌估值修正) ----
    _over_top = over[:2]
    if _over_top:
        _names = '、'.join(u['name'] for u in _over_top)
        _pegs = '、'.join(str(u['peg']) for u in _over_top if u['peg'])
        _ai_trade(
            'AI 高估值标的 (回避/做空)', '回避/做空',
            f'赌估值泡沫修正: {_names} (PEG {_pegs}) 隐含的增速预期已远超基本面能兑现的速度——买的是"预期差回归", 当盈利兑现速度跟不上估值时估值压缩。',
            '验证点: ①财报营收增速是否环比回落 ②EPS 上修是否停止 ③板块轮动(资金流向低估值)',
            '证伪: ①增速继续超预期(盈利消化估值) ②AI 需求进一步加速 ③重大产品突破(新叙事)',
            'mid', 3, '中性偏负: 做空高估值 AI 赚估值压缩, 但 AI 高景气下"贵而继续涨"是常态(动量风险大)——更适合对冲而非裸空',
            [f'PEG {_pegs} 显著高于板块中位 {stats["medianPeg"]}', '估值分位极端', '若增速放缓则戴维斯双杀'],
            ['AI 景气度仍高 (订单$1040B)', '高估值可能被新叙事消化', '做空成本高(借券费率)'],
            {'growth': -1, 'infl': +1, 'rate': +1}, 'ai_valuation_bubble', 'AI 高估值标的 (回避)')

    # HBM 存储 (周期+AI 双击)
    _hbm = [u for u in under if u['name'] in ('SK海力士', '美光', '三星电子')][:2]
    if _hbm:
        _n = '、'.join(u['name'] for u in _hbm)
        _g = '、'.join(str(u['revGrowth']) for u in _hbm if u['revGrowth'])
        _ai_trade(
            'HBM/存储 (AI 周期双击)', '做多',
            f'赌 HBM 供不应求 + 存储涨价周期: {_n} (营收增速 {_g}%) 同时受益 AI 内存带宽需求与存储周期反转, PEG<1.2 提供安全边际。',
            '验证点: ①HBM 订单/价格 (SK海力士 季度财报) ②DRAM/NAND 合约价 ③云厂 HBM 采购',
            '证伪: ①存储价格见顶回落 ②HBM 供应过剩(三星/美光扩产) ③周期下行',
            'mid', 4, '偏凸: 周期底部 + AI 需求双击, 上行空间大; 下行有周期底+低 PEG 缓冲',
            ['HBM 供不应求', '存储周期上行', 'PEG<1.2 安全边际'],
            ['存储周期波动大', '供应过剩风险', 'AI 需求不及预期'],
            {'growth': +2, 'infl': +1}, 'ai_memory_cycle', f'HBM/存储 ({_n})')

    return {'summary': summary, 'stats': stats,
            'overvalued': [{k: r[k] for k in ('name', 'ticker', 'layer', 'peg', 'fwdPe', 'revGrowth')} for r in over[:6]],
            'undervalued': [{k: r[k] for k in ('name', 'ticker', 'layer', 'peg', 'fwdPe', 'revGrowth')} for r in under[:6]],
            'trades': ai_trades}

# ====== v5 全市场交易雷达: 动态扫描 + 滚动预测台账 ======
# 设计原则: 候选每日由序列现算, 不写死资产/方向/置信度; 评分与证伪阈值均为数值;
# 所有候选进入台账, 到期后用同一批序列结算, 命中率与证伪率在前端可见。
try:
    TU = json.load(open(SCRIPT_DIR / 'trade_universe.json', encoding='utf-8'))
except Exception:
    TU = {'params': {}, 'instruments': [], 'pairs': []}
RP = TU.get('params', {})
W5 = int(RP.get('shortWindow', 5))
W21 = int(RP.get('midWindow', 21))
W63 = int(RP.get('longWindow', 63))
ZW = int(RP.get('zWindow', 90))
PW = int(RP.get('percentileWindow', 252))
MINPTS = int(RP.get('minPoints', 140))
MAXAGE = int(RP.get('maxDataAgeDays', 7))
TOPPCT = float(RP.get('momentumTopPct', 80))
BOTPCT = float(RP.get('momentumBottomPct', 20))
ZEXT = float(RP.get('zExtreme', 1.8))
VLOW = float(RP.get('volLowPct', 30))
PAIRBREAK = float(RP.get('pairCorrBreak', 0.45))
LIMIT = int(RP.get('candidateLimit', 10))
WEIGHTS = RP.get('scoreWeights', {})
_WSUM = sum(WEIGHTS.values()) or 1.0


def _radar_series(key):
    out = []
    for it in s(key):
        if isinstance(it, (list, tuple)) and len(it) >= 2:
            try:
                out.append((str(it[0]), float(it[1])))
            except (TypeError, ValueError):
                pass
    out.sort(key=lambda x: x[0])
    return out


def _radar_std(xs):
    if len(xs) < 2:
        return 0.0
    m = sum(xs) / len(xs)
    return (sum((x - m) ** 2 for x in xs) / len(xs)) ** 0.5


def _radar_fmt(v, digits=2, suffix=''):
    if v is None:
        return '—'
    try:
        return ('%.' + str(digits) + 'f%s') % (float(v), suffix)
    except (TypeError, ValueError):
        return '—'


def _radar_age(d):
    try:
        return max(0, (datetime.date.fromisoformat(GEN_DATE) - datetime.date.fromisoformat(d)).days)
    except Exception:
        return 999


def _radar_metrics(series):
    if len(series) < MINPTS:
        return None
    vals = [v for _, v in series]
    n = len(vals)
    last = vals[-1]

    def _ret(w):
        if n <= w or not vals[-w - 1]:
            return None
        return (last / vals[-w - 1] - 1) * 100

    zv = vals[-ZW:]
    zm = sum(zv) / len(zv)
    zs = _radar_std(zv)
    pv = vals[-PW:]
    daily = [(vals[i] / vals[i - 1] - 1) for i in range(n - W21, n) if vals[i - 1]]
    return {
        'last': last,
        'date': series[-1][0],
        'r5': _ret(W5),
        'r21': _ret(W21),
        'r63': _ret(W63),
        'z': (last - zm) / zs if zs > 0 else 0.0,
        'pctl': sum(1 for v in pv if v <= last) / len(pv) * 100,
        'ma5': sum(vals[-W5:]) / W5,
        'ma50': sum(vals[-50:]) / 50,
        'hi20': max(vals[-20:]),
        'hi': max(pv),
        'lo': min(pv),
        'vol': _radar_std(daily) * (252 ** 0.5) * 100,
    }


# --- 扫描宇宙 ---
_universe = []
_by_key = {}
for _it in TU.get('instruments', []):
    _key = _it.get('key', '')
    if not _key:
        continue
    _ser = _radar_series(_key)
    _m = _radar_metrics(_ser)
    _row = {'key': _key, 'name': _it.get('name', _key), 'class': _it.get('class', '其他'),
            'symbol': _it.get('symbol', ''), 'factors': _it.get('factors', {}),
            'valid': bool(_m), 'ageDays': _radar_age(_ser[-1][0]) if _ser else 999,
            'points': len(_ser), 'm': _m or {}, 'ranks': {}}
    _universe.append(_row)
    if _m:
        _by_key[_key] = _row


def _radar_rank(field):
    _vals = sorted([r['m'][field] for r in _by_key.values() if r['m'].get(field) is not None])
    if not _vals:
        return
    for _r in _by_key.values():
        _v = _r['m'].get(field)
        if _v is None:
            continue
        _lo = sum(1 for x in _vals if x < _v)
        _r['ranks'][field] = (_lo + 0.5 * sum(1 for x in _vals if x == _v)) / len(_vals) * 100


for _f in ('r21', 'r63', 'z', 'pctl', 'vol', 'r5'):
    _radar_rank(_f)

# --- 流动性闸门: 黄灯缩短到期日, 红灯停止新增候选 ---
_lp = (DATA.get('liquidity', {}).get('lpi') or {}).get('score')
_sofr_iorb = None
for _mm in DATA.get('liquidity', {}).get('metrics', []):
    if _mm.get('tag') == 'Spread':
        try:
            _sofr_iorb = float(str(_mm.get('value', '')).replace('bp', '').replace('+', ''))
        except (TypeError, ValueError):
            pass
_nfci_v = val('nfci')
_LPY = float(RP.get('liqYellowLpi', 5.5))
_LPR = float(RP.get('liqRedLpi', 8.0))
_SPY = float(RP.get('liqSpreadYellow', 1.0))
_SPR = float(RP.get('liqSpreadRed', 5.0))
if _lp is None:
    _liq_gate = 'unknown'
elif (_lp >= _LPR and (_sofr_iorb or 0) > _SPR and (_nfci_v or 0) > 0):
    _liq_gate = 'red'
elif (_lp >= _LPY and (_sofr_iorb or 0) > _SPY):
    _liq_gate = 'yellow'
else:
    _liq_gate = 'green'
_BASE_HORIZON = 10 if _liq_gate != 'yellow' else 7
_LIQ_LABEL = {'green': '绿灯 · 正常', 'yellow': '黄灯 · 缓冲变薄/融资边际确认',
              'red': '红灯 · 冻结阀', 'unknown': '数据不足'}.get(_liq_gate, '数据不足')

# --- 候选生成 ---
_raw_cands = []


def _add_candidate(row, rule, rule_label, direction, signal, trigger, stop,
                   ev_for, ev_against, asym_note=None, horizon=None, exposures=None):
    _m = row['m']
    _last = _m['last']
    _h = horizon if horizon is not None else _BASE_HORIZON
    _upside = max(0.0, _m['hi'] - _last) / max(_last, 0.01) * 100
    _downside = max(0.0, _last - _m['lo']) / max(_last, 0.01) * 100
    # 非对称评分 v2: 旧式 ratio=up/down 会在 down=0 时给 1 分、在大比值时顶格 5 分。
    # 改为 20 日 1σ 波动归一后做有界压缩: 3=上下空间对称, 1/5=极端, 分母含常数避免饱和。
    _asym_scale = max(0.5, (_m.get('vol') or 0.0) * ((20.0 / 252.0) ** 0.5))
    _up_n = _upside / _asym_scale
    _dn_n = _downside / _asym_scale
    _asym = max(1, min(5, round(3 + 2 * (_up_n - _dn_n) / (_up_n + _dn_n + 2))))
    _asym_method = ('20日波动归一 + 有界压缩 (3=对称, 1/5=极端); '
                    '旧式比值法在 downside=0 时误给 1 分, 已废除')
    _dist = (stop / _last - 1) * 100
    _dir_mult = 1 if direction == 'long' else -1
    _exp = {}
    for _f, _w in (row.get('factors') or {}).items():
        _exp[_f] = round(_w * _dir_mult, 2)
    _raw_cands.append({
        'id': rule + '_' + row['key'] + '_' + GEN_DATE.replace('-', ''),
        'key': row['key'], 'symbol': row.get('symbol', ''),
        'name': row['name'], 'class': row['class'],
        'rule': rule, 'ruleLabel': rule_label,
        'direction': direction, 'signal': signal,
        'entry': round(_last, 4), 'entryDate': _m['date'],
        'ageDays': row['ageDays'], 'points': row['points'],
        'horizonDays': _h,
        'trigger': trigger,
        'falsifyPrice': round(stop, 4),
        'falsify': '收盘越过 ' + _radar_fmt(stop, 2) + '（现价 ' + _radar_fmt(_last, 2)
                   + '，距离 ' + _radar_fmt(_dist, 2, '%') + '）→ 假设作废',
        'distancePct': round(_dist, 2),
        'asymmetry': {'score': _asym, 'method': _asym_method,
                      'note': (asym_note or ('上行空间 ' + _radar_fmt(_upside, 1, '%')
                                            + ' / 下行空间 ' + _radar_fmt(_downside, 1, '%')))
                              + ' · 评分 ' + str(_asym) + '/5 (归一尺度 ' + _radar_fmt(_asym_scale, 2) + '%)'},
        'evidenceFor': ev_for, 'evidenceAgainst': ev_against,
        'exposures': _exp,
        'upsidePct': round(_upside, 2), 'downsidePct': round(_downside, 2),
    })


if _liq_gate != 'red':
    for _r in _by_key.values():
        _m, _rk = _r['m'], _r['ranks']
        if _r['ageDays'] > MAXAGE:
            continue
        # 规则 1: 动量领跑 + 站上 50 日均线 (趋势确认)
        if _rk.get('r21', 0) >= TOPPCT and (_m.get('r21') or 0) > 0 and _m['last'] > _m['ma50']:
            _add_candidate(_r, 'momentum', '动量领跑', 'long', _rk['r21'],
                           '收盘站稳 50 日均线 ' + _radar_fmt(_m['ma50'], 2),
                           _m['ma50'],
                           ['21日收益 ' + _radar_fmt(_m['r21'], 1, '%'),
                            '横截面 ' + _radar_fmt(_rk['r21'], 0) + ' 分位',
                            '90日 z-score ' + _radar_fmt(_m['z'], 2)],
                           ['50日均线下方即失效', '数据截止 ' + _m['date']])
        # 规则 2: 动量垫底 + 极端 z + 分位低位 (反转候选)
        elif (_rk.get('r21', 100) <= BOTPCT and _m['z'] <= -ZEXT
              and _rk.get('pctl', 50) <= 15):
            _add_candidate(_r, 'reversal', '超卖反转', 'long', 100 - _rk['r21'],
                           '收盘收复 5 日均线 ' + _radar_fmt(_m['ma5'], 2),
                           _m['lo'] * 0.99,
                           ['21日收益 ' + _radar_fmt(_m['r21'], 1, '%'),
                            '90日 z-score ' + _radar_fmt(_m['z'], 2),
                            '252日分位 ' + _radar_fmt(_rk['pctl'], 0)],
                           ['趋势仍向下', '低分位可继续钝化'],
                           asym_note='低位反弹凸性: 下行受前低约束, 上行看均线修复',
                           horizon=max(5, _BASE_HORIZON - 2))
        # 规则 3: 波动压缩 + 中期正收益 (突破准备)
        elif _rk.get('vol', 50) <= VLOW and (_m.get('r63') or 0) > 0:
            _add_candidate(_r, 'compression', '波动压缩', 'long', 100 - _rk['vol'],
                           '收盘突破 20 日高点 ' + _radar_fmt(_m['hi20'], 2),
                           _m['ma50'],
                           ['实现波动 ' + _radar_fmt(_m['vol'], 1, '%') + '（低波分位 '
                            + _radar_fmt(_rk['vol'], 0) + '）',
                            '63日收益 ' + _radar_fmt(_m['r63'], 1, '%')],
                           ['压缩后方向未定', '跌破均线即失效'],
                           asym_note='方向由突破确认, 压缩本身不是信号',
                           horizon=max(5, _BASE_HORIZON - 2))

# --- 规则 4: 跨资产相关性断裂 (全市场关系扫描) ---
_pair_rows = []
for _p in TU.get('pairs', []):
    _ra, _rb = _by_key.get(_p.get('a', '')), _by_key.get(_p.get('b', ''))
    if not _ra or not _rb or not _ra['m'] or not _rb['m']:
        continue
    _da = dict(_radar_series(_ra['key']))
    _db = dict(_radar_series(_rb['key']))
    _common = sorted(set(_da) & set(_db))[-120:]
    if len(_common) < 60:
        continue
    _xa = [_da[d] for d in _common]
    _xb = [_db[d] for d in _common]
    _ra_l = [(_xa[i] / _xa[i - 1] - 1) for i in range(1, len(_xa)) if _xa[i - 1]]
    _rb_l = [(_xb[i] / _xb[i - 1] - 1) for i in range(1, len(_xb)) if _xb[i - 1]]
    _n = min(len(_ra_l), len(_rb_l))
    if _n < 40:
        continue

    def _corr(x, y):
        _mx, _my = sum(x) / len(x), sum(y) / len(y)
        _sx, _sy = _radar_std(x), _radar_std(y)
        if not _sx or not _sy:
            return None
        return sum((x[i] - _mx) * (y[i] - _my) for i in range(len(x))) / (len(x) * _sx * _sy)

    _c20 = _corr(_ra_l[-20:], _rb_l[-20:])
    _c120 = _corr(_ra_l, _rb_l)
    if _c20 is None or _c120 is None:
        continue
    _break = abs(_c20 - _c120)
    _row = {'id': _p['id'], 'label': _p.get('label', _p['id']),
            'a': _ra['name'], 'b': _rb['name'],
            'corr20': round(_c20, 3), 'corr120': round(_c120, 3),
            'break': round(_break, 3), 'triggered': _break >= PAIRBREAK and _c20 * _c120 < 0}
    _pair_rows.append(_row)
    if _row['triggered'] and _liq_gate != 'red' and _ra['ageDays'] <= MAXAGE and _rb['ageDays'] <= MAXAGE:
        _long_first = (_ra['m'].get('r21') or 0) >= (_rb['m'].get('r21') or 0)
        _win, _lose = (_ra, _rb) if _long_first else (_rb, _ra)
        _settle = [[d, _da[d] / max(_db[d], 0.01)] for d in _common[-120:]]
        _exp = {}
        for _f, _w in (_win.get('factors') or {}).items():
            _exp[_f] = round(_w, 2)
        for _f, _w in (_lose.get('factors') or {}).items():
            _exp[_f] = round(_exp.get(_f, 0) - _w, 2)
        _raw_cands.append({
            'id': 'pairbreak_' + _p['id'] + '_' + GEN_DATE.replace('-', ''),
            'key': _win['key'], 'symbol': _win.get('symbol', ''),
            'name': _win['name'] + ' 相对 ' + _lose['name'],
            'class': '跨资产相对价值', 'rule': 'pairbreak', 'ruleLabel': '相关性断裂',
            'direction': 'long', 'signal': round(_break * 100, 1),
            'entry': round(_win['m']['last'] / max(_lose['m']['last'], 0.01), 4),
            'entryDate': _win['m']['date'],
            'ageDays': max(_win['ageDays'], _lose['ageDays']), 'points': _win['points'],
            'horizonDays': _BASE_HORIZON,
            'trigger': '相关性回到原符号区间前, 相对强弱延续时持有',
            'falsifyPrice': round(_win['m']['ma50'] / max(_lose['m']['ma50'], 0.01), 4),
            'falsify': '两资产 20 日相关性回到 ' + _radar_fmt(_c120, 2) + ' 附近 → 相对价值假设作废',
            'distancePct': 0.0,
            'asymmetry': {'score': 3, 'method': '规则固定中性 (相对价值: 押相关性回归, 无单边上下行, 不参与有界压缩)',
                          'note': '相对价值: 赌相关性回归而非单边方向'},
            'evidenceFor': ['20日相关 ' + _radar_fmt(_c20, 2) + ' vs 120日 ' + _radar_fmt(_c120, 2),
                            '断裂幅度 ' + _radar_fmt(_break, 2)],
            'evidenceAgainst': ['20日窗口短, 可反复', '两只标的同时受第三因子驱动'],
            'exposures': {k: round(v, 2) for k, v in _exp.items() if v},
            'settleSeries': _settle,
            'upsidePct': 0.0, 'downsidePct': 0.0,
        })

# --- 评分: 信号强度 / 稀缺度 / 非对称 / 新鲜度 / 流动性闸门 ---
for _c in _raw_cands:
    _same = sum(1 for x in _raw_cands if x['rule'] == _c['rule'])
    _breadth = max(0.0, 100.0 - _same * 12.0)
    _fresh = max(0.0, 100.0 - _c['ageDays'] * 20.0)
    _liq_score = {'green': 100.0, 'yellow': 60.0, 'red': 20.0,
                  'unknown': 60.0}.get(_liq_gate, 60.0)
    _parts = {'signal': round(min(100.0, max(0.0, _c['signal'])), 1),
              'breadth': round(_breadth, 1),
              'asymmetry': round(_c['asymmetry']['score'] / 5 * 100, 1),
              'freshness': round(_fresh, 1), 'liquidity': _liq_score}
    _score = sum(WEIGHTS.get(k, 0) * v for k, v in _parts.items()) / _WSUM
    _c['score'] = round(_score, 1)
    _c['scoreParts'] = _parts
    _c['confidence'] = 'high' if _score >= 72 else ('mid' if _score >= 55 else 'low')
    _c['driver'] = _c['rule']
    _c['source'] = 'market_scan'
    _c['thesis'] = _c['ruleLabel'] + ': ' + '; '.join(_c['evidenceFor'][:2])
    _c['bet'] = _c['thesis']
    _c['falsifyRules'] = [{'id': _c['id'] + '_stop',
                           'desc': _c['falsify'], 'key': _c['key'],
                           'dir': 'below' if _c['direction'] == 'long' else 'above',
                           'val': _c['falsifyPrice']}]

_raw_cands.sort(key=lambda x: (-x['score'], x['key']))
_candidates = _raw_cands[:LIMIT]
_the_one = _candidates[0] if _candidates else None
_satellites = []
for _c in _candidates[1:]:
    if _the_one and _c['rule'] == _the_one['rule']:
        continue
    _satellites.append(_c)
    if len(_satellites) >= 2:
        break

# --- 预期差: 只保留跨层/价格内部可审计项 ---
_expectation_gaps = []
for _pr in _pair_rows:
    if not _pr['triggered']:
        continue
    _expectation_gaps.append({
        'id': 'pair_' + _pr['id'], 'type': 'divergence', 'title': _pr['label'] + '相关性断裂',
        'detail': '20日相关 ' + _radar_fmt(_pr['corr20'], 2) + ' vs 120日 '
                  + _radar_fmt(_pr['corr120'], 2) + ', 断裂 ' + _radar_fmt(_pr['break'], 2),
        'direction': 'neutral', 'confidence': 'high' if _pr['break'] >= PAIRBREAK * 1.5 else 'mid',
        'category': '跨资产', 'source': 'cross'})
_miss_jobs = sum(1 for r in _ER_RELEASES[:5]
                 if r.get('tag') in ('NFP', 'UNRATE', 'LPR') and r.get('verdict') == 'miss')
_beat_infl = sum(1 for r in _ER_RELEASES[:5]
                 if r.get('tag') in ('CPI', 'Core', 'PCE', 'SuperCore') and r.get('verdict') == 'beat')
if _miss_jobs >= 2:
    _expectation_gaps.append({'id': 'jobs_surprise', 'type': 'surprise',
                              'title': '就业连续 ' + str(_miss_jobs) + ' 期低于预期',
                              'detail': '最近 5 条发布中 ' + str(_miss_jobs) + ' 条 miss（来源: economic_releases.json）',
                              'direction': 'long_2y', 'confidence': 'mid',
                              'category': '就业', 'source': 'cross'})
if _beat_infl >= 2:
    _expectation_gaps.append({'id': 'infl_surprise', 'type': 'surprise',
                              'title': '通胀连续 ' + str(_beat_infl) + ' 期低于预期',
                              'detail': '最近 5 条发布中 ' + str(_beat_infl) + ' 条 beat（降温方向）',
                              'direction': 'long_bond', 'confidence': 'mid',
                              'category': '通胀', 'source': 'cross'})

# --- 事件窗口: 从 events.json / economic_releases.json 动态取, 不写死日期 ---
_catalysts = []
for _f in (EV.get('fomc') or []):
    _d = _f.get('start', '')
    if _d and _d >= GEN_DATE and len(_catalysts) < 5:
        _catalysts.append({'date': _d,
                           'event': _f.get('label', 'FOMC 会议'),
                           'importance': 'high', 'gapId': '', 'gapTitle': '',
                           'effect': ('点阵图与经济预测是政策路径的主要验证点' if _f.get('sep')
                                      else '决议措辞与发布会决定政策路径定价')})
try:
    _ER_NEXT = json.load(open(SCRIPT_DIR / 'economic_releases.json', encoding='utf-8')).get('releases', [])
except Exception:
    _ER_NEXT = []
for _er in _ER_NEXT:
    _nd = _er.get('nextRelease')
    if _nd and _nd >= GEN_DATE:
        _catalysts.append({'date': _nd, 'event': _er.get('indicator', '数据发布'),
                           'importance': 'mid', 'gapId': '', 'gapTitle': '',
                           'effect': '公布值与一致预期差决定 surprise 类候选是否兑现'})
_catalysts.sort(key=lambda x: x['date'])
_catalysts = _catalysts[:8]

# --- 组合独立性审计 (确定性排序, 避免 set 随机化) ---
_FACTOR_LABEL = {'rate': '赌利率下行', 'infl': '赌通胀回升', 'growth': '赌增长强劲',
                 'liq': '赌流动性宽松', 'haven': '赌避险升温', 'credit': '赌信用改善'}
_drv_counts = {}
for _c in _candidates:
    _drv_counts[_c['rule']] = _drv_counts.get(_c['rule'], 0) + 1
_portfolio = {}
for _c in _candidates:
    for _f, _w in _c.get('exposures', {}).items():
        _portfolio[_f] = _portfolio.get(_f, 0) + _w
_dups = []
for _i in range(len(_candidates)):
    for _j in range(_i + 1, len(_candidates)):
        _a, _b = _candidates[_i], _candidates[_j]
        _same = sorted([f for f in (_a['exposures'].keys() & _b['exposures'].keys())
                        if _a['exposures'][f] * _b['exposures'][f] > 0])
        _wt = sum(abs(_a['exposures'][f]) + abs(_b['exposures'][f]) for f in _same)
        if _same and _wt >= 3:
            _dups.append({'a': _a['name'], 'b': _b['name'], 'factors': _same,
                          'weight': _wt, 'hint': '共用因子: ' + '、'.join(_FACTOR_LABEL.get(f, f) for f in _same)})
_dups.sort(key=lambda x: (-x['weight'], x['a'], x['b']))
_independence = {
    'effectiveBets': len(_candidates),
    'redundant': [{'driver': k, 'count': v} for k, v in sorted(_drv_counts.items()) if v > 1],
    'dupPairs': _dups[:4],
    'portfolioExposure': [{'factor': f, 'label': _FACTOR_LABEL.get(f, f), 'net': round(w, 2)}
                          for f, w in sorted(_portfolio.items(), key=lambda kv: (-abs(kv[1]), kv[0]))[:4]],
    'note': ('共 ' + str(len(_candidates)) + ' 个候选, ' + str(len(_drv_counts)) + ' 类独立规则'
             + ('；重复表达 ' + str(len(_dups)) + ' 对' if _dups else '；无显著重复表达')),
}

# --- 预测台账: 到期结算 + 命中率校准 ---
_LEDGER_PATH = SCRIPT_DIR / 'trade_radar_ledger.json'
try:
    _LEDGER = json.load(open(_LEDGER_PATH, encoding='utf-8'))
except Exception:
    _LEDGER = {'version': 1, 'snapshots': []}
_snaps = _LEDGER.get('snapshots', [])
_resolved_now = []
for _snap in _snaps:
    _ed = _snap.get('date', '')
    for _p in _snap.get('candidates', []):
        if _p.get('resolved'):
            continue
        _hz = int(_p.get('horizonDays', 10))
        try:
            _due = (datetime.date.fromisoformat(_ed) + datetime.timedelta(days=_hz)).isoformat()
        except Exception:
            continue
        if GEN_DATE < _due:
            continue
        _ss = _p.get('settleSeries')
        _ser = dict(_ss) if _ss else dict(_radar_series(_p.get('key', '')))
        _future = [(d, v) for d, v in _ser.items() if d >= _due]
        _entry = _p.get('entry')
        if not _future or not _entry:
            continue
        _xd, _xv = _future[0]
        _ret = (_xv / _entry - 1) * 100
        _net = _ret if _p.get('direction') == 'long' else -_ret
        _stop = _p.get('falsifyPrice')
        _between = [v for d, v in _ser.items() if _ed <= d <= _xd]
        _falsed = False
        if _stop:
            _falsed = (min(_between) <= _stop) if _p.get('direction') == 'long' else (max(_between) >= _stop)
        _p['resolved'] = True
        _p['exitDate'] = _xd
        _p['exit'] = round(_xv, 4)
        _p['returnPct'] = round(_net, 2)
        _p['falsified'] = bool(_falsed)
        _p['outcome'] = 'falsified' if _falsed else ('hit' if _net > 0 else 'miss')
        _resolved_now.append(_p)
# 同一天重跑(手动 dispatch / 修复后重生成)必须替换当天快照, 不能追加重复条目,
# 否则台账会把同一笔候选算两次, 命中率失真。
_snaps = [sn for sn in _snaps if sn.get('date') != GEN_DATE]
_today_snap = {'date': GEN_DATE, 'gate': _liq_gate,
               'candidates': [dict(c, resolved=False, falsified=False, outcome='pending')
                              for c in _candidates]}
_snaps.append(_today_snap)
_keep = int(RP.get('ledgerKeepDays', 120))
_snaps = _snaps[-_keep:]
_LEDGER = {'version': 1, 'updatedAt': GEN_DATE, 'snapshots': _snaps}
try:
    with open(_LEDGER_PATH, 'w', encoding='utf-8') as _f:
        json.dump(_LEDGER, _f, ensure_ascii=False, indent=1)
except Exception as _e:
    print('[tradeRadar] 台账写入失败: %s' % _e, file=sys.stderr, flush=True)
_all_resolved = [p for sn in _snaps for p in sn.get('candidates', []) if p.get('resolved')]
_nhit = sum(1 for p in _all_resolved if p.get('outcome') == 'hit')
_nfal = sum(1 for p in _all_resolved if p.get('falsified'))
_avgret = (sum(p.get('returnPct', 0) for p in _all_resolved) / len(_all_resolved)) if _all_resolved else None
_by_bucket = {}
for _p in _all_resolved:
    _bk = ('高分组' if _p.get('score', 0) >= 72 else
           '中分组' if _p.get('score', 0) >= 55 else '低分组')
    _b = _by_bucket.setdefault(_bk, {'n': 0, 'hits': 0, 'ret': 0.0})
    _b['n'] += 1
    _b['hits'] += 1 if _p.get('outcome') == 'hit' else 0
    _b['ret'] += _p.get('returnPct', 0)
_track = {
    'asOf': GEN_DATE, 'resolved': len(_all_resolved), 'hits': _nhit,
    'hitRate': round(_nhit / len(_all_resolved) * 100, 1) if _all_resolved else None,
    'falsified': _nfal,
    'falsifyRate': round(_nfal / len(_all_resolved) * 100, 1) if _all_resolved else None,
    'avgReturnPct': round(_avgret, 2) if _avgret is not None else None,
    'pending': sum(1 for sn in _snaps for p in sn.get('candidates', []) if not p.get('resolved')),
    'byBucket': [{'bucket': k, 'n': v['n'],
                  'hitRate': round(v['hits'] / v['n'] * 100, 1),
                  'avgReturn': round(v['ret'] / v['n'], 2)}
                 for k, v in sorted(_by_bucket.items())],
}
_recent = []
for _sn in reversed(_snaps):
    for _p in _sn.get('candidates', []):
        if _p.get('resolved'):
            _recent.append({'date': _sn.get('date', ''),
                            'name': _p.get('name', ''), 'direction': _p.get('direction', ''),
                            'score': _p.get('score'), 'outcome': _p.get('outcome', ''),
                            'returnPct': _p.get('returnPct'),
                            'falsified': bool(_p.get('falsified')),
                            'entry': _p.get('entry'), 'exit': _p.get('exit'),
                            'horizonDays': _p.get('horizonDays')})
            if len(_recent) >= 12:
                break
    if len(_recent) >= 12:
        break
_track['recent'] = _recent
# 到期透明度: pending 不是「无期限」, 给出下一批到期日与笔数(到期日按各自快照日+horizonDays)。
_due_groups = {}
for _sn in _snaps:
    for _p in _sn.get('candidates', []):
        if _p.get('resolved'):
            continue
        try:
            _d0 = (datetime.date.fromisoformat(_sn.get('date', ''))
                   + datetime.timedelta(days=int(_p.get('horizonDays', 10)))).isoformat()
        except Exception:
            continue
        _due_groups[_d0] = _due_groups.get(_d0, 0) + 1
_due_sorted = sorted(_due_groups.items())
_track['nextSettlement'] = {'date': _due_sorted[0][0], 'count': _due_sorted[0][1]} if _due_sorted else None
_track['settlementSchedule'] = [{'date': d, 'count': n} for d, n in _due_sorted[:6]]
_track['settleRule'] = ('到期日 = 快照日 + horizonDays(信号灯黄灯时 7 天); 到期取序列首个 >= 到期日的收盘价结算, '
                        '期间触及 falsifyPrice 判证伪; 全部现算, 不手工填结果。')

_ai_val = _build_ai_valuation_gap()
DATA['tradeRadar'] = {
    'asOf': GEN_DATE,
    'summary': ('扫描 ' + str(len(_universe)) + ' 个跨资产标的（有效 ' + str(len(_by_key))
                + '）, 生成 ' + str(len(_candidates)) + ' 个数值驱动候选。'
                + ('流动性 ' + _LIQ_LABEL + '，已缩短到期日。' if _liq_gate == 'yellow'
                   else ('流动性红灯，暂停新增候选。' if _liq_gate == 'red'
                         else '流动性闸门正常。'))
                + '台账已结算 ' + str(len(_all_resolved)) + ' 笔。'),
    'universe': [{'key': r['key'], 'name': r['name'], 'class': r['class'],
                  'symbol': r['symbol'], 'valid': r['valid'], 'ageDays': r['ageDays'],
                  'points': r['points'],
                  'r5': round(r['m']['r5'], 2) if r['m'].get('r5') is not None else None,
                  'r21': round(r['m']['r21'], 2) if r['m'].get('r21') is not None else None,
                  'r63': round(r['m']['r63'], 2) if r['m'].get('r63') is not None else None,
                  'z': round(r['m']['z'], 2) if r['m'].get('z') is not None else None,
                  'pctl': round(r['m']['pctl'], 0) if r['m'].get('pctl') is not None else None,
                  'vol': round(r['m']['vol'], 1) if r['m'].get('vol') is not None else None}
                 for r in _universe],
    'candidates': _candidates,
    'pairs': _pair_rows,
    'expectationGaps': _expectation_gaps,
    'catalystCalendar': _catalysts,
    'aiValuation': _ai_val,
    'priceImplied': _build_price_implied(),
    'independence': _independence,
    'theOne': _the_one,
    'satellites': _satellites,
    'falsifyAlerts': [],
    'trackRecord': _track,
    'liquidityGate': {'status': _liq_gate, 'label': _LIQ_LABEL,
                      'lpi': _lp, 'sofrIorb': _sofr_iorb, 'nfci': _nfci_v,
                      'baseHorizonDays': _BASE_HORIZON},
    'gapSources': {'cross': sum(1 for g in _expectation_gaps if g.get('source') == 'cross'),
                   'price': sum(1 for g in _expectation_gaps if g.get('source') == 'price')},
    'counts': {'gaps': len(_expectation_gaps), 'trades': len(_candidates),
               'catalysts': len(_catalysts), 'bets': len(_drv_counts),
               'alerts': 0, 'universe': len(_universe), 'valid': len(_by_key)},
    'method': ('v5 全市场扫描: ' + str(len(_universe)) + ' 个跨资产代理由序列现算动量/分位/z/波动, '
               '四条规则(动量领跑/超卖反转/波动压缩/相关性断裂)生成候选；评分=信号×'
               + _radar_fmt(WEIGHTS.get('signal', 0), 2) + '+稀缺×'
               + _radar_fmt(WEIGHTS.get('breadth', 0), 2) + '+非对称×'
               + _radar_fmt(WEIGHTS.get('asymmetry', 0), 2) + '+新鲜度×'
               + _radar_fmt(WEIGHTS.get('freshness', 0), 2) + '+流动性×'
               + _radar_fmt(WEIGHTS.get('liquidity', 0), 2)
               + '。候选进入 trade_radar_ledger.json 台账, 到期按同一序列结算命中/证伪。'
               + '不构成投资建议。'),
}
print('[gen_datajs] tradeRadar v5 OK (candidates=%d, pairs=%d, resolved=%d, gate=%s)'
      % (len(_candidates), sum(1 for p in _pair_rows if p['triggered']), len(_all_resolved), _liq_gate),
      file=sys.stderr, flush=True)
print('[gen_datajs] tradeRadar section OK (gaps=%d, trades=%d)' % (DATA['tradeRadar']['counts']['gaps'], DATA['tradeRadar']['counts']['trades']), file=sys.stderr, flush=True)

# ====== AI 产业链 (Jensen 黄仁勋五层蛋糕) ======
print('[gen_datajs] generating aiChain section...', file=sys.stderr, flush=True)

def _aiclip(x, lo=0, hi=100):
    try: return max(lo, min(hi, x))
    except Exception: return 50

def _ai_fcf_yield_score(pe, fcfMargin):
    """隐含FCF收益率视角(现金定价): fcfMargin%/pe 越高=越便宜。
    例: FCF率35%/PE30 → 隐含收益率1.17% → 偏高(现金转化强)。
    PE 或 FCF率缺失时返回 None, 由调用方回退到纯 PE/PEG。"""
    if not pe or pe <= 0 or fcfMargin is None:
        return None
    yld = fcfMargin / pe  # 百分比点
    return _aiclip(35 + yld * 27)

def _ai_valuation(pe, fpe, peg, fcfMargin=None):
    """便宜度评分(0-100, 越高越便宜): PEG/PE 为主(65%), 叠加隐含FCF收益率视角(35%)。
    叠加项让'高FCF率+合理PE'的应用层标的被识别为便宜, 对应'市场尚未为应用层FCF付费'的错位。"""
    if peg and peg > 0:
        base = (90 if peg <= 0.5 else 78 if peg <= 1.0 else 62 if peg <= 1.5
                else 48 if peg <= 2.0 else 35 if peg <= 3.0 else 22)
    else:
        pe_u = fpe or pe
        base = (85 if (pe_u and pe_u <= 15) else 72 if (pe_u and pe_u <= 25) else 58 if (pe_u and pe_u <= 35)
                else 44 if (pe_u and pe_u <= 50) else 30) if (pe_u and pe_u > 0) else 50
    fcf_s = _ai_fcf_yield_score(pe, fcfMargin)
    return round(0.65 * base + 0.35 * fcf_s) if fcf_s is not None else base

def _ai_growth(g, rpo=None):
    """成长评分: 静态营收增速为主; 可选 rpoVisibility(订单能见度, RPO/营收 倍数)做成长可确认度加成。
    rpo 缺失时仅用营收增速。"""
    if g is None: return 50
    s = 45 + g * 1.1
    if rpo is not None:
        s += rpo * 4  # 每 1x 订单能见度 +4 分(封顶由 _aiclip 处理)
    return _aiclip(s)

def _ai_quality(gm, fcf, roe):
    def _q(x, hi): return _aiclip((x or 0) / hi * 100) if x is not None else 60
    return round((_q(gm, 90) + _q(fcf, 50) + _q(roe, 80)) / 3)

def _ai_research(rs):
    if rs and rs.get('ratingScore') is not None:
        return _aiclip(rs['ratingScore'] / 5 * 100)
    return 50

def _ai_revision(eps):
    """盈利修正动量: 分析师EPS预估近90天调整幅度(%) -> 评分; 上调=好"""
    if eps is None: return 50
    return _aiclip(50 + eps * 3)

def _ai_rating_trend(rt):
    """研报评级修正: 净评级变动(-2..+2) -> 评分; 上调=好"""
    if rt is None: return 50
    return _aiclip(50 + rt * 25)

def _ai_momentum(ch):
    """价格动量分: 周/月/半年收益加权; 越高=已上涨(越被定价)"""
    w, m, h6 = (ch or {}).get('w'), (ch or {}).get('m'), (ch or {}).get('h6')
    if w is None and m is None and h6 is None: return 50
    s = 50 + (w or 0) * 0.4 + (m or 0) * 0.9 + (h6 or 0) * 0.3
    return _aiclip(s)

def _ai_relative_val(pe, pe_hist):
    """相对自身历史估值: pe_hist=5年中枢P/E; 当前pe低于中枢=便宜(histRel高)"""
    if not pe or not pe_hist or pe_hist <= 0:
        return None
    return _aiclip(100 - 100 * pe / pe_hist)

def _ai_aie_score(rev_pct, rev_growth, pricing):
    """AI卡位拆解: AI收入占比(45%) + AI收入增速(30%) + 定价权(25%) —— 替代单一拍脑袋值"""
    _rg = _aiclip(40 + (rev_growth or 0) * 0.8)
    return round(_aiclip(0.45 * (rev_pct or 0) + 0.30 * _rg + 0.25 * (pricing or 50)))

_key2layer = {c['key']: _ly['name'] for _ly in AIC.get('layers', []) for c in _ly.get('companies', [])}
_ai_layers_out = []
_ai_all_companies = []
for _ly in AIC.get('layers', []):
    _comps = []
    for _c in _ly.get('companies', []):
        _key = _c.get('key')
        _price = val(_key) if _key else None
        _ch = asset_changes(_key) if _key else {}
        _mom = _ai_momentum(_ch)
        _h6 = (_ch or {}).get('h6')
        _falling = (_h6 is not None and _h6 < -8)  # 半年跌超8% = 下落的刀
        _val_abs = _ai_valuation(_c.get('pe'), _c.get('fwdPe'), _c.get('peg'), _c.get('fcfMargin'))
        _val_hist = _ai_relative_val(_c.get('pe'), _c.get('peHist5y'))
        # 估值便宜度 = 60%绝对 + 40%相对自身历史(若无可比历史则纯绝对)
        _val = round(0.6 * _val_abs + 0.4 * _val_hist) if _val_hist is not None else _val_abs
        # 成长 = 静态营收增速(60%) + 盈利修正动量(40%, 比静态增长更具预测力)
        _gro = round(0.6 * _ai_growth(_c.get('revGrowth'), _c.get('rpoVisibility')) + 0.4 * _ai_revision(_c.get('epsRevision')))
        _qua = _ai_quality(_c.get('grossMargin'), _c.get('fcfMargin'), _c.get('roe'))
        # 研报共识 = 评级水平(70%) + 评级修正趋势(30%)
        _res = round(0.7 * _ai_research(_c.get('research')) + 0.3 * _ai_rating_trend(_c.get('ratingTrend')))
        # AI卡位拆解: 收入占比 + AI增速 + 定价权 (替代单一拍脑袋值)
        _aie = _ai_aie_score(_c.get('aiRevPct'), _c.get('aiRevGrowth'), _c.get('pricingPower'))
        # 陈旧性告警: 策展财务超过 3 个月未更新 -> 标灰提醒
        _cd = _c.get('curatedDate')
        _stale = True
        if _cd:
            try:
                _yy, _mm = (int(x) for x in str(_cd).split('-')[:2])
                _months = (datetime.date.today().year - _yy) * 12 + (datetime.date.today().month - _mm)
                _stale = _months > 3
            except Exception:
                _stale = True
        # 基本面强度: 质量/成长/AI卡位/研报共识
        _fund = round(0.35 * _qua + 0.30 * _gro + 0.20 * _aie + 0.15 * _res)
        # AI 价值分: 强基本面 + 便宜 + 尚未被拉涨(动量低) = 被低估的价值股
        _aiv = round(0.45 * _fund + 0.35 * _val + 0.20 * (100 - _mom))
        # 下落的刀惩罚: 半年大跌(>8%)的标的即便便宜也非"价值", 扣分避免误判
        if _falling:
            _aiv = max(0, _aiv - 8)
        _tags = []
        # 价值股候选: 强基本面+便宜+尚未被拉涨, 且非"下落的刀"(半年未大跌)
        if _aiv >= 62 and _val >= 55 and _mom < 62 and not _falling:
            _tags.append('价值股候选')
        if _val < 35 and _mom >= 65:
            _tags.append('高估值')
        if _mom >= 65:
            _tags.append('领跑')
        if _qua >= 70 and _fund >= 70:
            _tags.append('高质量')
        if _falling:
            _tags.append('下行趋势')
        _comps.append({
            'ticker': _c.get('ticker'), 'name': _c.get('name'), 'key': _key,
            'market': _c.get('market', 'US'), 'ccy': _c.get('ccy', 'USD'),
            'techRoute': _c.get('techRoute'), 'productDir': _c.get('productDir'),
            'price': _price, 'ch': _ch,
            'scores': {'momentum': _mom, 'valuation': _val, 'growth': _gro,
                       'quality': _qua, 'aiExposure': _aie, 'research': _res,
                       'fundamental': _fund, 'aiValue': _aiv},
            'tags': _tags,
            'marketCap': _c.get('marketCap'), 'pe': _c.get('pe'), 'fwdPe': _c.get('fwdPe'),
            'peg': _c.get('peg'), 'revGrowth': _c.get('revGrowth'),
            'grossMargin': _c.get('grossMargin'), 'fcfMargin': _c.get('fcfMargin'),
            'roe': _c.get('roe'),
            'research': _c.get('research'), 'notes': _c.get('notes'), 'est': _c.get('est', True),
            'epsRevision': _c.get('epsRevision'), 'ratingTrend': _c.get('ratingTrend'),
            'ratingDispersion': _c.get('ratingDispersion'), 'curatedDate': _c.get('curatedDate'),
            'stale': _stale,
            'thesis': _c.get('thesis'),
            'aiRevPct': _c.get('aiRevPct'), 'aiRevGrowth': _c.get('aiRevGrowth'),
            'pricingPower': _c.get('pricingPower'), 'peHist5y': _c.get('peHist5y')
        })
        _ai_all_companies.append(_comps[-1])
    def _avg(field):
        vs = [c['scores'][field] for c in _comps]
        return round(sum(vs) / len(vs)) if vs else 0
    # 层内百分位中性化 (跨层苹果比橘子修复): 在层内对关键维度排名, 而非跨层绝对比
    _ncomp = len(_comps)
    if _ncomp > 1:
        for _f in ('valuation', 'fundamental', 'momentum', 'aiValue'):
            _sv = sorted(x['scores'][_f] for x in _comps)
            for _cc in _comps:
                _lt = sum(1 for x in _sv if x < _cc['scores'][_f])
                _cc['scores']['lp_' + _f] = round(_lt / (_ncomp - 1) * 100)
    for _cc in _comps:
        _cc['layerPct'] = _cc['scores'].get('lp_aiValue', 50)
    _comps_sorted = sorted(_comps, key=lambda c: c['scores']['aiValue'], reverse=True)
    _value_picks = [c for c in _comps if '价值股候选' in c['tags']]
    # 每层跨市场对比: 各市场领头羊 + 跨市场最佳
    _mk = {}
    for _cc in _comps:
        _mk.setdefault(_cc['market'], []).append(_cc)
    _mk_leaders = {}
    for _mkname, _lst in _mk.items():
        _b = max(_lst, key=lambda x: x['scores']['aiValue'])
        _mk_leaders[_mkname] = {'ticker': _b['ticker'], 'name': _b['name'],
                                'aiValue': _b['scores']['aiValue'], 'count': len(_lst)}
    _comparison = {
        'leaders': _mk_leaders,
        'crossMarketBest': (_comps_sorted[0]['ticker'] if _comps_sorted else None),
        'marketCounts': {_mkname: len(_lst) for _mkname, _lst in _mk.items()}
    }
    _ai_layers_out.append({
        'id': _ly.get('id'), 'name': _ly.get('name'), 'en': _ly.get('en'),
        'scarcity': _ly.get('scarcity'), 'structuralPremium': (_ly.get('scarcity') or 0) >= 70,
        'desc': _ly.get('desc'), 'techRoutes': _ly.get('techRoutes', []),
        'companies': _comps_sorted, 'comparison': _comparison,
        'stats': {
            'count': len(_comps),
            'scarcity': _ly.get('scarcity'),
            'avgFundamental': _avg('fundamental'), 'avgValuation': _avg('valuation'),
            'avgMomentum': _avg('momentum'), 'avgAiValue': _avg('aiValue'),
            'topPick': (_comps_sorted[0]['ticker'] if _comps_sorted else None),
            'valuePicks': [c['ticker'] for c in _value_picks]
        }
    })

# 跨层价值股挖掘 (尚未被充分定价)
_ai_best = sorted([c for c in _ai_all_companies if '价值股候选' in c['tags']],
                  key=lambda c: c['scores']['aiValue'], reverse=True)[:10]
def _ai_why(c):
    s = c['scores']
    return (f"基本面 {s['fundamental']}/100、估值便宜度 {s['valuation']}/100、"
            f"动量 {s['momentum']}/100(未充分定价), AI价值分 {s['aiValue']}/100")
_ai_best_picks = [{'ticker': c['ticker'], 'name': c['name'],
                   'layer': _key2layer.get(c['key'], ''),
                   'aiValue': c['scores']['aiValue'], 'layerPct': c.get('layerPct', 50),
                   'why': _ai_why(c)} for c in _ai_best]
_ai_summary = {
    'companies': len(_ai_all_companies), 'layers': len(_ai_layers_out),
    'valuePicks': len(_ai_best),
    'avgAiValue': round(sum(c['scores']['aiValue'] for c in _ai_all_companies) / max(len(_ai_all_companies), 1)),
    'avgMomentum': round(sum(c['scores']['momentum'] for c in _ai_all_companies) / max(len(_ai_all_companies), 1))
}
# 全局跨市场汇总: 各市场公司数 / 平均AI价值分 / 该市场最佳
_ai_mk_all = {}
for _c in _ai_all_companies:
    _ai_mk_all.setdefault(_c['market'], []).append(_c)
_ai_market_summary = {_mk: {'count': len(_lst),
                            'avgAiValue': round(sum(x['scores']['aiValue'] for x in _lst) / len(_lst)),
                            'best': max(_lst, key=lambda x: x['scores']['aiValue'])['ticker']}
                      for _mk, _lst in _ai_mk_all.items()}
# ====== AI 资本开支周期 叙事层 (策展 + 数据驱动热度计) ======
# 热度计用真实动量: 价格动量(已涨) + 估值昂贵度(便宜度低=贵) + 领跑广度
_ai_cycle = AIC.get('cycle') or {}
_avg_val_cycle = round(sum(c['scores']['valuation'] for c in _ai_all_companies) / max(len(_ai_all_companies), 1))
_breadth_cycle = round(100 * sum(1 for c in _ai_all_companies if c['scores']['momentum'] > 65) / max(len(_ai_all_companies), 1))
_ai_heat = _aiclip(round(0.45 * _ai_summary['avgMomentum'] + 0.30 * (100 - _avg_val_cycle) + 0.25 * _breadth_cycle))
_ai_cycle_out = dict(_ai_cycle)
_ai_cycle_out['heat'] = _ai_heat
_ai_cycle_out['heatDriver'] = {'avgMomentum': _ai_summary['avgMomentum'],
                               'avgValuationScore': _avg_val_cycle, 'breadthPct': _breadth_cycle}
# 计算 AI 产业链各层资金流向强度 (用于总览页流向图)
# 算法 v2: 先把 5 个维度的原始指标做跨层 z-score 标准化, 再 softmax 映射为 0-100 的资金份额分,
# 解决线性加权下绝对值堆叠、某层一枝独秀的问题, 让分数更直接表达"资金流向占比"。
_ai_flow_raw = []
for _ly in _ai_layers_out:
    _cs = _ly.get('companies', [])
    if not _cs:
        continue
    _avg_mom = sum(c['scores']['momentum'] for c in _cs) / len(_cs)
    _breadth = 100 * sum(1 for c in _cs if c['scores']['momentum'] > 65) / len(_cs)
    _cap_w_mom = sum(c['scores']['momentum'] * (c.get('marketCap') or 1) for c in _cs) / sum((c.get('marketCap') or 1) for c in _cs)
    # 资金加速度: 周涨幅 - 月涨幅, 衡量短期资金是否突然涌入(可为负)
    _accel_lst = []
    for _c in _cs:
        _w = (_c.get('ch') or {}).get('w')
        _m = (_c.get('ch') or {}).get('m')
        if _w is not None and _m is not None:
            _accel_lst.append(_w - _m)
    _accel = sum(_accel_lst) / len(_accel_lst) if _accel_lst else 0
    # 估值热度: 估值分越高=越便宜, 反向得到资金追捧导致的昂贵度
    _val_heat = 100 - sum(c['scores']['valuation'] for c in _cs) / len(_cs)
    _ai_flow_raw.append({
        'name': _ly['name'], 'id': _ly['id'],
        'avgMomentum': _avg_mom, 'breadthPct': _breadth,
        'capWeightedMomentum': _cap_w_mom, 'momentumAccel': _accel,
        'valuationHeat': _val_heat,
        'companyCount': len(_cs), 'totalMarketCap': round(sum(c.get('marketCap') or 0 for c in _cs), 1),
        'topMover': max(_cs, key=lambda x: x['scores']['momentum'])['ticker'],
        'topMoverMomentum': max(c['scores']['momentum'] for c in _cs)
    })

def _zscore(_vals):
    if len(_vals) <= 1:
        return [0.0] * len(_vals)
    _mu = sum(_vals) / len(_vals)
    _var = sum((x - _mu) ** 2 for x in _vals) / len(_vals)
    _sd = _var ** 0.5
    if _sd == 0:
        return [0.0] * len(_vals)
    return [(x - _mu) / _sd for x in _vals]

# 5 维度权重: 动量 30%、领涨广度 25%、资金加速度 20%、市值加权动量 15%、估值热度 10%
_W_MOM, _W_BRD, _W_ACC, _W_CAP, _W_VAL = 0.30, 0.25, 0.20, 0.15, 0.10
_z_mom = _zscore([x['avgMomentum'] for x in _ai_flow_raw])
_z_brd = _zscore([x['breadthPct'] for x in _ai_flow_raw])
_z_acc = _zscore([x['momentumAccel'] for x in _ai_flow_raw])
_z_cap = _zscore([x['capWeightedMomentum'] for x in _ai_flow_raw])
_z_val = _zscore([x['valuationHeat'] for x in _ai_flow_raw])

_flow_raws = []
for _i, _r in enumerate(_ai_flow_raw):
    _raw = (_W_MOM * _z_mom[_i] + _W_BRD * _z_brd[_i] + _W_ACC * _z_acc[_i]
            + _W_CAP * _z_cap[_i] + _W_VAL * _z_val[_i])
    _flow_raws.append(_raw)

# softmax 转份额分: 让各层分数加总 ≈ 100, 更像"资金流向占比"; 同时做 sqrt 拉伸保留区分度
_exp = [2.718281828 ** x for x in _flow_raws]
_exp_sum = sum(_exp)
_ai_flow = []
for _i, _r in enumerate(_ai_flow_raw):
    _share = (_exp[_i] / _exp_sum) if _exp_sum else (1 / len(_ai_flow_raw))
    # sqrt 拉伸: 最高分保留 80-95 区间, 最低分不至于个位数
    _score = round(_share ** 0.55 * 100)
    _ai_flow.append({
        **{k: round(v, 2) if isinstance(v, float) else v
           for k, v in _r.items() if k not in ('avgMomentum', 'breadthPct', 'capWeightedMomentum', 'momentumAccel', 'valuationHeat')},
        'flowScore': _aiclip(_score), 'flowSharePct': round(_share * 100, 1),
        'avgMomentum': round(_r['avgMomentum']),
        'breadthPct': round(_r['breadthPct']),
        'capWeightedMomentum': round(_r['capWeightedMomentum']),
        'momentumAccel': round(_r['momentumAccel'], 2),
        'valuationHeat': round(_r['valuationHeat'])
    })
_ai_flow_sorted = sorted(_ai_flow, key=lambda x: x['flowScore'], reverse=True)

# ====== AI 剪刀差: 「思考价格」成本曲线 vs 官方价格指数 ======
# 成本侧: Epoch AI 成本前沿纪录 (USD/题, 固定准确率水平的最低成本) → 归一指数
# 价格侧: BLS PPI/CPI 官方价格指数 → 归一指数
# 统一锚点 = 2025-01 = 100 (Epoch 主链首个记录月), 两条线只可比方向与量级, 不可相减。
try:
    AISC = json.load(open(SCRIPT_DIR / 'ai_scissors.json', encoding='utf-8'))
    print('[gen_datajs] loaded ai_scissors.json', file=sys.stderr, flush=True)
except Exception:
    AISC = None
    print('[gen_datajs] ai_scissors.json 缺失, 剪刀差卡片留空', file=sys.stderr, flush=True)

_AI_SCISSOR_ANCHOR = '2025-01'
# 成本链选取: 文章头条案例(GPQA Diamond 75%) + 同起点对照链(AIME 75%)
_AI_SCISSOR_CHAINS = [
    ('GPQA Diamond', '75%', 'Epoch 成本 · GPQA Diamond 75%'),
    ('AIME (OTIS Mock)', '75%', 'Epoch 成本 · AIME 75%'),
]

def _build_ai_scissors():
    if not AISC:
        return None
    anchor = _AI_SCISSOR_ANCHOR
    price_raw = AISC.get('priceSeries') or {}
    # 统一月份轴: 各价格序列月份的并集, 裁到锚点当月及以后
    ms = set()
    for _v in price_raw.values():
        for d, _x in (_v.get('points') or []):
            if d[:7] >= anchor:
                ms.add(d[:7])
    months = sorted(ms)
    if not months:
        return None
    _mi = {m: i for i, m in enumerate(months)}

    price_out = []
    for sid, v in price_raw.items():
        bym = {d[:7]: x for d, x in (v.get('points') or [])}
        base = bym.get(anchor)
        if not base:
            continue
        arr = [None] * len(months)
        for m, x in bym.items():
            if m in _mi:
                arr[_mi[m]] = round(x / base * 100, 1)
        last_i = max([i for i, x in enumerate(arr) if x is not None], default=None)
        if last_i is None:
            continue
        price_out.append({
            'id': sid, 'label': v.get('label', sid), 'tier': v.get('tier', ''),
            'fullTitle': v.get('fullTitle', ''), 'source': v.get('source', 'BLS via FRED'),
            'lastMonth': months[last_i], 'index': arr[last_i],
            'changePct': round(arr[last_i] - 100, 1), 'points': arr
        })
    # 涨幅高的排前面, 便于图例对照
    price_out.sort(key=lambda s: -s['changePct'])
    if not price_out:
        return None

    chains = []
    for bench, level, label in _AI_SCISSOR_CHAINS:
        recs = [r for r in (AISC.get('costRecords') or [])
                if r.get('benchmark') == bench and r.get('level') == level
                and r.get('date', '')[:7] >= anchor]
        if not recs:
            continue
        recs.sort(key=lambda r: r['date'])
        base_cost = recs[0]['cost']
        base_m = recs[0]['date'][:7]
        # 成本纪录在被更便宜模型打破前一直有效 → 逐月前向填充
        arr, cur, ri = [None] * len(months), None, 0
        for i, m in enumerate(months):
            if m < base_m:
                continue
            while ri < len(recs) and recs[ri]['date'][:7] <= m:
                cur = recs[ri]
                ri += 1
            if cur:
                arr[i] = round(cur['cost'] / base_cost * 100, 3)
        last_i = max([i for i, x in enumerate(arr) if x is not None], default=None)
        last_rec = recs[-1]
        chains.append({
            'name': label, 'benchmark': bench, 'level': level, 'baseMonth': base_m,
            'baseCost': base_cost, 'latestCost': last_rec['cost'],
            'latestModel': last_rec['model'], 'latestDate': last_rec['date'],
            'latestAccuracy': last_rec['accuracy'],
            'multiple': round(base_cost / last_rec['cost']),
            'index': arr[last_i] if last_i is not None else None,
            'points': arr,
            'records': [{'date': r['date'], 'cost': r['cost'], 'model': r['model'],
                         'accuracy': r['accuracy']} for r in recs]
        })
    if not chains:
        return None

    fed = (AIC.get('scissors') or {}) if isinstance(AIC.get('scissors'), dict) else {}
    return {
        'asOf': AISC.get('asOf', ''),
        'anchor': anchor,
        'months': months,
        'priceSeries': price_out,
        'costChains': chains,
        'declineRates': (AISC.get('declineRates') or [])[:8],
        'costSource': AISC.get('costSource') or {},
        'priceSource': AISC.get('priceSource') or {},
        'caveat': AISC.get('caveat', ''),
        'fed': fed,
    }

_ai_scissors_out = _build_ai_scissors()
if _ai_scissors_out:
    print('[gen_datajs] aiScissors: 价格序列 %d 条 / 成本链 %d 条 / 月份 %d'
          % (len(_ai_scissors_out['priceSeries']), len(_ai_scissors_out['costChains']),
             len(_ai_scissors_out['months'])), file=sys.stderr, flush=True)

DATA['aiChain'] = {
    'meta': {'asOf': AIC.get('asOf', ''), 'disclaimer': AIC.get('disclaimer', ''),
             'note': '六层(黄仁勋五层蛋糕+网络连接层): 应用→模型→基础设施→网络连接→芯片→能源; 股价动量自动(Yahoo), 基本面/研报/周期叙事为策展种子值(其中 cycle.capex 为公开指引估计)'},
    'layers': _ai_layers_out,
    'bestValuePicks': _ai_best_picks,
    'summary': _ai_summary,
    'marketSummary': _ai_market_summary,
    'cycle': _ai_cycle_out,
    'scissors': _ai_scissors_out,
    'flowData': {
        'asOf': str(datetime.date.today()),
        'layers': _ai_flow_sorted,
        'maxLayer': _ai_flow_sorted[0]['name'] if _ai_flow_sorted else None,
        'method': '资金流向强度(v2) = 先对 5 维度(平均动量/领涨广度/资金加速度/市值加权动量/估值热度)做跨层 z-score 标准化, 再 softmax 映射为份额分(加总≈100)。分数越高=近期资金流入/关注度越高。'
    }
}
print('[gen_datajs] aiChain section OK', file=sys.stderr, flush=True)

# ====== 加密货币板块 (Crypto) ======
print('[gen_datajs] generating crypto section...', file=sys.stderr, flush=True)
_v_btc = val('btc'); _v_eth = val('eth'); _v_ethbtc = val('eth_btc_ratio')
_v_etf_btc = val('etf_btc_flow'); _v_etf_eth = val('etf_eth_flow')
_btc_ch = asset_changes('btc') if _v_btc is not None else {}
_eth_ch = asset_changes('eth') if _v_eth is not None else {}

# BTC vs ETH 归一化对比 (同图) — 累计收益率(起点=0%)
def _crypto_norm_chart():
    btc_arr = s('btc'); eth_arr = s('eth')
    if not (btc_arr and eth_arr):
        return {'labels': [], 'series': {}}
    take = min(500, len(btc_arr), len(eth_arr))
    dates = [d for d, _ in btc_arr[-take:]]
    bv = [v for _, v in btc_arr[-take:]]; ev = [v for _, v in eth_arr[-take:]]
    b0 = next((x for x in bv if x), 1); e0 = next((x for x in ev if x), 1)
    return {
        'labels': dates,
        'series': {
            'BTC': [round((x / b0 - 1) * 100, 2) if (b0 and x) else None for x in bv],
            'ETH': [round((x / e0 - 1) * 100, 2) if (e0 and x) else None for x in ev],
        },
    }

# ETH/BTC 比率走势 — 时间轴 X 轴
def _ethbtc_chart():
    arr = s('eth_btc_ratio')
    if not arr:
        return {'labels': [], 'series': {}}
    take = min(500, len(arr))
    return {
        'labels': [d for d, _ in arr[-take:]],
        'series': {'ETH/BTC': [round(v, 6) for _, v in arr[-take:]]},
    }

# ===== 2026-09-03 新增: 黄金 vs BTC 走势对比 + 滚动相关性 (近一年共同交易日) =====
_GOLD_BTC_LOOKBACK = 265   # 上限约一年交易日; gold(工作日)∩btc(日) 共同日 261 个恰好一整交易年

def _gold_btc_chart():
    """黄金 vs BTC 走势对比 — 共同交易日归一化累计涨跌(起点=0%), 近一年。
    gold 为工作日序列, btc 含周末; 取两序列日期交集对齐, 天然消除错位。"""
    gold_arr = s('gold'); btc_arr = s('btc')
    if not (gold_arr and btc_arr):
        return {'labels': [], 'series': {}}
    gm = {d: v for d, v in gold_arr}; bm = {d: v for d, v in btc_arr}
    dates = sorted(set(gm) & set(bm))[-_GOLD_BTC_LOOKBACK:]
    if len(dates) < 20:
        return {'labels': [], 'series': {}}
    g0 = gm[dates[0]]; b0 = bm[dates[0]]
    gv = [gm[d] for d in dates]; bv = [bm[d] for d in dates]
    def _norm(vals, base):
        return [round((x / base - 1) * 100, 2) if (base and x) else None for x in vals]
    return {
        'labels': dates,
        'window': f'{dates[0]} → {dates[-1]} · {len(dates)} 个共同交易日(约一年)',
        'series': {'黄金': _norm(gv, g0), 'BTC': _norm(bv, b0)},
    }

def _gold_btc_corr_chart():
    """黄金 vs BTC 滚动 Pearson 相关 — 基于共同交易日日度收益, 30/90日双窗口, 近一年。
    30日窗口灵敏(领先信号), 90日窗口平滑(趋势), 两线同轴便于观察短期发散与长期中枢。"""
    gold_arr = s('gold'); btc_arr = s('btc')
    out = {'labels': [], 'series': {}, 'latest': None}
    if not (gold_arr and btc_arr):
        return out
    gm = {d: v for d, v in gold_arr}; bm = {d: v for d, v in btc_arr}
    dates = sorted(set(gm) & set(bm))
    if len(dates) < 100:
        return out
    # 共同交易日相邻日收益
    g_ret = {}; b_ret = {}
    for i in range(1, len(dates)):
        g0, g1 = gm[dates[i - 1]], gm[dates[i]]
        b0, b1 = bm[dates[i - 1]], bm[dates[i]]
        if g0 and g1 and b0 and b1:
            g_ret[dates[i]] = g1 / g0 - 1
            b_ret[dates[i]] = b1 / b0 - 1
    rdates = sorted(g_ret)[-_GOLD_BTC_LOOKBACK:]
    if len(rdates) < 90:
        return out
    # 以最大窗口(90)对齐 x 轴: 第 i 个点对应日期 rdates[i], 窗口 w 需 i >= w-1
    lab = rdates[90 - 1:]
    for w in (30, 90):
        vals = []
        for i in range(90 - 1, len(rdates)):
            r = corr_pair([g_ret[d] for d in rdates[i - w + 1:i + 1]],
                          [b_ret[d] for d in rdates[i - w + 1:i + 1]])
            vals.append(round(r, 3) if r is not None else None)
        out['series'][f'{w}日滚动相关'] = vals
    out['labels'] = lab
    out['latest'] = (out['series'].get('90日滚动相关') or [None])[-1]
    out['window'] = f'{rdates[0]} → {rdates[-1]} · {len(rdates)} 个共同交易日(约一年)'
    return out

# ETF 流量数据 (最近30天/条)
def _etf_flow_data():
    out = {'labels': [], 'btc': [], 'eth': []}
    btc_raw = s('etf_btc_flow'); eth_raw = s('etf_eth_flow')
    if not (btc_raw or eth_raw):
        return out
    # 取最近 30 条
    n = 30
    btc_l = (btc_raw or [])[-n:]; eth_l = (eth_raw or [])[-n:]
    # 用日期做 labels
    dates = [d for d, _ in btc_l] if btc_l else ([d for d, _ in eth_l] if eth_l else [])
    out['labels'] = [d for d in dates]  # 完整日期 'YYYY-MM-DD', 前端统一格式化为时间轴
    out['btc'] = [round(v, 1) for _, v in btc_l]
    out['eth'] = [round(v, 1) for _, v in eth_l]
    # 累计净流入
    out['btc_cumsum'] = round(sum(v for _, v in btc_l), 0) if btc_l else None
    out['eth_cumsum'] = round(sum(v for _, v in eth_l), 0) if eth_l else None
    return out

_etf_data = _etf_flow_data()

# ===== 加密扩展数据: 链上/稳定币/情绪 (crypto_meta.json, build_data.py 抓取) =====
_CMETA = {}
try:
    _CMETA = json.load(open(SCRIPT_DIR / 'crypto_meta.json', encoding='utf-8'))
    print('[gen_datajs] loaded crypto_meta.json', file=sys.stderr, flush=True)
except Exception:
    _CMETA = {}
    print('[gen_datajs] crypto_meta.json 缺失, 链上/稳定币/情绪面板留空', file=sys.stderr, flush=True)

# 链上序列: active_addresses / transactions / trade_volume / btc_market_cap / mempool
def _onchain_series(key, n=30):
    arr = (_CMETA.get('onchain') or {}).get(key) or []
    if not arr:
        return []
    return arr[-n:]

def _onchain_change(key):
    """链上序列最近 1 期变化% (活跃度趋势)"""
    arr = _onchain_series(key, 3)
    if len(arr) < 2 or not arr[-2][1]:
        return None
    return round((arr[-1][1] / arr[-2][1] - 1) * 100, 1)

_oc_active = _onchain_series('active_addresses')
_oc_txn = _onchain_series('transactions')
_oc_vol = _onchain_series('trade_volume')
_oc_mcap = _onchain_series('btc_market_cap')
_oc_mempool = _onchain_series('mempool')
_c_stable = _CMETA.get('stablecoins') or {}
_c_sent = _CMETA.get('sentiment') or {}
_c_fng = (_c_sent.get('fng') or {}).get('value')
_c_fng_label = (_c_sent.get('fng') or {}).get('label', '—')
_c_funding = _c_sent.get('funding')     # % (正=多头付费=杠杆偏热)

# ===== 加密流动性表现 (稳定币蓄水池 + 杠杆情绪) =====
_c_liq_score = 50
_c_liq_pts = []
if _c_stable.get('total_b'):
    _c_liq_pts.append(f'稳定币总市值 ${_c_stable["total_b"]:.0f}B (USDT {_c_stable.get("usdt_b","—")} + USDC {_c_stable.get("usdc_b","—")})')
    if _c_stable['total_b'] > TV('stablecoin_abundant'): _c_liq_score += 15; _c_liq_pts.append('>250B 充裕的场外购买力蓄水池')
    elif _c_stable['total_b'] < TV('stablecoin_thin'): _c_liq_score -= 10; _c_liq_pts.append('<180B 蓄水池偏薄')
if _c_funding is not None:
    _c_liq_pts.append(f'永续资金费率 {_c_funding:+.3f}%')
    if _c_funding > TV('funding_overheat'): _c_liq_score -= 10; _c_liq_pts.append('资金费率>0.03% 多头杠杆过热(潜在踩踏)')
    elif _c_funding < -TV('funding_overheat'): _c_liq_score += 5; _c_liq_pts.append('负费率=空头拥挤(反弹燃料)')
if _c_fng is not None:
    _c_liq_pts.append(f'恐慌贪婪指数 {_c_fng} ({_c_fng_label})')
    if _c_fng <= TV('crypto_fng_fear'): _c_liq_score -= 8; _c_liq_pts.append('恐慌区=流动性收缩/抛压主导')
    elif _c_fng >= TV('crypto_fng_greed'): _c_liq_score -= 6; _c_liq_pts.append('贪婪区=追涨盘主导(反向风险)')
    else: _c_liq_score += 8; _c_liq_pts.append('中性区间=健康')
_c_liq_state = '充裕' if _c_liq_score >= TV('crypto_liq_ample') else ('收缩' if _c_liq_score <= TV('crypto_liq_tight') else '中性')
_c_liq_label = f'流动性{_c_liq_state} (评分 {_c_liq_score})'

# ===== 主导叙事判定 (4 类: 数字黄金 / 风险资产beta / ETF机构化 / 链上基本面) =====
_c_narr = []
if _v_ethbtc is not None:
    _eb_m = tfm('eth_btc_ratio').get('m') if val('eth_btc_ratio') else None
    if _v_ethbtc < TV('crypto_ethbtc_riskoff_narr'):
        if _eb_m is not None and _eb_m > 0.001:
            # 低位≠去风险: ETH/BTC 绝对水平低是 BTC dominance(数字黄金属性占优), 月线 ETH 在跑赢 = 风险偏好扩圈
            _c_narr.append(f'BTC 主导(ETH/BTC {_v_ethbtc:.4f} 低位)但月线 ETH 跑赢({_eb_m*1000:+.0f}‰)——数字黄金占优≠板块去风险, 风险偏好月线在扩圈')
        else:
            _c_narr.append('避险主导: ETH/BTC 走弱, BTC 相对抗跌(数字黄金叙事)')
    elif _v_ethbtc > TV('crypto_ethbtc_riskon_narr'): _c_narr.append('风险偏好主导: ETH/BTC 走强(Altcoin/风险资产叙事)')
if _v_etf_btc is not None:
    if _v_etf_btc > 0 and _etf_data.get('btc_cumsum', 0) > 0:
        _c_narr.append(f'机构化配置: BTC ETF 净流入(30日累计 ${_etf_data.get("btc_cumsum"):+.0f}M)')
    elif _v_etf_btc < 0:
        _c_narr.append('机构获利了结: BTC ETF 净流出')
if _c_stable.get('total_b') and _c_stable['total_b'] > TV('stablecoin_abundant'):
    _c_narr.append('流动性蓄水池充沛: 稳定币 >250B 待入场资金')
if _oc_txn:
    _c_txn_chg = _onchain_change('transactions')
    if _c_txn_chg is not None and _c_txn_chg > 5:
        _c_narr.append(f'链上活跃升温: 日交易数 {_oc_txn[-1][1]:,.0f} (+{_c_txn_chg:.0f}%)')
    elif _c_txn_chg is not None and _c_txn_chg < -5:
        _c_narr.append(f'链上活跃降温: 日交易数 {_oc_txn[-1][1]:,.0f} ({_c_txn_chg:+.0f}%)')
_c_narrative = ('；'.join(_c_narr)) if _c_narr else '数据不足, 无法判定主导叙事'
_c_narrative_main = _c_narr[0] if _c_narr else '叙事待观察'

# ===== 定价矛盾 (价格 vs 链上/资金面的背离) =====
_c_contra = []
if _oc_txn and _v_btc is not None:
    _c_txn_chg = _onchain_change('transactions')
    _c_btc_d = _btc_ch.get('d')
    if _c_txn_chg is not None and _c_btc_d is not None:
        if _c_btc_d > 2 and _c_txn_chg < -5:
            _c_contra.append({'type': 'price_vs_onchain', 'title': '价格涨但链上活跃度降',
                              'detail': f'BTC 日 {_c_btc_d:+.1f}% 但链上交易数 {_c_txn_chg:+.0f}%——价格与基本面背离, 上涨缺乏链上支撑(投机驱动)。'})
        elif _c_btc_d < -2 and _c_txn_chg > 5:
            _c_contra.append({'type': 'price_vs_onchain', 'title': '价格跌但链上活跃度升',
                              'detail': f'BTC 日 {_c_btc_d:+.1f}% 但链上交易数 {_c_txn_chg:+.0f}%——抛售伴随活跃度上升, 可能是底部换手/吸筹。'})
if _v_etf_btc is not None and _v_btc is not None:
    _c_btc_d = _btc_ch.get('d')
    if _c_btc_d is not None and _c_btc_d < -1 and _v_etf_btc > 0:
        _c_contra.append({'type': 'etf_vs_price', 'title': 'ETF 净流入但 BTC 下跌',
                          'detail': f'BTC ETF 今日 +${_v_etf_btc:.0f}M 但价格 {_c_btc_d:+.1f}%——机构在买、价格在跌: 散户/杠杆盘抛售 vs 机构承接。'})
if _c_funding is not None and _v_btc is not None:
    _c_btc_m = _btc_ch.get('m')
    if _c_btc_m is not None and _c_btc_m < 0 and _c_funding > 0.03:
        _c_contra.append({'type': 'funding_vs_price', 'title': '价格跌但多头杠杆仍拥挤',
                          'detail': f'BTC 月 {_c_btc_m:+.1f}% 但资金费率 {_c_funding:+.3f}% 仍为正——多头未投降, 潜在踩踏风险。'})
    elif _c_btc_m is not None and _c_btc_m > 0 and _c_funding < -0.03:
        _c_contra.append({'type': 'funding_vs_price', 'title': '价格涨但空头拥挤',
                          'detail': f'BTC 月 {_c_btc_m:+.1f}% 但资金费率 {_c_funding:+.3f}% 为负——空头被挤压, 反弹燃料仍在。'})
if _c_fng is not None and _v_btc is not None:
    _c_btc_m = _btc_ch.get('m')
    if _c_btc_m is not None and _c_btc_m > 5 and _c_fng < 35:
        _c_contra.append({'type': 'sentiment_vs_price', 'title': '价格涨但情绪仍恐慌',
                          'detail': f'BTC 月 {_c_btc_m:+.1f}% 但恐慌贪婪指数仅 {_c_fng} ({_c_fng_label})——情绪滞后于价格, 上涨未获情绪确认。'})
_c_contra = _c_contra[:4]

# ===== 加密 regime v2: 多时间尺度 + 板块内部一致性 + macroSignal 交叉验证 (2026-09-01) =====
# 原则(方法论): 单周是噪音, 月/季趋势才是信号; regime 必须与同板块流动性/情绪一致;
#               且与 macroSignal 的 crypto 判定交叉验证 (避免"板块标签时滞"陷阱)
_c_score = 0
_c_regime_pts = []
_c_btc_w = _btc_ch.get('w')
# ① 趋势主信号: 月/半年变化 (权重 2 — "趋势才是信号")
_c_btc_m = _btc_ch.get('m')
if _c_btc_m is not None:
    if _c_btc_m < -5: _c_score += 2; _c_regime_pts.append(f'BTC 月 {_c_btc_m:+.0f}% 下跌(趋势转弱)')
    elif _c_btc_m > 5: _c_score -= 2; _c_regime_pts.append(f'BTC 月 {_c_btc_m:+.0f}% 上涨(趋势偏强)')
# ② 周度噪音 (权重 1 — 仅作修正, 不主导)
if _c_btc_w is not None:
    if _c_btc_w < -5: _c_score += 1
    elif _c_btc_w > 5: _c_score -= 1
# ③ ETH/BTC 月趋势: ETH 跑赢 = 风险偏好扩圈 (权重 1; 不用当前值判方向, 避免"强弱比误读成方向")
_eb_m = tfm('eth_btc_ratio').get('m') if val('eth_btc_ratio') else None
if _eb_m is not None:
    if _eb_m < -0.001: _c_score += 1; _c_regime_pts.append(f'ETH/BTC 月 {_eb_m*1000:+.1f}‰ 走弱(避险占优)')
    elif _eb_m > 0.001: _c_score -= 1; _c_regime_pts.append(f'ETH/BTC 月 {_eb_m*1000:+.1f}‰ 走强(风险偏好扩圈)')
# ④ 板块内部一致性: 流动性水位 (稳定币蓄水池/杠杆情绪/贪婪指数) — 标签不得与"水位"自相矛盾 (权重 1)
if _c_liq_state == '充裕': _c_score -= 1; _c_regime_pts.append('流动性充裕(稳定币蓄水池/情绪健康)')
elif _c_liq_state == '收缩': _c_score += 1; _c_regime_pts.append('流动性收缩(蓄水池偏薄/恐慌)')
# ⑤ macroSignal 交叉验证: 宏观信号层对加密的判定 (避免板块间更新不同步)
if any('crypto' in (x.get('id') or '') for x in (MS.get('divergence') or [])):
    _c_score -= 1
    _c_regime_pts.append('macroSignal 交叉验证: 加密由背离转扩圈确认')
# ⑥ ETF 流量 (日度, 权重 1 — 机构边际动向)
if _v_etf_btc is not None:
    if _v_etf_btc < 0: _c_score += 1          # ETF 净流出=机构撤退
    elif _v_etf_btc > 0: _c_score -= 1

_crypto_signal = 'risk-off' if _c_score >= 2 else ('risk-on' if _c_score <= -2 else 'mixed')
_crypto_label = {
    'risk-off': '去风险(趋势转弱/水位收缩)',
    'risk-on': '风险偏好扩圈(月线确认)',
    'mixed': '震荡(趋势与水位背离, 待方向确认)',
}[_crypto_signal]
_crypto_regime_note = ' · '.join(_c_regime_pts) if _c_regime_pts else '数据不足'
DATA['crypto'] = {
    'regime': {
        'label': _crypto_label,
        'signal': _crypto_signal, 'confidence': _confidence(_crypto_signal, _v_btc is not None, _v_etf_btc is not None, _v_ethbtc is not None),
        'description': f'BTC ${comma(_v_btc,0) if _v_btc else "—"} · ETH ${comma(_v_eth,0) if _v_eth else "—"}'
            + (f' · ETH/BTC {_v_ethbtc:.4f}' if _v_ethbtc else '')
            + f'。判定依据(多时间尺度+板块内水位+macroSignal交叉验证): {_crypto_regime_note}。',
    },
    'keySignals': [s for s in [
        ({'title': f'BTC {_btc_ch.get("w", "—")} 周变动', 'meaning': 'BTC 是加密市场的 beta，其方向决定整个板块的风险偏好基调。', 'direction': dir_of(_btc_ch.get('w'))} if _btc_ch.get('w') is not None else None),
        ({'title': f'ETH/BTC {_v_ethbtc:.4f}', 'meaning': 'ETH 相对 BTC 的强弱。比率上行=资金偏好高贝塔(ETH)，下行=避险(BTC dominance)。' if _v_ethbtc else '', 'direction': 'up' if (_v_ethbtc and _v_ethbtc > TV('crypto_ethbtc_score_high')) else 'down'} if _v_ethbtc else None),
        ({'title': f'BTC ETF {"净流入" if (_v_etf_btc and _v_etf_btc > 0) else "净流出" if _v_etf_btc else "暂无"} ${abs(_v_etf_btc):.0f}M' if _v_etf_btc is not None else 'BTC ETF 流量数据获取中', 'meaning': '现货 ETF 持续流入=机构配置需求，流出=获利了结或风险规避。', 'direction': 'bullish' if (_v_etf_btc and _v_etf_btc > 0) else ('bearish' if (_v_etf_btc and _v_etf_btc < 0) else 'mixed')} if _v_etf_btc is not None else None),
    ] if s],
    'metrics': [
        m for m in [
            {'label':'Bitcoin (BTC)','value':('$'+comma(_v_btc,0) if _v_btc else '—'),'change':ret(_btc_ch.get('d')),'dir':dir_of(_btc_ch.get('d')),'tag':'BTC','percentile':pct('btc') if _v_btc else 50,
             'signal':dir_of(_btc_ch.get('w')),'meaning':f'加密市场总市值锚定, 近一年 {pct("btc")} 分位',
             'changes':{k:ret(_btc_ch.get(k)) for k in ('d','w','m','h6')},'sparkline':series30('btc')},
            {'label':'Ethereum (ETH)','value':('$'+comma(_v_eth,0) if _v_eth else '—'),'change':ret(_eth_ch.get('d')),'dir':dir_of(_eth_ch.get('d')),'tag':'ETH','percentile':pct('eth') if _v_eth else 50,
             'signal':dir_of(_eth_ch.get('w')),'meaning':f'Smart Contract 平台龙头, 近一年 {pct("eth")} 分位',
             'changes':{k:ret(_eth_ch.get(k)) for k in ('d','w','m','h6')},'sparkline':series30('eth')},
            {'label':'ETH/BTC 比率','value':(f'{_v_ethbtc:.5f}' if _v_ethbtc else '—'),
             'change':pctpt(tfm('eth_btc_ratio')['d']) if val('eth_btc_ratio') else '—',
             'dir':dir_of(tfm('eth_btc_ratio')['d']) if val('eth_btc_ratio') else 'neutral',
             'tag':'Ratio','percentile':pct('eth_btc_ratio') if _v_ethbtc else 50,
             'signal':'bullish' if (_v_ethbtc and _v_ethbtc > TV('crypto_ethbtc_score_high')) else ('bearish' if (_v_ethbtc and _v_ethbtc < TV('crypto_ethbtc_score_low')) else 'mixed'),
             'meaning':'ETH 相对 BTC 强弱 · >0.05=ETH强势区间 · <0.04=BTC极度主导',
             'changes':{k:(round(tfm('eth_btc_ratio').get(k)*100,3) if tfm('eth_btc_ratio').get(k) is not None else '—') for k in ('d','w','m','h6')},
             'sparkline':series30('eth_btc_ratio')},
            {'label':'BTC ETF 净流(日)','value':(f'{_v_etf_btc:+,.0f}M$' if _v_etf_btc is not None else '—'),
             'change':(f'{_v_etf_btc:+,.0f}M' if _v_etf_btc is not None else '—'),
             'dir':'up' if (_v_etf_btc and _v_etf_btc>0) else ('down' if (_v_etf_btc and _v_etf_btc<0) else 'neutral'),
             'tag':'IBIT/FBTC等','percentile':None,
             'signal':'bullish' if (_v_etf_btc and _v_etf_btc>0) else ('bearish' if (_v_etf_btc and _v_etf_btc<0) else 'mixed'),
             'meaning':f'近30日累计 {_etf_data.get("btc_cumsum","—"):+,.0f}M$' if _etf_data.get("btc_cumsum") is not None else '日度现货ETF净流入(百万美元)',
             'changes':{'d':'—','w':'—','m':'—','h6':'—'},'sparkline':[]},
            {'label':'ETH ETF 净流(日)','value':(f'{_v_etf_eth:+,.0f}M$' if _v_etf_eth is not None else '—'),
             'change':(f'{_v_etf_eth:+,.0f}M' if _v_etf_eth is not None else '—'),
             'dir':'up' if (_v_etf_eth and _v_etf_eth>0) else ('down' if (_v_etf_eth and _v_etf_eth<0) else 'neutral'),
             'tag':'ETHE/FETH等','percentile':None,
             'signal':'bullish' if (_v_etf_eth and _v_etf_eth>0) else ('bearish' if (_v_etf_eth and _v_etf_eth<0) else 'mixed'),
             'meaning':f'近30日累计 {_etf_data.get("eth_cumsum","—"):+,.0f}M$' if _etf_data.get("eth_cumsum") is not None else '日度现货ETF净流入(百万美元)',
             'changes':{'d':'—','w':'—','m':'—','h6':'—'},'sparkline':[]},
        ] if m
    ],
    # BTC vs ETH 归一化对比图
    'btcEthChart': _crypto_norm_chart(),
    # ETH/BTC 比率走势图
    'ethBtcChart': _ethbtc_chart(),
    # 黄金 vs BTC 走势对比图 + 一年滚动相关性 (2026-09-03 新增)
    'goldBtcChart': _gold_btc_chart(),
    'goldBtcCorr': _gold_btc_corr_chart(),
    # ETF 流量数据
    'etfFlows': _etf_data,
    # ===== 2026-08-14 新增: 流动性 / 主导叙事 / 定价矛盾 / 链上 =====
    'liquidity': {
        'label': _c_liq_label, 'score': _c_liq_score, 'state': _c_liq_state,
        'points': _c_liq_pts,
        'stablecoins': _c_stable,
        'fundingRate': _c_funding,
        'fng': _c_fng, 'fngLabel': _c_fng_label,
    },
    'narrative': {'main': _c_narrative_main, 'full': _c_narrative, 'parts': _c_narr},
    'contradictions': _c_contra,
    'onChain': {
        'labels': [d for d, _ in _oc_txn],
        'series': {
            '日交易数': [v for _, v in _oc_txn],
            '活跃地址': [v for _, v in _oc_active],
        },
        'txnLatest': (_oc_txn[-1][1] if _oc_txn else None),
        'txnChg': _onchain_change('transactions'),
        'activeLatest': (_oc_active[-1][1] if _oc_active else None),
        'activeChg': _onchain_change('active_addresses'),
        'volLatest': (_oc_vol[-1][1] if _oc_vol else None),
        'mcapLatest': (_oc_mcap[-1][1] if _oc_mcap else None),
    },
    'trendData': [
        {'name':'Bitcoin','unit':'%','current':('$'+comma(_v_btc,0) if _v_btc else '—'),
         'changes':{k:(round(_btc_ch[k],2) if _btc_ch.get(k) is not None else None) for k in ('d','w','m','h6')},
         'meaning':'数字黄金叙事 vs 风险资产 beta 的博弈'},
        {'name':'Ethereum','unit':'%','current':('$'+comma(_v_eth,0) if _v_eth else '—'),
         'changes':{k:(round(_eth_ch[k],2) if _eth_ch.get(k) is not None else None) for k in ('d','w','m','h6')},
         'meaning':'DeFi/NFT/AI 叙事驱动的周期性资产'},
        {'name':'ETH/BTC','unit':'%','current':(f'{_v_ethbtc:.5f}' if _v_ethbtc else '—'),
         'changes':{k:(round(tfm('eth_btc_ratio')[k]*100,3) if tfm('eth_btc_ratio').get(k) is not None else None) for k in ('d','w','m','h6')},
         'meaning':'Altcoin 季节性的核心指标'},
    ],
    'analystView': f'加密市场当前处于{_crypto_label}。'
        + (f' BTC ${comma(_v_btc,0)}' if _v_btc else '')
        + (f' / ETH ${comma(_v_eth,0)}' if _v_eth else '')
        + (f' (ETH/BTC {_v_ethbtc:.4f})' if _v_ethbtc else '')
        + f'。ETF 方面: BTC ETF {"持续净流入(机构配置)" if (_v_etf_btc and _v_etf_btc > 0) else "出现净流出(警惕)"}'
        + (f' · ETH ETF {"净流入" if (_v_etf_eth and _v_etf_eth > 0) else "净流出"}' if _v_etf_eth is not None else '')
        + '。分析框架: 加密兼具"数字黄金"(稀缺性/去中心化, 对实际利率与美元敏感)与"风险资产"(高 beta, 对流动性与风险偏好敏感)双重属性——'
        + '实际利率高位时作为风险资产被压缩、央行购金周期中作为黄金替代获支撑。'
        + '与纳指的相关性在流动性收紧时趋向 +1(risk-off 一锅端), 宽松时脱钩(alpha 行情); '
        + '当前若 BTC 显著落后 SPX, 属涨势广度背离(资金集中于 AI/mega-cap), 而非领先看空——交叉验证股票广度而非单边做空信号。',
    'whatToWatch': [
        {'trigger': f'BTC 突破 <span class="watch-threshold">$100K</span>', 'implication': '新一轮零售 FOMO + 机构 FOMO 共振起点', 'status': f'距离 {max(0,100000-(_v_btc or 0)):,.0f}' if _v_btc else '—'},
        {'trigger': f'ETH/BTC 跌破 <span class="watch-threshold">0.040</span>', 'implication': 'BTC dominance 极致, Altcoin 全面承压', 'status': f'当前 {_v_ethbtc:.4f}' if _v_ethbtc else '—'},
        {'trigger': 'BTC ETF 连续 <span class="watch-threshold">3日净流出</span>', 'implication': '机构获利了结信号, 可能引发连锁抛售', 'status': f'今日 {_v_etf_btc:+,.0f}M' if _v_etf_btc is not None else '—'},
    ],
}

print('[gen_datajs] crypto section OK', file=sys.stderr, flush=True)

# ---------- 矛盾信号面板 (macroSignal) ----------
def _ms_vals(key, n=None):
    """取序列最近 n 个数值 (优先 computed.series90 的纯值列表, 回退 raw_series 的 [date,value] 列表)"""
    arr = series90(key) if series90(key) else (RAW.get(key) or [])
    out = []
    for x in arr:
        if isinstance(x, (list, tuple)) and len(x) >= 2:
            try:
                v = float(x[1])
                if v == v:
                    out.append(v)
            except Exception:
                pass
        else:
            try:
                v = float(x)
                if v == v:
                    out.append(v)
            except Exception:
                pass
    if n:
        out = out[-n:]
    return out

def _ms_status(a):
    t = a.get('type')
    key = a.get('series')
    if t == 'curated' or not key:
        return 'curated', None, '策展标注 (无直接序列)'
    full = _ms_vals(key)
    if len(full) < 5:
        return 'unknown', None, '序列缺失/不足'
    n = a.get('window') or len(full)
    vals = full[-n:] if n else full
    if t in ('period_high',):
        last = vals[-1]; hi = max(vals)
        return ('on' if last >= hi * 0.999 else 'off'), round(last, 2), '当前 %.2f / 区间高 %.2f' % (last, hi)
    if t in ('trend_up', 'rising'):
        last = vals[-1]; mean = sum(vals) / len(vals)
        return ('on' if last > mean else 'off'), round(last, 2), '当前 %.2f vs 均值 %.2f' % (last, mean)
    if t == 'trend_down':
        last = vals[-1]; mean = sum(vals) / len(vals)
        return ('on' if last < mean else 'off'), round(last, 2), '当前 %.2f vs 均值 %.2f' % (last, mean)
    if t == 'mom_negative':
        # 序列相邻期水平差 (非农月增), 最新一期 < 0 = 转负
        chg = []
        for i in range(1, len(vals)):
            chg.append(vals[i] - vals[i - 1])
        if len(chg) < 1:
            return 'unknown', None, '样本不足'
        last = chg[-1]
        return ('on' if last < 0 else 'off'), round(last, 0), '最新月增 %+.0fK' % last
    if t == 'mom_accel':
        chg = []
        for i in range(1, len(vals)):
            if vals[i - 1]:
                chg.append((vals[i] - vals[i - 1]) / abs(vals[i - 1]))
        if len(chg) < 2:
            return 'unknown', None, '样本不足'
        on = chg[-1] > chg[-2]
        return ('on' if on else 'off'), round(chg[-1] * 100, 2), '最新环比 %.2f%% vs 前月 %.2f%%' % (chg[-1] * 100, chg[-2] * 100)
    if t == 'relative_lag':
        s = _ms_vals(key)[-n:] if n else _ms_vals(key)
        b = _ms_vals(a.get('vs'))[-n:] if n else _ms_vals(a.get('vs'))
        if len(s) < 5 or len(b) < 5:
            return 'unknown', None, '序列缺失'
        rs = (s[-1] - s[0]) / abs(s[0]) if s[0] else 0
        rb = (b[-1] - b[0]) / abs(b[0]) if b[0] else 0
        on = (rb > 0) and (rs < rb)
        return ('on' if on else 'off'), round((rs - rb) * 100, 2), 'BTC %.1f%% vs SPX %.1f%%' % (rs * 100, rb * 100)
    if t == 'bear_steep':
        v10 = _ms_vals(a.get('series'))[-n:] if n else _ms_vals(a.get('series'))
        v2 = _ms_vals(a.get('series2'))[-n:] if n else _ms_vals(a.get('series2'))
        if len(v10) < 5 or len(v2) < 5:
            return 'unknown', None, '序列缺失'
        sn = v10[-1] - v2[-1]; sp = v10[0] - v2[0]
        on = (sn > sp) and (v10[-1] > v10[0]) and (v2[-1] > v2[0])
        # sn 是百分点(如 0.33), 显示需换算为 bp —— 旧写法 %.0f 直接吃百分点 → 33bp 被显示成 "0bps"
        return ('on' if on else 'off'), round(sn, 1), '10Y-2Y 斜率 %.0fbps' % (sn * 100)
    return 'unknown', None, ''

_ms_anchors = []
_ms_status_map = {}
for _a in MS.get('anchors', []):
    _st, _val, _detail = _ms_status(_a)
    _rec = dict(_a); _rec['status'] = _st; _rec['value'] = _val; _rec['detail'] = _detail
    _ms_anchors.append(_rec)
    _ms_status_map[_a['id']] = _st

_ms_scenarios = []
for _sc in MS.get('scenarios', []):
    _trig = _sc.get('triggers', [])
    _on = sum(1 for _t in _trig if _ms_status_map.get(_t) == 'on')
    _tot = len(_trig)
    _ms_scenarios.append(dict(_sc))
    _ms_scenarios[-1].update({
        'triggeredCount': _on,
        'triggerTotal': _tot,
        'matchRatio': round(_on / _tot, 3) if _tot else 0.0,
        'fullTriggered': bool(_tot and _on == _tot),
        'triggerStatus': {_t: _ms_status_map.get(_t) for _t in _trig},
    })

# 情景排序 / 激活判定延后到主导矛盾确定之后执行 —— 排序需要一个"与主导矛盾同源"的平手裁决项,
# 否则两个尾部情景同样 N/N 时会退回列表顺序(隐式硬编码), 并可能与主导矛盾互相打脸。
# 见下方 "情景排序与激活" 段。

# ---------- 主导矛盾原型自动判定 (数据驱动) ----------
def _ms_composites():
    """由实时序列合成 5 维复合指标，用于从 archetypes[] 选出当前主导矛盾原型。"""
    _d10 = (tfm('dgs10') or {}).get('m') or 0      # 10Y 月变化 (百分点)
    _spx = (tfm('spx') or {}).get('m') or 0        # SPX 月变化 (%)
    _yld_up = _d10 > 0.05                           # 10Y 上行 > 5bp/月 = 债跌
    _eq_up = _spx > 0
    _disagreement = _yld_up and _eq_up             # 债跌 + 股涨 = 反向解读
    _cpi_on = _ms_status_map.get('cpi_accel') == 'on'
    # 核心CPI 环比%: 用水平序列末两点换算。
    # 旧代码取的是「指数点位月度差」再与 0 比大小 —— 既不是比率, 也使 'mod' 分支不可达
    # (not _infl_high 时必然走 'low'), inflation 实为二态。改为与 0.2% 阈值直接比较。
    _cpi_s = _ms_vals('core_cpi')
    _cpi_mom = round((_cpi_s[-1] / _cpi_s[-2] - 1) * 100, 3) if (len(_cpi_s) >= 2 and _cpi_s[-2]) else None
    if _cpi_mom is None:
        _inflation = 'high' if _cpi_on else 'low'
    elif _cpi_on or _cpi_mom > 0.20:
        _inflation = 'high'
    elif _cpi_mom < 0.15:
        _inflation = 'low'
    else:
        _inflation = 'mod'
    _eq_down = _spx < 0
    _credit_on = _ms_status_map.get('credit_widen') == 'on'
    _growth_weak = _eq_down or _credit_on
    _growth_strong = (_spx > 1) and not _credit_on
    # SOFR-IORB 用共同交易日对齐后的利差, 避免 FOMC 决议日 IORB 先跳造成的伪利差污染评分
    _sofr_iorb = _sofr_iorb_gap if _sofr_iorb_gap is not None else ((val('sofr') or 0) - (val('iorb') or 0))
    _nl_m = (tfm('netliq') or {}).get('m')
    _liq_tight = (_sofr_iorb or 0) > 0.0001 or (_nl_m is not None and _nl_m < 0)
    _liq_easy = (_sofr_iorb or 0) < -0.0001
    _crypto_on = _ms_status_map.get('crypto_divergence') == 'on'
    _breadth_narrow = _crypto_on or _credit_on
    _breadth_broad = (not _breadth_narrow) and _spx > 0
    return {
        'disagreement': _disagreement,
        'yldUp': _yld_up,
        'eqUp': _eq_up,
        'yieldsHigh': _ms_status_map.get('yields_high') == 'on',  # 10Y 创区间新高: 长端已开始定价
        'creditStress': _credit_on,                               # 信用利差走阔: 压力扩散确认
        'cpiAccel': _cpi_on,                                      # 核心通胀环比再加速
        'inflation': _inflation,
        'growth': 'weak' if _growth_weak else ('strong' if _growth_strong else 'mod'),
        'liquidity': 'tight' if _liq_tight else ('easy' if _liq_easy else 'neutral'),
        'breadth': 'narrow' if _breadth_narrow else ('broad' if _breadth_broad else 'neutral'),
    }

_MS_COMP = _ms_composites()

def _ms_match(req, comp):
    """触发条件比对: 布尔项直接比真假, 字符串项(如 inflation='high')比标签。"""
    return req == comp

def _ms_scores():
    """原型匹配明细: {id: {matched,total,ratio,matchedKeys,missingKeys,full}}。
    按「匹配比例 + 是否全命中」评估, 而非原始命中数 —— 各原型条件数不同(1~4 条),
    用原始计数会让「1 条件全中」与「4 条件中 1」同分, 跨原型不可比。
    """
    _out = {}
    for _a in MS.get('archetypes', []):
        _trig = _a.get('trigger', {}) or {}
        _known = {k: v for k, v in _trig.items() if k in _MS_COMP}
        _matched = [k for k, v in _known.items() if _ms_match(v, _MS_COMP[k])]
        _missing = [k for k in _known if k not in _matched]
        _total = len(_known)
        _out[_a['id']] = {
            'matched': len(_matched),
            'total': _total,
            'ratio': round(len(_matched) / _total, 3) if _total else 0.0,
            'matchedKeys': _matched,
            'missingKeys': _missing,
            'full': bool(_total and len(_matched) == _total),
        }
    return _out

_MS_SCORES = _ms_scores()
_MS_ARCHS = MS.get('archetypes', [])
_PRIO = {'high': 3, 'normal': 2, 'low': 1}

def _arch_rank(a):
    """原型排序键: ① 全命中 ② 命中条数(证据数量) ③ 匹配比例 ④ 优先级 ⑤ 策展 rank 兜底。
    先比「全命中」保证部分命中的原型不会压过条件齐全的原型; 再比命中条数,
    使「2/2 命中」强于「1/1 命中」(两条独立确认 > 单条)。
    """
    s = _MS_SCORES.get(a['id'], {})
    return (1 if s.get('full') else 0, s.get('matched', 0), s.get('ratio', 0),
            _PRIO.get(a.get('priority', 'normal'), 2), -int(a.get('rank', 99)))

# 主竞赛仅在「条件全部命中」的原型中进行; calm_goldilocks 条件最宽松, 排除在外,
# 只在没有任何原型全命中时作为低张力基准回退。
_MS_NON_CALM = [x for x in _MS_ARCHS if x['id'] != 'calm_goldilocks']
_MS_RANKED = sorted(_MS_NON_CALM, key=_arch_rank, reverse=True)
_MS_BEST = _MS_RANKED[0] if (_MS_RANKED and _MS_SCORES.get(_MS_RANKED[0]['id'], {}).get('full')) else None
_MS_RUNNER = _MS_RANKED[1] if _MS_BEST and len(_MS_RANKED) > 1 else None
if _MS_BEST is None:
    _calm = next((x for x in _MS_ARCHS if x['id'] == 'calm_goldilocks'), None)
    if _calm and _MS_SCORES.get('calm_goldilocks', {}).get('full'):
        _MS_BEST = _calm
    # 全部未全命中且无 calm -> 保持 None, 回退策展 dominant

# ---------- 情景排序与激活 (依赖主导矛盾, 故置于其后) ----------
# 排序键: ① 条件全部满足 ② 与主导矛盾同源 ③ 尾部情景优先于基准 ④ 触发比例 ⑤ 触发数
# 旧实现按列表顺序先检查 baseline 并 break —— 基准情景只要自身 N/N 就抢占 activeScenario,
# 即使尾部情景同样 N/N, 面板会出现「主导矛盾=通胀再燃 / 情景判定=金发姑娘」的自相矛盾。
# 现规则: (a) 只有「条件全部满足」才算达成, 否则返回空并由前端呈现"未达成 + 最接近者";
#         (b) 同为达成时优先与主导矛盾同源的情景(原型↔情景的对应关系写在 macro_signal.json 的 archetype.scenarioId),
#             使两层判定不会互相打脸; (c) 仍并列时由列表顺序兜底, 但并列项会经 scenarioMeta.fullIds 显式暴露, 可审计。
_MS_ARCH2SC = {_a['id']: _a['scenarioId'] for _a in _MS_ARCHS if _a.get('scenarioId')}
_dom_sc_id = _MS_ARCH2SC.get(_MS_BEST['id']) if _MS_BEST else None

def _sc_rank(s):
    return (1 if s.get('fullTriggered') else 0,
            1 if (s.get('id') == _dom_sc_id) else 0,
            0 if s.get('baseline') else 1,
            s.get('matchRatio', 0), s.get('triggeredCount', 0))

_ms_ranked = sorted(_ms_scenarios, key=_sc_rank, reverse=True)
_ms_best_sc = _ms_ranked[0] if _ms_ranked else None
# 只有「条件全部满足」才判定为当前情景; 否则返回 None, 前端按"未达成 + 最接近者"呈现
_ms_active = _ms_best_sc['id'] if (_ms_best_sc and _ms_best_sc.get('fullTriggered')) else None
_ms_near = _ms_best_sc['id'] if _ms_best_sc else None
# 全部达成的情景 id (可 >1, 表示多个路径同时满足阈值; 前端据此标注"并列")
_ms_full_ids = [s['id'] for s in _ms_ranked if s.get('fullTriggered')]

if MS.get('manualOverride') and MS.get('dominant'):
    _MS_DOMINANT = MS['dominant']; _MS_SOURCE = 'override'
elif _MS_BEST:
    _MS_DOMINANT = {_k: _MS_BEST[_k] for _k in ('title', 'keyTension', 'body') if _k in _MS_BEST}
    # 结构化字段 (结论 / 逻辑链 / 确认点 / 证伪点) 供前端突出重点; 缺失时前端自动降级为纯长文
    for _k in ('core', 'chain', 'confirm', 'falsify'):
        if _MS_BEST.get(_k):
            _MS_DOMINANT[_k] = _MS_BEST[_k]
    _MS_SOURCE = 'auto'
else:
    _MS_DOMINANT = MS.get('dominant', {}); _MS_SOURCE = 'curated'

DATA['macroSignal'] = {
    'asOf': MS.get('asOf'),
    'curatedDate': MS.get('curatedDate'),
    'method': MS.get('method'),
    'dominant': _MS_DOMINANT,
    'dominantMeta': {
        'source': _MS_SOURCE,
        'archetypeId': (_MS_BEST['id'] if _MS_BEST else None),
        'archetypeTitle': (_MS_BEST.get('title') if _MS_BEST else None),
        'priority': (_MS_BEST.get('priority') if _MS_BEST else None),
        'composites': _MS_COMP,
        # 全原型匹配明细 (matched/total/ratio/matchedKeys/missingKeys/full) —— 判定过程可审计
        'archetypeScores': _MS_SCORES,
        'runnerUpId': (_MS_RUNNER['id'] if (_MS_BEST and _MS_RUNNER) else None),
        'runnerUpScore': (_MS_SCORES.get(_MS_RUNNER['id']) if (_MS_BEST and _MS_RUNNER) else None),
    },
    'scenarioMeta': {
        'activeId': _ms_active,
        'nearestId': _ms_near,
        'basis': ('无情景条件全部满足, 展示最接近者' if not _ms_active
                  else (('尾部情景条件全部满足' if not _ms_best_sc.get('baseline') else '基准情景条件全部满足')
                        + ('，且与主导矛盾同源' if (_ms_best_sc.get('id') == _dom_sc_id) else '')
                        + ('；另有 %d 个情景同样达成' % (len(_ms_full_ids) - 1) if len(_ms_full_ids) > 1 else ''))),
        'sameSourceAsDominant': bool(_ms_active and _ms_best_sc and _ms_best_sc.get('id') == _dom_sc_id),
        'fullIds': _ms_full_ids,
        'ranked': [{'id': _s['id'], 'label': _s.get('label'), 'baseline': bool(_s.get('baseline')),
                    'triggered': _s['triggeredCount'], 'total': _s['triggerTotal'],
                    'ratio': _s['matchRatio'], 'full': _s['fullTriggered'],
                    'sameSourceAsDominant': bool(_s['id'] == _dom_sc_id)} for _s in _ms_ranked],
    },
    'consensus': MS.get('consensus', []),
    'divergence': MS.get('divergence', []),
    'scenarios': _ms_scenarios,
    'anchors': _ms_anchors,
    'activeScenario': _ms_active,
}
print('[gen_datajs] macroSignal OK (dominant=%s/%s%s, scenario=%s/%s, full=%s)'
      % (_MS_SOURCE, (_MS_BEST['id'] if _MS_BEST else 'curated'),
         ('(+%s)' % _MS_RUNNER['id']) if _MS_RUNNER else '',
         _ms_active, _ms_near, ','.join(_ms_full_ids) or '-'),
      file=sys.stderr, flush=True)

# ==================== 市场定位 (谁在动 / 定价到什么程度) ====================
# P0-P1: CFTC 投机净持仓(谁) + 期限溢价 ACM(10Y拆解) + SLOOS(信贷领先) + NFCI分项(压力定位)
#      + 家庭净资产/银行信贷(实体传导)。数据来自 positioning.json (build_data.py 抓取)
print('[gen_datajs] generating marketPositioning section...', file=sys.stderr, flush=True)

_MPOS = {}
try:
    _MPOS = json.load(open(SCRIPT_DIR / 'positioning.json', encoding='utf-8'))
    print('[gen_datajs] loaded positioning.json', file=sys.stderr, flush=True)
except Exception:
    print('[gen_datajs] positioning.json 缺失, 市场定位面板留空', file=sys.stderr, flush=True)

# ---- CFTC 持仓: 判断"谁在动 + 定价到什么程度" ----
_cftc_rows = []
_cftc_crowded = []
for _label, _c in (_MPOS.get('cftc') or {}).items():
    _net = _c.get('net'); _chg = _c.get('chg_net')
    if _net is None:
        continue
    _dir = 'long' if _net > 0 else 'short'
    _crowd = abs(_net) / max(_c.get('oi') or 1, 1)  # 净持仓占 OI 比例 = 拥挤度
    # 方向化周变化标签: 直接描述净头寸(空/多)本身的增减, 规避原始净变化符号歧义
    _chg_label = None
    if _chg is not None:
        _mag = f'{abs(_chg):,.0f}'
        if _dir == 'short':
            _chg_label = f'净空头周{"增" if _chg < 0 else "减"} {_mag} 手'
        else:
            _chg_label = f'净多头周{"增" if _chg > 0 else "减"} {_mag} 手'
    _row = {
        'asset': _label, 'note': _c.get('note', ''),
        'net': round(_net, 0), 'oi': _c.get('oi'),
        'chg': round(_chg, 0) if _chg is not None else None,
        'chgLabel': _chg_label,
        'dir': _dir, 'date': _c.get('date', ''),
        'crowding': round(_crowd * 100, 1),   # 净持仓/OI % = 单边拥挤度
    }
    _cftc_rows.append(_row)
    if _crowd > TV('cftc_crowd_legacy'):
        _cftc_crowded.append(f'{_label} 净持仓占 OI {_crowd*100:.0f}% (极端单边)')

# ---- CFTC 离散 COT (dealer/assetMgr/leveraged 三分法, P1) ----
# 用 CFTC TFF 官方报告细化"谁在动": 中介 vs 真实资金 vs 杠杆 (取代了 legacy 投机/套保二分)
_TFF_GLABEL = {'dealer': '交易商/中介', 'assetMgr': '资产管理/真实资金', 'leveraged': '杠杆基金'}
_cftc_disagg = []
_cftc_disagg_crowded = []
_cftc_disagg_movers = []
for _label, _c in (_MPOS.get('cftc_disagg') or {}).items():
    _groups_src = _c.get('groups') or {}
    _grows = []
    for _gk in ['dealer', 'assetMgr', 'leveraged']:
        _g = _groups_src.get(_gk)
        if not _g:
            continue
        _grows.append({'group': _gk, 'groupLabel': _TFF_GLABEL.get(_gk, _gk),
                       'net': _g.get('net'), 'chgNet': _g.get('chgNet'), 'pctOi': _g.get('pctOi')})
        if (_g.get('pctOi') is not None) and _g['pctOi'] > TV('cftc_crowd'):
            _cftc_disagg_crowded.append(f"{_label} · {_TFF_GLABEL.get(_gk, _gk)} 净持仓占 OI {_g['pctOi']:.0f}% (极端单边)")
    _mover = _c.get('mover')
    if _mover:
        _mg = next((x for x in _grows if x['group'] == _mover), None)
        if _mg:
            _mdir = '增持(net多头扩张)' if (_mg['chgNet'] or 0) >= 0 else '减持(net多头收缩)'
            _cftc_disagg_movers.append(f"{_label} 本周由 {_mg['groupLabel']} {_mdir} 主导")
    _cftc_disagg.append({'asset': _label, 'note': _c.get('note', ''), 'date': _c.get('date', ''),
                         'oi': _c.get('oi'), 'groups': _grows, 'mover': _mover})

# 显示顺序: 股指优先且 Nasdaq 100 紧随 E-mini S&P 500, 利率其次, 外汇最后
_CFTC_DISAGG_ORDER = ['E-mini S&P 500', 'Nasdaq 100', '10Y 美债期货', '2Y 美债期货', '欧元']
_cftc_disagg.sort(key=lambda c: _CFTC_DISAGG_ORDER.index(c['asset']) if c['asset'] in _CFTC_DISAGG_ORDER else 99)

# ---- 离散 COT 数据驱动解读 (规则化, 非固定叙事) ----
def _build_cftc_disagg_summary(disagg):
    if not disagg:
        return ''
    _bullets = []
    # 1) 逐合约: mover + 拥挤方
    for _c in disagg:
        _asset = _c['asset']
        _mover = _c.get('mover')
        _mover_label = None
        if _mover:
            _mg = next((g for g in _c.get('groups', []) if g['group'] == _mover), None)
            if _mg:
                _mover_label = _mg['groupLabel']
        _crowded_groups = [g['groupLabel'] for g in (_c.get('groups') or []) if (g.get('pctOi') or 0) > TV('cftc_crowd')]
        _seg = []
        if _mover_label:
            _seg.append(f'本周由 {_mover_label} 主导变动')
        if _crowded_groups:
            _seg.append(f"拥挤: {', '.join(_crowded_groups)}")
        if _seg:
            _bullets.append(f"{_asset}: {'; '.join(_seg)}")
    # 2) 跨资产结构 (rates / equity)
    _rates = [c for c in disagg if '美债期货' in c.get('asset', '')]
    _eqs = [c for c in disagg if any(x in c.get('asset', '') for x in ['S&P', 'Nasdaq'])]
    if _rates:
        _def = lambda c, k: next((g for g in c.get('groups', []) if g['group'] == k), None) or {}
        _lev_short_all = all((_def(c, 'leveraged').get('net') or 0) < 0 for c in _rates)
        _am_long_all = all((_def(c, 'assetMgr').get('net') or 0) > 0 for c in _rates)
        if _lev_short_all and _am_long_all:
            _bullets.append(f"利率曲线结构: {len(_rates)}个美债期货合约上，杠杆基金净卖出 vs 资产管理/真实资金净买入，呈现'陡峭化/宽松押注'结构")
        elif _lev_short_all:
            _bullets.append(f"利率曲线: 杠杆基金在 {len(_rates)} 个美债期货合约同步净卖出，做空方向一致")
        elif _am_long_all:
            _bullets.append(f"利率曲线: 真实资金在 {len(_rates)} 个美债期货合约同步净买入，承接杠杆空头")
    if _eqs:
        _def = lambda c, k: next((g for g in c.get('groups', []) if g['group'] == k), None) or {}
        _dealer_short_all = all((_def(c, 'dealer').get('net') or 0) < 0 for c in _eqs)
        _am_long_all = all((_def(c, 'assetMgr').get('net') or 0) > 0 for c in _eqs)
        if _dealer_short_all and _am_long_all:
            _bullets.append(f"股指期货结构: {len(_eqs)}个股指期货上，交易商/中介净做空、真实资金净做多，显示做市/对冲 vs 长期吸筹的分歧")
        # S&P 500 vs Nasdaq 100 对比(若两者都存在)
        _sp = next((c for c in _eqs if 'S&P' in c.get('asset', '')), None)
        _nq = next((c for c in _eqs if 'Nasdaq' in c.get('asset', '')), None)
        if _sp and _nq:
            _sp_lev = _def(_sp, 'leveraged'); _nq_lev = _def(_nq, 'leveraged')
            _sp_am = _def(_sp, 'assetMgr'); _nq_am = _def(_nq, 'assetMgr')
            if (_sp_lev.get('net', 0) < 0 and _nq_lev.get('net', 0) < 0 and
                _sp_am.get('net', 0) > 0 and _nq_am.get('net', 0) > 0):
                _nq_crowded = (_nq_lev.get('pctOi') or 0) > TV('cftc_crowd')
                _sp_crowded = (_sp_lev.get('pctOi') or 0) > TV('cftc_crowd')
                if _nq_crowded and not _sp_crowded:
                    _bullets.append("股指对比: S&P 500 与 Nasdaq 100 均为杠杆基金净空、真实资金净多；Nasdaq 杠杆空头更拥挤(>30% OI)，显示科技股投机分歧更大")
                elif _sp_crowded and not _nq_crowded:
                    _bullets.append("股指对比: 两大股指结构一致，但 S&P 500 杠杆空头更拥挤")
                else:
                    _bullets.append("股指对比: S&P 500 与 Nasdaq 100 均呈现杠杆基金净空 + 真实资金净多的镜像结构")
    return ' · '.join(_bullets)

_cftc_disagg_summary = _build_cftc_disagg_summary(_cftc_disagg)

# ---- 期限溢价 ACM: 拆解 10Y = 预期短端路径 + 期限溢价 ----
_TP = _MPOS.get('termPremium') or {}
_tp_val = _TP.get('value')
_10y_v_now = v_10y
_tp_text = ''
_tp_signal = 'neutral'
if _tp_val is not None and _10y_v_now is not None:
    _exp_path = round(_10y_v_now - _tp_val, 2)   # 隐含预期路径 ≈ 10Y - 期限溢价
    if _tp_val > TV('term_premium_high'): _tp_signal = 'bearish'; _tp_text = f'期限溢价 {_tp_val:.2f}% 偏高: 长端上行由供给/财政/久期风险驱动 (非纯政策预期) 〔模型假设: 此因果归因非数据实证〕'
    elif _tp_val < 0: _tp_signal = 'bullish'; _tp_text = f'期限溢价 {_tp_val:.2f}% 为负: 市场押注未来降息 + 宽松'
    else: _tp_text = f'期限溢价 {_tp_val:.2f}% 中性: 10Y 主要由政策路径预期驱动'
else:
    _exp_path = None

# ---- SLOOS: 银行信贷意愿 (领先信用周期) ----
_SL = _MPOS.get('sloos') or {}
_sloos_val = _SL.get('value')
_sloos_signal = 'neutral'; _sloos_text = 'SLOOS 数据缺失'
if _sloos_val is not None:
    if _sloos_val > TV('sloos_tighten'): _sloos_signal = 'bearish'; _sloos_text = f'SLOOS 收紧净占比 {_sloos_val:.0f}%: 银行大幅收紧信贷 → 领先信用收缩 2-4 季度'
    elif _sloos_val > TV('sloos_marginal'): _sloos_signal = 'mixed'; _sloos_text = f'SLOOS {_sloos_val:.0f}%: 边际收紧, 信贷周期转向观察期'
    else: _sloos_signal = 'bullish'; _sloos_text = f'SLOOS 净占比 {_sloos_val:.0f}%: 银行放宽信贷, 信用扩张周期延续'

# ---- NFCI 分项: 压力定位 ----
_nfci_parts = _MPOS.get('nfciParts') or {}
_nfci_rows = []
for _k, _c in _nfci_parts.items():
    _v = _c.get('value')
    if _v is None: continue
    _s = 'bearish' if _v > TV('nfci_stress') else ('mixed' if _v > 0 else 'bullish')
    _nfci_rows.append({'key': _c.get('label', _k), 'value': round(_v, 3), 'signal': _s,
                       'meaning': ('收紧/承压' if _v > TV('nfci_stress') else ('边际收紧' if _v > 0 else '宽松'))})

# ---- 家庭净资产 / 银行信贷 ----
_HNW = _MPOS.get('householdNetWorth') or {}
_BC = _MPOS.get('bankCredit') or {}

# 格式化拥挤状态: 最多展示 3 项并用 <br> 换行, 超出则"等 N 项"
def _fmt_crowded(items, prefix='触发: '):
    if not items:
        return '无'
    if len(items) <= 3:
        return prefix + '<br>'.join(items)
    return prefix + '<br>'.join(items[:3]) + f'<br>等 {len(items) - 3} 项'
_cftc_status = _fmt_crowded(_cftc_disagg_crowded, '触发: ') if _cftc_disagg_crowded else _fmt_crowded(_cftc_crowded, '触发(legacy): ')

DATA['marketPositioning'] = {
    'asOf': _MPOS.get('fetched_at'),
    'cftc': _cftc_rows,
    'cftcCrowded': _cftc_crowded,
    'cftcDisagg': _cftc_disagg,
    'cftcDisaggCrowded': _cftc_disagg_crowded,
    'cftcDisaggSummary': _cftc_disagg_summary,
    'termPremium': {'value': _tp_val, 'expPath': _exp_path, 'note': _TP.get('note', ''),
                    'modelAssumption': THRESHOLDS['term_premium_high'].get('modelAssumption', False),
                    'signal': _tp_signal, 'text': _tp_text, 'date': _TP.get('date')},
    'sloos': {'value': _sloos_val, 'signal': _sloos_signal, 'text': _sloos_text, 'date': _SL.get('date')},
    'nfciParts': _nfci_rows,
    'householdNetWorth': _HNW,
    'bankCredit': _BC,
    'whatToWatch': [
        {'trigger': 'CFTC 三类参与方净持仓占比 >30%', 'implication': '极端单边 = 拥挤交易, 反转风险上升', 'status': _cftc_status},
        {'trigger': '期限溢价突破 <span class="watch-threshold">1.0%</span>', 'implication': '财政/供给驱动长端, "higher for longer"强化', 'status': f'当前 {_tp_val:.2f}%' if _tp_val is not None else '—'},
        {'trigger': 'SLOOS 收紧 >20%', 'implication': '信贷收缩确认, 衰退概率显著上升', 'status': f'当前 {_sloos_val:.0f}%' if _sloos_val is not None else '—'},
    ],
    'analystView': (
        (('持仓面(离散三分法): ' + '；'.join(_cftc_disagg_movers) + '。') if _cftc_disagg_movers else
         ('持仓面: ' + ('、'.join(f'{r["asset"]} 投机净{"多" if r["dir"]=="long" else "空"} {r["net"]:+,.0f} 手' for r in _cftc_rows[:4]) if _cftc_rows else 'CFTC 数据暂缺') + '。'))
        + ('拥挤警示: ' + '；'.join(_cftc_disagg_crowded) + '。' if _cftc_disagg_crowded else ('拥挤警示: ' + '；'.join(_cftc_crowded) + '。' if _cftc_crowded else ''))
        + (_tp_text + '。' if _tp_text else '')
        + (_sloos_text + '。' if _sloos_text else '')
        + ('家庭净资产 $%sT / 银行信贷 $%sT 提供实体端锚。' % (_HNW.get('value'), _BC.get('value')) if _HNW.get('value') else '')
    ),

    # ===== 市场定位 → 资产传导机制 (2026-08-17) =====
    'transmissionMap': {
        'hub': '市场定位: 谁在动 (CFTC) × 为什么动 (期限溢价) × 到哪一步 (SLOOS) × 压力点 (NFCI)',
        'channels': [
            {'key': 'crowding', 'label': '通道A · 拥挤度', 'color': '#a32d2d',
             'desc': '净持仓极端 → 平仓踩踏/回补 → 价格反转'},
            {'key': 'premium', 'label': '通道B · 期限溢价', 'color': '#185FA5',
             'desc': '长端拆解 → 供给 vs 政策驱动 → 传导有效性'},
            {'key': 'credit', 'label': '通道C · 信贷周期', 'color': '#0F6E56',
             'desc': 'SLOOS/NFCI → 领先信用收缩 → 盈利下修'},
        ],
        'indicators': [
            {
                'tag': 'CFTC', 'name': 'CFTC 拥挤度', 'freq': '周',
                'channel': 'crowding', 'primary': '谁在动',
                'impact': [
                    {'asset': '标的期货', 'dir': 'up', 'when': '空头拥挤>30% + 转正', 'why': '空头回补 → 价格急涨 (轧空)'},
                    {'asset': '标的期货', 'dir': 'down', 'when': '多头拥挤>30% + 转负', 'why': '多头获利了结 → 踩踏'},
                    {'asset': '波动率', 'dir': 'up', 'when': '拥挤+反向变化', 'why': '回补引发跳跃, IV 抬升'},
                ],
                'longTerm': '拥挤度是反转信号的燃料: 极端单边 + 反向周变化 = 高赔率反转候选; 单边持续 = 趋势延续',
                'current': 'E-mini 空头拥挤 37% / 10Y 8.7% / 欧元 26%',
            },
            {
                'tag': 'TP', 'name': '期限溢价 ACM', 'freq': '日',
                'channel': 'premium', 'primary': '长端驱动',
                'impact': [
                    {'asset': '长债', 'dir': 'down', 'when': '溢价>0.5%', 'why': '供给/财政主导, 政策宽松难压长端'},
                    {'asset': '曲线交易', 'dir': 'up', 'when': '溢价>0.5%', 'why': '陡峭化交易赔率佳 (政策+溢价双升)'},
                    {'asset': '股票', 'dir': 'down', 'when': '溢价持续升', 'why': '久期风险溢价→估值分母↑'},
                ],
                'longTerm': '溢价高 = 财政供给主导 (结构性); 溢价低/负 = 政策预期主导 (可被降息修复)。判断长债多头/空头的赔率',
                'current': '0.83% (偏高, 供给驱动) · 隐含预期路径 3.80%',
            },
            {
                'tag': 'SLOOS', 'name': 'SLOOS 信贷意愿', 'freq': '季',
                'channel': 'credit', 'primary': '信贷领先器',
                'impact': [
                    {'asset': '股市', 'dir': 'down', 'when': '收紧>10%', 'why': '融资难→投资↓→盈利下修'},
                    {'asset': '高收益债', 'dir': 'down', 'when': '收紧>10%', 'why': '再融资困难→违约率↑'},
                    {'asset': '银行股', 'dir': 'down', 'when': '收紧>10%', 'why': '信贷需求↓+不良↑'},
                ],
                'longTerm': 'SLOOS 领先信用周期 2-4 季度, 是最早的衰退确认器之一; 收紧>20% 是衰退高概率区间',
                'current': '0% (放宽, 信贷扩张延续)',
            },
            {
                'tag': 'NFCI', 'name': 'NFCI 分项', 'freq': '周',
                'channel': 'credit', 'primary': '压力定位',
                'impact': [
                    {'asset': '高 beta', 'dir': 'down', 'when': '杠杆>0.2', 'why': '去杠杆抛售'},
                    {'asset': '风险偏好', 'dir': 'down', 'when': '风险市场转正', 'why': '系统性压力确认'},
                ],
                'longTerm': '杠杆分项是唯一"结构性"指标: 收紧=基金去杠杆, 常领先风险资产调整 2-4 周',
                'current': '杠杆 +0.04 边际收紧 / 风险市场 -0.62 宽松 / 信贷 -0.06 宽松',
            },
        ],
    },
}

# ===== CFTC 拥挤度反转信号 → 交易雷达候选 (2026-08-17) =====
# 规则: 空头拥挤>30% + 净空头周减(空头回补) → 做多候选;
#       多头拥挤>30% + 净多头周减(多头了结) → 回避/做空候选
_cftc_trades = []
for _r in _cftc_rows:
    _crowd = _r.get('crowding') or 0
    _chg = _r.get('chg')
    _net = _r.get('net') or 0
    _cl = _r.get('chgLabel') or ''
    if _chg is None:
        continue
    if _crowd > TV('cftc_trade_crowd') and _net < 0 and _chg > 0:
        _cftc_trades.append({
            'asset': f'{_r["asset"]} (CFTC 空头回补)', 'side': '做多',
            'thesis': f'投机净空 {abs(_net):,.0f} 手 (单边度 {_crowd:.0f}% 拥挤) 且{_cl}——空头开始回补, 极端拥挤提供反转燃料, 轧空概率上升。',
            'bet': f'赌拥挤空头回补: CFTC 净空极端 ({_crowd:.0f}%) 后净空头开始下降, 平仓力量推动价格向上修复',
            'verify': '①下周 CFTC 净空头继续收窄 ②标的反弹伴随持仓下降(确认回补) ③无新增宏观利空',
            'falsify': '①CFTC 净空头重新扩大 ②跌破回补起点(空头卷土重来) ③黑天鹅打断回补',
            'trigger': '净空头连续 2 周下降 + 单边度仍 >25%',
            'confidence': 'mid',
            'asymmetry': {'score': 3, 'note': '中性: 回补上行空间取决于拥挤度, 但若空头加码则反向',
                          'falsify': ['CFTC 净空头重新扩大', '价格跌破回补起点']},
            'evidenceFor': [f'净空 {abs(_net):,.0f} 手 ({_crowd:.0f}% 单边)', _cl],
            'evidenceAgainst': ['拥挤可维持 (趋势延续)', '回补可能已部分发生'],
            'exposures': {'growth': +1, 'haven': -1},
            'driver': 'cftc_short_squeeze', 'source': 'cftc_positioning',
            'falsifyRules': [], 'symbol': 'cftc',
        })
    elif _crowd > TV('cftc_trade_crowd') and _net > 0 and _chg < 0:
        _cftc_trades.append({
            'asset': f'{_r["asset"]} (CFTC 多头了结)', 'side': '回避/做空',
            'thesis': f'投机净多 {_net:,.0f} 手 (单边度 {_crowd:.0f}% 拥挤) 但{_cl}——多头开始离场, 拥挤的多头平仓是下跌燃料。',
            'bet': f'赌拥挤多头了结: CFTC 净多极端 ({_crowd:.0f}%) 后净多头开始下降, 获利盘离场压价格',
            'verify': '①下周 CFTC 净多头继续收窄 ②标的回落伴随持仓下降',
            'falsify': '①CFTC 净多头重新扩大 ②突破前高(新资金进场)',
            'trigger': '净多头连续 2 周下降 + 单边度仍 >25%',
            'confidence': 'mid',
            'asymmetry': {'score': 2, 'note': '中性偏负: 做空拥挤多头有踏空风险'},
            'evidenceFor': [f'净多 {_net:,.0f} 手 ({_crowd:.0f}% 单边)', _cl],
            'evidenceAgainst': ['拥挤多头可继续加码', '动量趋势可能延续'],
            'exposures': {'growth': -1, 'haven': +1},
            'driver': 'cftc_long_unwind', 'source': 'cftc_positioning',
            'falsifyRules': [], 'symbol': 'cftc',
        })
# CFTC 拥挤信号独立展示: 它来自持仓周报, 与日度价格扫描不同源、不同频率,
# 不混入 v5 评分候选与预测台账(否则会用不同采样频率的入场价结算, 制造假命中率)。
if _cftc_trades:
    DATA['tradeRadar']['positioningSignals'] = _cftc_trades
    print(f'[marketPositioning] CFTC 拥挤反转信号 → 交易雷达独立面板 {len(_cftc_trades)} 条', file=sys.stderr, flush=True)

print('[gen_datajs] marketPositioning section OK', file=sys.stderr, flush=True)

# ---------- 写出 data.js ----------
HEADER = """/* ============================================================
 * data.js — US Macro Observer (官方真实数据自动生成)
 * 由 scripts/gen_datajs.py 从 FRED / Treasury / NY Fed / Yahoo 真实数据生成
 * signal 字段: bullish=利多风险资产 / bearish=利空 / mixed=中性
 * percentile: 当前值近1年历史分位 (0-100)
 * 生成时间: %s
 * ============================================================\n */\n""" % datetime.datetime.now().strftime('%Y-%m-%d %H:%M')

# 归一 -0.0 → 0.0: Python 的 round(-0.04, 2) 产生 -0.0, json.dumps 原样写出 "-0.0",
# 前端渲染成 "-0.0%"/"-0.0bp"。对 float 而言 -0.0 == 0.0 为真, 按相等判断替换即可。
def _norm_neg_zero(o):
    if isinstance(o, dict):
        for k, v in o.items():
            if isinstance(v, float):
                if v == 0.0:
                    o[k] = 0.0
            else:
                _norm_neg_zero(v)
    elif isinstance(o, list):
        for i, v in enumerate(o):
            if isinstance(v, float):
                if v == 0.0:
                    o[i] = 0.0
            else:
                _norm_neg_zero(v)

# ============ 长周期配置雷达 allocationRadar (季度级, 与 tradeRadar 完全隔离) ============
# 设计: 四轴宏观状态机(增长/通胀/利率/流动性) → 状态合成 → 资产类别适配评分
# 证伪 = 状态切换(不是价格止损), 台账按季度结算, 支持超配/低配双向。
import json as _ar_json

_AR_PATH = SCRIPT_DIR / 'allocation_universe.json'
_AR = _ar_json.load(open(_AR_PATH, encoding='utf-8')) if _AR_PATH.exists() else {}
_ARH = int(_AR.get('horizonDays', 63))
_ARW = _AR.get('scoreWeights', {'regime': .45, 'valuation': .25, 'trend': .2, 'carry': .1})
_ARWS = sum(_ARW.values()) or 1.0
_ARMAXAGE = int((_AR.get('falsify') or {}).get('maxDataAgeDays', 60))
try:
    _qd = datetime.date.fromisoformat(GEN_DATE)
    _AR_QUARTER = '%dQ%d' % (_qd.year, (_qd.month - 1) // 3 + 1)
except Exception:
    _AR_QUARTER = GEN_DATE[:7]


def _ar_clamp(x, lo=0.0, hi=100.0):
    return max(lo, min(hi, x))


def _ar_flip(v, lo, hi, state, hi_state, lo_state):
    """给出状态翻转阈值: 当前态由高值定义则跌破 hi 作废, 由低值定义则升破 lo 作废;
    中性态取距离更近的一侧。返回 (阈值, 方向, 描述)。"""
    if v is None or lo is None or hi is None:
        return None
    if state == hi_state:
        return (hi, 'below', '回落至 ' + str(hi) + ' 以下')
    if state == lo_state:
        return (lo, 'above', '回升至 ' + str(lo) + ' 以上')
    return (hi, 'below', '升破 ' + str(hi)) if abs(hi - v) <= abs(v - lo) else (lo, 'above', '跌破 ' + str(lo))


def _ar_num(v, default=None):
    if v is None:
        return default
    try:
        return float(v)
    except (TypeError, ValueError):
        return default


def _ar_ret(key, window):
    """从原始序列取 window 日收益 %, 按日期就近。"""
    arr = _radar_series(key)
    if len(arr) <= window:
        return None
    base = arr[-window - 1][1]
    return (arr[-1][1] / base - 1) * 100 if base else None


def _ar_state_growth():
    th = (_AR['axes']['growth']['thresholds'] if 'growth' in _AR.get('axes', {}) else {})
    nfp = mom_level('payems')
    ur = _ar_num(val('unrate'))
    gdp_y = yoy('gdp_real')
    pmi = _ar_num(val('mfg_pmi'))
    ev = []
    votes = []
    if nfp is not None:
        s_ = 'expansion' if nfp >= th.get('nfpStrong', 150) else ('contraction' if nfp <= th.get('nfpWeak', 50) else 'slowdown')
        votes.append(s_)
        ev.append({'item': '非农月增', 'value': round(nfp), 'unit': '千人',
                   'state': s_, 'threshold': '%s/%s 千人' % (th.get('nfpWeak'), th.get('nfpStrong')),
                   'flip': _ar_flip(nfp, th.get('nfpWeak'), th.get('nfpStrong'), s_, 'expansion', 'contraction')})
    if ur is not None:
        s_ = 'contraction' if ur >= th.get('unrateHigh', 4.5) else ('expansion' if ur <= th.get('unrateLow', 3.8) else 'slowdown')
        votes.append(s_)
        ev.append({'item': '失业率', 'value': round(ur, 2), 'unit': '%', 'state': s_,
                   'threshold': '%s/%s' % (th.get('unrateLow'), th.get('unrateHigh')),
                   'flip': _ar_flip(ur, th.get('unrateLow'), th.get('unrateHigh'), s_, 'contraction', 'expansion')})
    if gdp_y is not None:
        s_ = 'expansion' if gdp_y >= th.get('gdpStrong', 2.5) else ('contraction' if gdp_y <= th.get('gdpWeak', 1.0) else 'slowdown')
        votes.append(s_)
        ev.append({'item': '实际GDP同比', 'value': round(gdp_y, 2), 'unit': '%', 'state': s_,
                   'threshold': '%s/%s' % (th.get('gdpWeak'), th.get('gdpStrong')),
                   'flip': _ar_flip(gdp_y, th.get('gdpWeak'), th.get('gdpStrong'), s_, 'expansion', 'contraction')})
    if pmi is not None:
        _pmi_stale = _radar_age(date_of('mfg_pmi') or GEN_DATE) > 60
        s_ = 'expansion' if pmi >= th.get('pmiStrong', 52) else ('contraction' if pmi <= th.get('pmiWeak', 48) else 'slowdown')
        if not _pmi_stale:  # 陈旧 PMI 只作证据展示, 不参与投票
            votes.append(s_)
        ev.append({'item': '制造业PMI', 'value': round(pmi, 1), 'unit': '', 'state': s_,
                   'threshold': '%s/%s' % (th.get('pmiWeak'), th.get('pmiStrong')),
                   'flip': _ar_flip(pmi, th.get('pmiWeak'), th.get('pmiStrong'), s_, 'expansion', 'contraction'),
                   'stale': _pmi_stale})
    order = ['expansion', 'slowdown', 'contraction']
    cnt = {k: votes.count(k) for k in order}
    status = max(order, key=lambda k: (cnt[k], -order.index(k))) if votes else 'slowdown'
    return {'status': status, 'label': (_AR['axes']['growth'].get('labels') or {}).get(status, status),
            'evidence': ev, 'votes': cnt, 'n': len(votes)}


def _ar_state_inflation():
    th = (_AR['axes']['inflation']['thresholds'] if 'inflation' in _AR.get('axes', {}) else {})
    checks = [('核心CPI同比', yoy('core_cpi'), th.get('coreHigh', 3.5), th.get('coreLow', 2.5)),
              ('核心PCE同比', yoy('core_pce'), th.get('pceHigh', 3.0), th.get('pceLow', 2.3)),
              ('超级核心同比', None, th.get('superHigh', 3.5), th.get('superLow', 2.5)),
              ('10Y盈亏平衡', _ar_num(val('bei10')), th.get('beiHigh', 2.6), th.get('beiLow', 2.2))]
    try:
        _sc = supercore_pce_yoy()
        if _sc:
            checks[2] = (checks[2][0], _sc[-1][1], checks[2][2], checks[2][3])
    except Exception:
        pass
    ev, votes = [], []
    for name, v, hi, lo in checks:
        if v is None:
            continue
        s_ = 'rising' if v >= hi else ('falling' if v <= lo else 'stable')
        votes.append(s_)
        ev.append({'item': name, 'value': round(v, 2), 'unit': '%', 'state': s_,
                   'threshold': '%s/%s' % (lo, hi),
                   'flip': _ar_flip(v, lo, hi, s_, 'rising', 'falling')})
    order = ['rising', 'stable', 'falling']
    cnt = {k: votes.count(k) for k in order}
    status = max(order, key=lambda k: (cnt[k], -order.index(k))) if votes else 'stable'
    return {'status': status, 'label': (_AR['axes']['inflation'].get('labels') or {}).get(status, status),
            'evidence': ev, 'votes': cnt, 'n': len(votes)}


def _ar_state_rates():
    th = (_AR['axes']['rates']['thresholds'] if 'rates' in _AR.get('axes', {}) else {})
    y10 = _ar_num(val('dgs10'))
    p10 = _ar_num(pct('dgs10'))
    curve = _ar_num(val('t10y3m'))
    m10 = _ar_num((tfm('dgs10') or {}).get('m'))
    ev = []
    if y10 is not None:
        _pst = 'tightening' if (p10 or 0) >= th.get('highPct', 80) else ('easing' if (p10 or 0) <= th.get('lowPct', 20) else 'neutral')
        ev.append({'item': '10Y国债分位', 'value': round(p10 or 0, 1), 'unit': '%分位',
                   'state': _pst, 'threshold': '分位%s/%s' % (th.get('lowPct'), th.get('highPct')),
                   'flip': _ar_flip(p10, th.get('lowPct'), th.get('highPct'), _pst, 'tightening', 'easing')})
    if curve is not None:
        _cst = 'easing' if curve < th.get('curveInv', 0) else 'tightening'
        ev.append({'item': '10Y-3M曲线', 'value': round(curve, 2), 'unit': '%',
                   'state': _cst, 'threshold': str(th.get('curveInv')),
                   'flip': (th.get('curveInv'), 'below' if _cst == 'tightening' else 'above',
                            ('回落至 %s 以下' if _cst == 'tightening' else '回升至 %s 以上') % th.get('curveInv'))})
    if m10 is not None:
        _mst = 'tightening' if m10 > th.get('riseBp', 15) / 100 else ('easing' if m10 < -th.get('riseBp', 15) / 100 else 'neutral')
        ev.append({'item': '10Y月变化', 'value': round(m10, 2), 'unit': 'pct',
                   'state': _mst, 'threshold': '+/-%sbp' % th.get('riseBp'),
                   'flip': _ar_flip(m10, -th.get('riseBp', 15) / 100, th.get('riseBp', 15) / 100, _mst, 'tightening', 'easing')})
    votes = [e['state'] for e in ev]
    status = max(['tightening', 'neutral', 'easing'], key=lambda k: votes.count(k)) if votes else 'neutral'
    return {'status': status, 'label': (_AR['axes']['rates'].get('labels') or {}).get(status, status),
            'evidence': ev, 'n': len(votes)}


def _ar_state_liquidity():
    th = (_AR['axes']['liquidity']['thresholds'] if 'liquidity' in _AR.get('axes', {}) else {})
    lpi = ((DATA.get('liquidity', {}).get('lpi') or {}).get('score'))
    nfci = _ar_num(val('nfci'))
    spread = None
    for _mm in DATA.get('liquidity', {}).get('metrics', []):
        if _mm.get('tag') == 'Spread':
            spread = _ar_num(str(_mm.get('value', '')).replace('bp', '').replace('+', ''))
    ev, votes = [], []
    if lpi is not None:
        s_ = 'tight' if lpi >= th.get('tightLpi', 6.5) else ('easy' if lpi <= th.get('easyLpi', 4.5) else 'neutral')
        votes.append(s_)
        ev.append({'item': 'LPI', 'value': round(lpi, 1), 'unit': '', 'state': s_,
                   'threshold': '%s/%s' % (th.get('easyLpi'), th.get('tightLpi')),
                   'flip': _ar_flip(lpi, th.get('easyLpi'), th.get('tightLpi'), s_, 'tight', 'easy')})
    if nfci is not None:
        s_ = 'tight' if nfci >= th.get('tightNfci', .3) else ('easy' if nfci <= th.get('easyNfci', -.5) else 'neutral')
        votes.append(s_)
        ev.append({'item': 'NFCI', 'value': round(nfci, 2), 'unit': '', 'state': s_,
                   'threshold': '%s/%s' % (th.get('easyNfci'), th.get('tightNfci')),
                   'flip': _ar_flip(nfci, th.get('easyNfci'), th.get('tightNfci'), s_, 'tight', 'easy')})
    if spread is not None:
        s_ = 'tight' if spread >= th.get('tightSpread', 3.0) else 'neutral'
        votes.append(s_)
        ev.append({'item': 'SOFR-IORB', 'value': round(spread, 1), 'unit': 'bp', 'state': s_,
                   'threshold': str(th.get('tightSpread')),
                   'flip': (th.get('tightSpread'), 'below', '回落至 %s bp 以下' % th.get('tightSpread')) if s_ == 'tight' else None})
    status = max(['tight', 'neutral', 'easy'], key=lambda k: votes.count(k)) if votes else 'neutral'
    return {'status': status, 'label': (_AR['axes']['liquidity'].get('labels') or {}).get(status, status),
            'evidence': ev, 'n': len(votes)}


_G = _ar_state_growth()
_I = _ar_state_inflation()
_R = _ar_state_rates()
_L = _ar_state_liquidity()

# --- 状态 → 四象限 (查表, 不写死) ---
_g, _i = _G['status'], _I['status']
_regime = 'mixed'
for _rid, _rm in (_AR.get('regimeMap') or {}).items():
    _gr, _ir = _rm.get('growth'), _rm.get('inflation')
    if _gr in ('any', _g) and _ir in ('any', _i):
        _regime = _rid
        break
# 兜底: 增长放缓但未另有匹配时归 slowdown
if _regime == 'mixed' and _g == 'slowdown':
    _regime = 'slowdown'
_RM = (_AR.get('regimeMap') or {}).get(_regime, {})
_REGIME_LABEL = _RM.get('label', _regime)

# --- 经济传导链: 机制文案来自配置源, 当前状态由四轴现算结果动态选句 ---
_ECL = _AR.get('economicLogic') or {}
_AR_AXES = {'growth': (_G, '增长'), 'inflation': (_I, '通胀'),
            'rates': (_R, '利率'), 'liquidity': (_L, '流动性')}

def _ar_axis_effect(ax):
    """返回某轴当前状态的机制说明 + 关键证据(值由序列现算, 非人工标签)。"""
    if ax not in _AR_AXES:
        return None
    _st, _name = _AR_AXES[ax]
    _eff = ((_ECL.get('axisEffects') or {}).get(ax) or {}).get(_st['status'])
    if not _eff:
        return None
    _ev = [{'item': e.get('item'), 'value': e.get('value'), 'unit': e.get('unit', '')}
           for e in _st.get('evidence', [])[:2] if e.get('value') is not None]
    return {'axis': ax, 'axisLabel': _name, 'state': _st['status'],
            'label': _st.get('label', _st['status']), 'effect': _eff, 'evidence': _ev}

_AR_ECON = {
    'modelAssumption': True,
    'regime': _regime, 'regimeLabel': _REGIME_LABEL,
    'narrative': '〔模型假设〕增长%s／通胀%s → %s：%s' % (
        _G.get('label', _G['status']), _I.get('label', _I['status']), _REGIME_LABEL,
        (_ECL.get('regimeNarrative') or {}).get(_regime, '当前象限的机制说明见配置源。')),
    'axes': [x for x in (_ar_axis_effect(a) for a in ('growth', 'inflation', 'rates', 'liquidity')) if x],
    'factorLabels': _ECL.get('factorLabels') or {},
    'note': '传导机制为策展的模型假设，按当前状态动态选句；评分、阈值与证伪距离均由序列现算。',
}

# --- 资产类别适配评分 ---
_bias = (_AR.get('classBias') or {}).get(_regime, {})
_rov = (_AR.get('rateOverlay') or {}).get(_R['status'], {})
_lov = (_AR.get('liqOverlay') or {}).get(_L['status'], {})
_proxies = _AR.get('classProxies') or {}
_alloc_rows = []
for _cls, _px in _proxies.items():
    _key = _px.get('key', '')
    _ser = _radar_series(_key)
    _m = _radar_metrics(_ser)
    if not _m:
        continue
    _age = _radar_age(_m['date'])
    # 估值分位: 高位=贵=低分; 低分位给高分(反向)
    _pctl = _m.get('pctl', 50)
    _val_score = _ar_clamp(100 - _pctl)
    # 趋势: 63日与126日收益合成
    _r63 = _ar_ret(_key, 63)
    _r126 = _ar_ret(_key, 126)
    _trend_base = (_r63 or 0) * .6 + (_r126 or 0) * .4
    _trend_score = _ar_clamp(50 + _trend_base * 2.5)
    # carry: 债券用收益率水平, 信用用利差反向, 其余中性
    _carry_score = 50.0
    if _cls == '利率债':
        _y = _ar_num(val('dgs10'))
        if _y is not None:
            _carry_score = _ar_clamp(_y / 6 * 100)
    elif _cls == '信用':
        _hy = _ar_num(val('hy'))
        if _hy is not None:
            _carry_score = _ar_clamp(100 - (_hy - 3) / 6 * 100)
    elif _cls == '黄金':
        _carry_score = 40.0  # 无息资产, 持有成本为负
        if (_R.get('status') == 'easing'):
            _carry_score = 60.0
    # 配置倾斜: regime bias(±2) + rate overlay(±1) + liq overlay(±1) → 0-100
    _tilt_raw = _ar_num(_bias.get(_cls), 0) + _ar_num(_rov.get(_cls), 0) + _ar_num(_lov.get(_cls), 0)
    _regime_score = _ar_clamp(50 + _tilt_raw / 4 * 100)
    _parts = {'regime': round(_regime_score, 1), 'valuation': round(_val_score, 1),
              'trend': round(_trend_score, 1), 'carry': round(_carry_score, 1)}
    _score = sum(_ARW.get(k, 0) * v for k, v in _parts.items()) / _ARWS
    _stance = 'overweight' if _score >= _AR.get('overweightCut', 62) else (
        'underweight' if _score <= _AR.get('underweightCut', 38) else 'neutral')
    # 证伪 = 状态切换阈值 (不是价格), 附当前距离。
    # 按资产类别绑定驱动轴: 债券/黄金→利率+通胀, 股/信用/加密→增长+流动性, 商品→通胀+增长, 美元→利率+流动性
    _AR_AXIS = {'利率债': ('rates', 'inflation'), '黄金': ('inflation', 'rates'),
                '信用': ('growth', 'liquidity'), '股票': ('growth', 'liquidity'),
                '加密': ('liquidity', 'growth'), '商品': ('inflation', 'growth'),
                '美元': ('rates', 'liquidity')}
    _AX_EV = {'growth': _G['evidence'], 'inflation': _I['evidence'],
              'rates': _R['evidence'], 'liquidity': _L['evidence']}
    _falsifiers = []
    for _ax in _AR_AXIS.get(_cls, ('growth', 'inflation')):
        for _e in _AX_EV.get(_ax, [])[:4]:
            _flip = _e.get('flip')
            if not _flip:
                continue
            _need, _dir, _desc = _flip
            _v = _ar_num(_e.get('value'))
            if _v is None or _need is None:
                continue
            _dist = abs(float(_need) - _v)
            _falsifiers.append({'axis': _ax, 'condition': _e['item'] + ' ' + _desc,
                                'current': _v, 'threshold': round(float(_need), 2),
                                'distance': round(_dist, 2), 'direction': _dir,
                                'unit': _e.get('unit', ''), 'state': _e.get('state', '')})
        if len(_falsifiers) >= 3:
            break
    _falsifiers.sort(key=lambda x: x['distance'])
    _falsifiers = _falsifiers[:3]
    # 经济解释: 资产→相关轴→当前状态→传导机制→评分归因→立场, 全部由配置源+现算状态拼出。
    _channel = (_ECL.get('assetChannels') or {}).get(_cls, {})
    _chain = [x for x in (_ar_axis_effect(a) for a in _channel.get('axes', [])) if x]
    _drivers = []
    for _fk, _fv in _parts.items():
        _w = _ARW.get(_fk, 0) / _ARWS
        _dv = round((_fv - 50) * _w, 2)
        _drivers.append({'factor': _fk, 'label': (_ECL.get('factorLabels') or {}).get(_fk, _fk),
                         'score': _fv, 'weight': round(_w, 3), 'contribution': _dv})
    _drivers.sort(key=lambda x: -abs(x['contribution']))
    _stance_word = ('超配' if _stance == 'overweight' else
                    ('低配' if _stance == 'underweight' else '中性'))
    _effect_txt = '；'.join(x['effect'] for x in _chain) or '关键轴证据不足，以横截面得分为主'
    _driver_txt = '、'.join('%s %+.1f分' % (x['label'], x['contribution']) for x in _drivers[:2])
    _rationale = {
        'modelAssumption': True, 'stance': _stance_word,
        'channel': _channel.get('channel', '宏观状态与估值／趋势共同作用'),
        'chain': _chain, 'drivers': _drivers,
        'text': ('〔模型假设〕%s：%s %s的传导渠道为「%s」；当前%s。评分归因：%s；综合 %.1f 分 → %s。'
                 % (_REGIME_LABEL,
                    (_ECL.get('regimeNarrative') or {}).get(_regime, '当前象限的机制说明见配置源。'),
                    _cls, _channel.get('channel', '宏观状态与估值／趋势'), _effect_txt,
                    _driver_txt, _score, _stance_word)),
    }
    _alloc_rows.append({
        'class': _cls, 'proxy': _px.get('name', _cls), 'key': _key,
        'stance': _stance, 'score': round(_score, 1), 'scoreParts': _parts,
        'tiltRaw': _tilt_raw,
        'valuationPct': round(_pctl, 0), 'r63': round(_r63, 2) if _r63 is not None else None,
        'r126': round(_r126, 2) if _r126 is not None else None,
        'entry': round(_m['last'], 4), 'entryDate': _m['date'], 'ageDays': _age,
        'stale': _age > _ARMAXAGE,
        'falsify': _falsifiers[:3],
        'rationale': _rationale,
    })

_alloc_rows.sort(key=lambda x: -x['score'])
_ows = [r for r in _alloc_rows if r['stance'] == 'overweight']
_uws = [r for r in _alloc_rows if r['stance'] == 'underweight']

# --- 季度台账: 用同一 proxy 序列在到期日结算, 超配/低配分别计分 ---
_AR_LEDGER = SCRIPT_DIR / 'allocation_ledger.json'
try:
    _AL = _ar_json.load(open(_AR_LEDGER, encoding='utf-8'))
except Exception:
    _AL = {'version': 1, 'snapshots': []}
_als = _AL.get('snapshots', [])
_ar_resolved = []
for _snap in _als:
    _ed = _snap.get('date', '')
    for _p in _snap.get('positions', []):
        if _p.get('resolved'):
            continue
        try:
            _due = (datetime.date.fromisoformat(_ed) + datetime.timedelta(days=_ARH)).isoformat()
        except Exception:
            continue
        if GEN_DATE < _due:
            continue
        _ser = dict(_radar_series(_p.get('key', '')))
        _future = [(d, v) for d, v in _ser.items() if d >= _due]
        _entry = _p.get('entry')
        if not _future or not _entry:
            continue
        _xd, _xv = _future[0]
        _ret = (_xv / _entry - 1) * 100
        _stance = _p.get('stance')
        _net = _ret if _stance == 'overweight' else (-_ret if _stance == 'underweight' else 0)
        _p['resolved'] = True
        _p['exitDate'] = _xd
        _p['exit'] = round(_xv, 4)
        _p['returnPct'] = round(_ret, 2)
        _p['scoreDelta'] = round(_net, 2)
        _p['outcome'] = 'hit' if _net > 0 else 'miss'
        _ar_resolved.append(_p)
# 同季度重跑替换, 不追加
_als = [sn for sn in _als if sn.get('quarter') != _AR_QUARTER]
_als.append({'date': GEN_DATE, 'quarter': _AR_QUARTER, 'regime': _regime,
             'positions': [dict(r, resolved=False, outcome='pending') for r in _alloc_rows]})
_keep_q = int(_AR.get('ledgerKeepQuarters', 12))
_als = _als[-_keep_q:]
_AL = {'version': 1, 'updatedAt': GEN_DATE, 'snapshots': _als}
try:
    with open(_AR_LEDGER, 'w', encoding='utf-8') as _f:
        _ar_json.dump(_AL, _f, ensure_ascii=False, indent=1)
except Exception as _e:
    print('[allocationRadar] 台账写入失败: %s' % _e, file=sys.stderr, flush=True)
_all_ar = [p for sn in _als for p in sn.get('positions', []) if p.get('resolved')]
_ar_hits = sum(1 for p in _all_ar if p.get('outcome') == 'hit')
_ar_track = {'asOf': GEN_DATE, 'resolved': len(_all_ar), 'hits': _ar_hits,
             'hitRate': round(_ar_hits / len(_all_ar) * 100, 1) if _all_ar else None,
             'avgScoreDelta': round(sum(p.get('scoreDelta', 0) for p in _all_ar) / len(_all_ar), 2) if _all_ar else None,
             'pending': sum(1 for sn in _als for p in sn.get('positions', []) if not p.get('resolved'))}

# --- 日频全量评分历史: 为 Δscore 检验留可回溯数据(配置层退出方向过滤的前提) ---
_AR_HIST_PATH = SCRIPT_DIR / 'allocation_score_history.json'
try:
    _AR_HIST = _ar_json.load(open(_AR_HIST_PATH, encoding='utf-8'))
    if not isinstance(_AR_HIST.get('snapshots'), list):
        raise ValueError('snapshots 不是列表')
except Exception:
    _AR_HIST = {'version': 1, 'keepDays': 500, 'snapshots': []}
_AR_HIST['version'] = 1
_AR_HIST['keepDays'] = int(_AR_HIST.get('keepDays', 500))
_AR_HIST['updatedAt'] = GEN_DATE
_AR_HIST['snapshots'] = [sn for sn in _AR_HIST['snapshots'] if sn.get('date') != GEN_DATE]
_prev_snap = next((sn for sn in reversed(_AR_HIST['snapshots']) if sn.get('date', '') < GEN_DATE), None)
_prev_scores = {p.get('class'): p.get('score') for p in (_prev_snap or {}).get('positions', [])}
_hist_rows = []
for _r in _alloc_rows:
    _prev_score = _prev_scores.get(_r['class'])
    _hist_rows.append({
        'class': _r['class'], 'proxy': _r['proxy'], 'key': _r['key'],
        'score': _r['score'], 'scoreParts': dict(_r['scoreParts']),
        'stance': _r['stance'], 'tiltRaw': _r['tiltRaw'],
        'delta': (round(_r['score'] - _prev_score, 1)
                  if isinstance(_prev_score, (int, float)) else None),
    })
_AR_HIST['snapshots'].append({'date': GEN_DATE, 'quarter': _AR_QUARTER,
                              'regime': _regime, 'positions': _hist_rows})
_AR_HIST['snapshots'] = _AR_HIST['snapshots'][-_AR_HIST['keepDays']:]
try:
    with open(_AR_HIST_PATH, 'w', encoding='utf-8') as _f:
        _ar_json.dump(_AR_HIST, _f, ensure_ascii=False, indent=1)
except Exception as _e:
    print('[allocationRadar] 评分历史写入失败: %s' % _e, file=sys.stderr, flush=True)

# --- 风险预算: 配置层在交叉场景只输出敞口上限, 不输出方向建议 ---
# 预注册规则(不随样本调参): 流动性紧×0.5、利率紧×0.8、增长收缩×0.8, 连乘下限 0.35。
# v2 回测只验证「降回撤」, 未验证 alpha; 因此这里明确标注 risk-only, 禁止接方向过滤。
def _ar_risk_budget():
    _cfg = _AR.get('riskBudget') or {}
    _cap = 1.0
    _factors = []
    if (_L.get('status') == 'tight'):
        _mult = float(_cfg.get('liqTightCap', 0.5))
        _cap *= _mult
        _factors.append('流动性紧 ×%g' % _mult)
    if (_R.get('status') == 'tightening'):
        _mult = float(_cfg.get('ratesTightCap', 0.8))
        _cap *= _mult
        _factors.append('利率紧 ×%g' % _mult)
    if (_G.get('status') == 'contraction'):
        _mult = float(_cfg.get('growthContractionCap', 0.8))
        _cap *= _mult
        _factors.append('增长收缩 ×%g' % _mult)
    _cap = max(float(_cfg.get('floor', 0.35)), round(_cap, 2))
    return {
        'cap': _cap,
        'label': ('正常' if _cap >= 0.8 else ('偏谨慎' if _cap >= 0.6 else '防守')),
        'scope': 'risk-only',
        'factors': _factors if _factors else ['无额外风险扣减'],
        'note': ('仅作为总敞口上限与风险档位；不用于选股方向，不替代交易雷达的入场/离场规则。'
                 '回测只支持降回撤，未证明有超额收益。'),
        'method': '按 allocation_universe.riskBudget 的预注册乘子连乘，下限取配置源 floor；不随样本调参。',
    }
_AR_RISK = _ar_risk_budget()

DATA['allocationRadar'] = {
    'asOf': GEN_DATE, 'horizonDays': _ARH,
    'summary': ('季度配置视角: 增长 %s / 通胀 %s / 利率 %s / 流动性 %s → %s; '
                '%s 类超配, %s 类低配。证伪条件为状态切换, 台账按 %d 日结算。'
                % (_G['label'], _I['label'], _R['label'], _L['label'], _REGIME_LABEL,
                   len(_ows), len(_uws), _ARH)),
    'axes': {'growth': _G, 'inflation': _I, 'rates': _R, 'liquidity': _L},
    'economicLogic': _AR_ECON,
    'riskBudget': _AR_RISK,
    'regime': _regime, 'regimeLabel': _REGIME_LABEL,
    'positions': _alloc_rows,
    'overweight': _ows, 'underweight': _uws,
    'trackRecord': _ar_track,
    'method': ('长周期配置雷达 v1: 四轴宏观状态由序列现算(增长/通胀/利率/流动性), '
               '查 regimeMap 得象限, 资产类别得分=偏置%s+估值%s+趋势%s+carry%s; '
               '证伪=状态阈值切换而非价格止损, 支持超配/低配双向。'
               '经济传导链见 economicLogic（模型假设，按当前四轴状态动态选句，非数据事实）。'
               '季度快照写入 allocation_ledger.json, 到期按同一序列结算; '
               '日频全量评分写入 allocation_score_history.json 供 Δscore 检验。'
               'riskBudget 仅为总敞口上限(risk-only), 不用于选股方向。不构成投资建议。'
               % tuple(round(_ARW.get(k, 0), 2) for k in ('regime', 'valuation', 'trend', 'carry'))),
    'note': ('证伪为宏观状态切换, 非价格止损; 季度级复盘, 与 5-10 日交易雷达台账完全隔离。'
             '季度 ID %s' % _AR_QUARTER),
}
print('[gen_datajs] allocationRadar OK (regime=%s, ow=%d, uw=%d, resolved=%d)'
      % (_regime, len(_ows), len(_uws), len(_all_ar)), file=sys.stderr, flush=True)

# =====================================================================
# 矛盾信号板块 v2 · 跨资产传导链（观测层）
# 数据契约: scripts/transmission_channels.json
# 只输出通道状态 / 张力对 / 断点，不输出方向建议或结论卡（影子期）。
# 所有分位由 date<=GEN_DATE 的序列现算；失效/滞后序列直接跳过，不用均值掩盖。
# =====================================================================
_TS_CFG = {}
try:
    _TS_CFG = _ar_json.load(open(SCRIPT_DIR / 'transmission_channels.json', encoding='utf-8'))
except Exception as _e:
    print('[transmission] 契约文件缺失/损坏: %s' % _e, file=sys.stderr, flush=True)

_TS_P = _TS_CFG.get('params') or {}
_TS_WINDOW = int(_TS_P.get('pctlWindow', 252))
_TS_MINHIST = int(_TS_P.get('minHistory', 60))
_TS_STALE = int(_TS_P.get('staleDays', 7))
_TS_SPLIT = float(_TS_P.get('splitSpread', 60))
_TS_STRESS = float(_TS_P.get('stressCut', 75))
_TS_CALM = float(_TS_P.get('calmCut', 25))
_TS_BREAK = float(_TS_P.get('breakCut', 50))
_TS_REVGAP = float(_TS_P.get('reverseGap', 25))
_TS_SERIES = {}


def _ts_rows(key):
    """取序列并裁到生成日；RAW 优先，computed.series90 回退。元素可能是 list/tuple。"""
    if key in _TS_SERIES:
        return _TS_SERIES[key]
    arr = RAW.get(key) or []
    if not arr:
        cv = C.get(key) or {}
        arr = cv.get('series90') or []
    rows = []
    for x in arr:
        if not isinstance(x, (list, tuple)) or len(x) < 2:
            continue
        d = str(x[0])
        if len(d) != 10 or d > GEN_DATE:
            continue
        try:
            v = float(x[1])
        except (TypeError, ValueError):
            continue
        if v == v:
            rows.append((d, v))
    _TS_SERIES[key] = rows
    return rows


def _ts_pctl(rows, idx=None):
    """252 日滚动分位；历史不足 minHistory 时返回 None，避免短序列冒充分位。"""
    if not rows:
        return None
    i = len(rows) - 1 if idx is None else idx
    lo = max(0, i - _TS_WINDOW + 1)
    win = [v for _, v in rows[lo:i + 1]]
    if len(win) < _TS_MINHIST:
        return None
    v = rows[i][1]
    return round(sum(1 for x in win if x <= v) / len(win) * 100, 1)


def _ts_indicator(key):
    rows = _ts_rows(key)
    if len(rows) < _TS_MINHIST:
        return None
    p = _ts_pctl(rows)
    if p is None:
        return None
    last_d, last_v = rows[-1]
    try:
        stale = (datetime.date.fromisoformat(GEN_DATE) - datetime.date.fromisoformat(last_d)).days
    except Exception:
        stale = None
    chg20 = None
    if len(rows) > 20 and rows[-21][1]:
        chg20 = round((last_v / rows[-21][1] - 1) * 100, 2)
    return {'key': key, 'date': last_d, 'value': round(last_v, 4), 'pctl': p,
            'chg20': chg20, 'staleDays': stale,
            'usable': stale is not None and stale <= _TS_STALE}


_TS_IND = {}


def _ts_get(key):
    if key not in _TS_IND:
        _TS_IND[key] = _ts_indicator(key)
    return _TS_IND[key]


def _ts_pressure(key, mode):
    """mode=raw 取原始分位；mode=stress 按指标 sign 转成压力分位。"""
    ind = _ts_get(key)
    if not ind or not ind['usable'] or ind['pctl'] is None:
        return None, None
    if mode == 'raw':
        return ind['pctl'], ind
    sign = 1
    for ch in (_TS_CFG.get('channels') or []):
        for d in (ch.get('indicators') or []):
            if d.get('key') == key:
                sign = int(d.get('sign', 1))
                break
    return (round(ind['pctl'] if sign > 0 else 100 - ind['pctl'], 1), ind)


def _ts_state(score, spread):
    if spread >= _TS_SPLIT:
        return 'split', '内部分化'
    if score >= _TS_STRESS:
        return 'stress', '高压'
    if score <= _TS_CALM:
        return 'calm', '低压'
    return 'neutral', '中性'


def _ts_channels():
    out = []
    for ch in (_TS_CFG.get('channels') or []):
        drivers = []
        for d in (ch.get('indicators') or []):
            ind = _ts_get(d.get('key'))
            if not ind or not ind['usable']:
                continue
            sign = int(d.get('sign', 1))
            pressure = round(ind['pctl'] if sign > 0 else 100 - ind['pctl'], 1)
            drivers.append({'key': d['key'], 'label': d.get('label', d['key']),
                            'value': ind['value'], 'pctl': ind['pctl'],
                            'pressure': pressure, 'chg20': ind['chg20'],
                            'date': ind['date'], 'sign': sign,
                            'direction': d.get('direction', '')})
        if not drivers:
            continue
        pressures = [d['pressure'] for d in drivers]
        score = round(sum(pressures) / len(pressures), 1)
        spread = round(max(pressures) - min(pressures), 1)
        st, stl = _ts_state(score, spread)
        drivers.sort(key=lambda x: -x['pressure'])
        out.append({'id': ch['id'], 'label': ch.get('label', ch['id']),
                    'state': st, 'stateLabel': stl, 'score': score, 'spread': spread,
                    'drivers': drivers, 'mechanism': ch.get('mechanism', ''),
                    'falsify': ch.get('falsify', ''), 'modelAssumption': True})
    return out


def _ts_pairs(items):
    out = []
    for t in (items or []):
        a, b = t.get('a') or {}, t.get('b') or {}
        pa, ia = _ts_pressure(a.get('key'), a.get('mode', 'raw'))
        pb, ib = _ts_pressure(b.get('key'), b.get('mode', 'raw'))
        if pa is None or pb is None:
            continue
        gap = round(pa - pb, 1)
        if gap < float(t.get('minGap', 30)):
            continue
        out.append({'id': t.get('id'), 'label': t.get('label', ''),
                    'a': a.get('label', a.get('key')), 'aPctl': pa,
                    'b': b.get('label', b.get('key')), 'bPctl': pb,
                    'gap': gap, 'interpretation': t.get('interpretation', ''),
                    'modelAssumption': True})
    return out


def _ts_chain_breaks(channels):
    by_id = {c['id']: c for c in channels}
    chain = _TS_CFG.get('chain') or []
    out = []
    for i in range(len(chain) - 1):
        a, b = chain[i], chain[i + 1]
        if a not in by_id or b not in by_id:
            continue
        sa, sb = by_id[a]['score'], by_id[b]['score']
        kind = None
        if sa >= _TS_STRESS and sb < _TS_BREAK:
            kind = '断点'
        elif sa >= _TS_STRESS and sb < _TS_STRESS:
            kind = '传导弱化'
        elif sb >= _TS_STRESS and sb - sa >= _TS_REVGAP:
            kind = '顺序反转（下游先动）'
        if not kind:
            continue
        out.append({'from': a, 'fromLabel': by_id[a]['label'],
                    'to': b, 'toLabel': by_id[b]['label'], 'kind': kind,
                    'upstream': sa, 'downstream': sb,
                    'meaning': ('下游未确认，属于当前主要矛盾' if kind == '断点'
                                else ('压力从下游先出现，链条顺序异常' if kind.startswith('顺序')
                                      else '传导仍在进行但衰减'))})
    return out


_TS_CHANNELS = _ts_channels()
_TS_TENSIONS = _ts_pairs(_TS_CFG.get('tensions'))
_TS_CONFIRMS = _ts_pairs(_TS_CFG.get('confirmations'))
_TS_BREAKS = _ts_chain_breaks(_TS_CHANNELS)
_TS_SHADOW = _TS_CFG.get('shadow') or {}
_TS_ENABLED = bool(_TS_CHANNELS)

# --- 影子期历史: 只落观测层, 供前瞻 5/20/60 日验证校准, 不生成结论卡 ---
_TS_HIST_PATH = SCRIPT_DIR / (_TS_SHADOW.get('historyFile') or 'transmission_state_history.json')
if _TS_ENABLED:
    try:
        _TS_HIST = _ar_json.load(open(_TS_HIST_PATH, encoding='utf-8'))
        if not isinstance(_TS_HIST.get('snapshots'), list):
            raise ValueError('snapshots 不是列表')
    except Exception:
        _TS_HIST = {'version': 1, 'keepDays': 500, 'shadowDays': int(_TS_SHADOW.get('days', 30)),
                    'conclusionEnabled': False, 'snapshots': []}
    _TS_HIST['version'] = 1
    _TS_HIST['keepDays'] = int(_TS_HIST.get('keepDays', 500))
    _TS_HIST['shadowDays'] = int(_TS_SHADOW.get('days', 30))
    _TS_HIST['conclusionEnabled'] = False
    _TS_HIST['updatedAt'] = GEN_DATE
    if not _TS_HIST.get('shadowStart'):
        _TS_HIST['shadowStart'] = GEN_DATE
    _TS_HIST['snapshots'] = [x for x in _TS_HIST['snapshots'] if x.get('date') != GEN_DATE]
    _TS_HIST['snapshots'].append({
        'date': GEN_DATE,
        'channels': [{'id': c['id'], 'score': c['score'], 'spread': c['spread'],
                      'state': c['state']} for c in _TS_CHANNELS],
        'breaks': [{'from': b['from'], 'to': b['to'], 'kind': b['kind'],
                    'upstream': b['upstream'], 'downstream': b['downstream']} for b in _TS_BREAKS],
        # 全字段快照：端点分位/稀有度/解读都落盘，避免"只存 gap 无法追溯张力何时消失"。
        'tensions': [{'id': t['id'], 'gap': t['gap'], 'a': t['a'], 'b': t['b'],
                      'aPctl': t['aPctl'], 'bPctl': t['bPctl'],
                      'interpretation': t['interpretation']} for t in _TS_TENSIONS],
    })
    _TS_HIST['snapshots'] = _TS_HIST['snapshots'][-_TS_HIST['keepDays']:]
    try:
        with open(_TS_HIST_PATH, 'w', encoding='utf-8') as _f:
            _ar_json.dump(_TS_HIST, _f, ensure_ascii=False, indent=1)
    except Exception as _e:
        print('[transmission] 影子历史写入失败: %s' % _e, file=sys.stderr, flush=True)

_TS_BREAK_LABEL = '、'.join(b['fromLabel'] + '→' + b['toLabel'] + ' ' + b['kind'] for b in _TS_BREAKS) or '未发现断点'
DATA['transmissionSignal'] = {
    'asOf': GEN_DATE,
    'enabled': _TS_ENABLED,
    'modelAssumption': True,
    'shadow': {'enabled': bool(_TS_SHADOW.get('enabled', True)),
               'days': int(_TS_SHADOW.get('days', 30)),
               'conclusionEnabled': False,
               'note': _TS_SHADOW.get('note', '')},
    'summary': ('%d 个通道现算压力分；%d 组张力达阈值；链条判定：%s。'
                '影子期只展示观测层，不生成方向结论。'
                % (len(_TS_CHANNELS), len(_TS_TENSIONS), _TS_BREAK_LABEL)),
    'chain': _TS_CFG.get('chain') or [],
    'chainNote': _TS_CFG.get('chainNote', ''),
    'validationStatus': (_TS_CFG.get('validation') or {}).get('status', 'pending'),
    'validationNote': (_TS_CFG.get('validation') or {}).get('decision', ''),
    'channels': _TS_CHANNELS,
    'tensions': _TS_TENSIONS,
    'confirmations': _TS_CONFIRMS,
    'breaks': _TS_BREAKS,
    'method': ('压力分=各指标 252 日分位按预注册符号等权均值；分化≥%g 判 split；'
               '上游≥%g 且下游<%g 记断点，上游≥%g 且下游<%g 记传导弱化，'
               '下游≥%g 且高于上游≥%g 记顺序反转。链条顺序与符号均为〔模型假设〕；'
               '滞后或缺失序列直接跳过，不参与均值。'
               % (_TS_SPLIT, _TS_STRESS, _TS_BREAK, _TS_STRESS, _TS_STRESS,
                  _TS_STRESS, _TS_REVGAP)),
    'note': ('不构成方向建议。断点假设需通过前瞻 5/20/60 日对照组验证后才可启用结论卡；'
             '当前处于影子期。'),
}
print('[gen_datajs] transmissionSignal OK (channels=%d, tensions=%d, breaks=%d)'
      % (len(_TS_CHANNELS), len(_TS_TENSIONS), len(_TS_BREAKS)), file=sys.stderr, flush=True)

# --- 验证证据档案: 预注册假设 / 对照组 / bootstrap CI / 证伪分解全量透传 ---
# 只搬证据, 不改任何结论; 新鲜度由「冻结参数 vs 当前参数」逐键比对得出,
# 参数一变即提示过期, 避免用旧回测给新参数背书。
_TS_VAL = _TS_CFG.get('validation') or {}
_TS_GSR = _TS_VAL.get('gapShrinkResult') or {}
_TS_FAL = _TS_VAL.get('falsification') or {}
_TS_EVI_P = _TS_VAL.get('evidenceParams') or {}
_TS_FROZEN_P = _TS_EVI_P.get('params') or {}
_TS_CUR_P = _TS_CFG.get('params') or {}
_TS_CHANGED_P = []
for _pk in sorted(set(list(_TS_FROZEN_P.keys()) + list(_TS_CUR_P.keys()))):
    _pv, _cv = _TS_FROZEN_P.get(_pk), _TS_CUR_P.get(_pk)
    if _pv != _cv:
        _TS_CHANGED_P.append({'key': _pk, 'evidence': _pv, 'current': _cv})
_TS_EVIDENCE_STALE = bool(_TS_CHANGED_P)
DATA['validationDossier'] = {
    'asOf': GEN_DATE,
    'evidenceDate': _TS_VAL.get('date', ''),
    'frozenAt': _TS_EVI_P.get('frozenAt', ''),
    'sampleWindow': _TS_GSR.get('window', ''),
    'status': _TS_VAL.get('status', 'pending'),
    'modelAssumption': True,
    'hypothesis': _TS_VAL.get('hypothesis', ''),
    'target': _TS_VAL.get('target', ''),
    'horizons': _TS_VAL.get('horizons', []),
    'controls': _TS_VAL.get('controls', {}),
    'passCriteria': _TS_VAL.get('passCriteria', []),
    'gapShrinkResult': _TS_GSR,
    'falsification': _TS_FAL,
    'decision': _TS_VAL.get('decision', ''),
    'next': _TS_VAL.get('next', ''),
    'freshness': {
        'stale': _TS_EVIDENCE_STALE,
        'changedParams': _TS_CHANGED_P,
        'note': ('证据参数已变更，下列检验结果仅代表冻结参数下的样本，'
                 '不得据此判断当前机制是否成立。' if _TS_EVIDENCE_STALE
                 else _TS_EVI_P.get('note', '证据参数与当前一致。')),
    },
}
print('[gen_datajs] validationDossier OK (status=%s, freshness=%s, changed=%d)'
      % (DATA['validationDossier']['status'],
         'stale' if _TS_EVIDENCE_STALE else 'fresh', len(_TS_CHANGED_P)),
      file=sys.stderr, flush=True)

# ===== 矛盾信号板块 v2: 由传导观测现算「主要矛盾 / 共识 / 分歧」三栏 =====
# 取代旧策展主导结论引擎的前端渲染; 全部字段源于 transmissionSignal, 只描述截面观测,
# 不生成方向结论。机制验证 status=mechanism-rejected, 前端须显式披露该边界。
def _st_by_id(_cid):
    for _c in _TS_CHANNELS:
        if _c['id'] == _cid:
            return _c
    return None


_TS_CH_BY_ID = {c['id']: c for c in _TS_CHANNELS}

# --- 主要矛盾: 两处断点 + 上游极端/下游未确认的通道对照 ---
_BREAK_ROWS = [{
    'fromLabel': b['fromLabel'], 'toLabel': b['toLabel'], 'kind': b['kind'],
    'upstream': b['upstream'], 'downstream': b['downstream'],
    'delta': round(b['downstream'] - b['upstream'], 1),
    'meaning': b['meaning'],
} for b in _TS_BREAKS]
_STRESS_CH = [c for c in _TS_CHANNELS if c['state'] == 'stress']
_SPLIT_CH = [c for c in _TS_CHANNELS if c['state'] == 'split']
_NEUTRAL_CH = [c for c in _TS_CHANNELS if c['state'] == 'neutral']
# 上游极端通道取压力分最高的若干个, 与断点下游形成对照
_UP_CH = sorted(_TS_CHANNELS, key=lambda c: -c['score'])[:6]
_primary = {
    'title': '上游压力极端，下游核心未确认',
    'breaks': _BREAK_ROWS,
    'breakCount': len(_BREAK_ROWS),
    'stressCount': len(_STRESS_CH),
    'channelCount': len(_TS_CHANNELS),
    'upstream': [{'id': c['id'], 'label': c['label'], 'score': c['score'],
                  'drivers': [{'label': d['label'], 'value': d['value']}
                              for d in c['drivers'][:3]]} for c in _UP_CH],
    'downstream': [{'id': c['id'], 'label': c['label'], 'score': c['score'],
                    'stateLabel': c['stateLabel']}
                   for c in (_NEUTRAL_CH + _SPLIT_CH)] or
                  [{'id': c['id'], 'label': c['label'], 'score': c['score'],
                    'stateLabel': c['stateLabel']}
                   for c in sorted(_TS_CHANNELS, key=lambda x: x['score'])[:2]],
    'note': '〔模型假设〕链条顺序为策展约定，非统计因果；「风险先在边缘释放」为机制假设，未获前瞻验证。',
}

# --- 共识: 唯一一致传导 + 高一致性通道 + 资金价格双紧 ---
_CONSENSUS = [{
    'id': c.get('id'), 'label': c.get('label'),
    'aPctl': c.get('aPctl'), 'bPctl': c.get('bPctl'),
    'text': (c.get('interpretation') or '两资产同向，属一致传导而非矛盾'),
} for c in _TS_CONFIRMS]
# 通道内一致性最高的（分化最小）作为"共识"证据
_COH = sorted(_TS_CHANNELS, key=lambda c: c['spread'])[:3]
_consensus_extra = [{
    'label': c['label'] + ' 内部一致',
    'text': ('%d 个驱动压力分落在 %.1f–%.1f，内部分化仅 %.1f'
             % (len(c['drivers']),
                min(d['pressure'] for d in c['drivers']),
                max(d['pressure'] for d in c['drivers']), c['spread'])),
} for c in _COH if c['drivers']]

# --- 分歧: 张力对（gap 降序）+ 通道内 split ---
_DIVERGENCE = [{
    'id': t.get('id'), 'label': t.get('label'), 'gap': t.get('gap'),
    'a': t.get('a'), 'aPctl': t.get('aPctl'),
    'b': t.get('b'), 'bPctl': t.get('bPctl'),
    'text': (t.get('interpretation') or ''),
    'modelAssumption': True,
} for t in sorted(_TS_TENSIONS, key=lambda x: -x['gap'])]
_split_extra = [{
    'id': c['id'], 'label': c['label'] + ' 内部撕裂', 'gap': c['spread'],
    'a': c['drivers'][0]['label'] if c['drivers'] else '',
    'aPctl': c['drivers'][0]['pressure'] if c['drivers'] else None,
    'b': c['drivers'][-1]['label'] if c['drivers'] else '',
    'bPctl': c['drivers'][-1]['pressure'] if c['drivers'] else None,
    'text': '通道内分化 %.1f，判为 split；均值掩盖了内部冲突。' % c['spread'],
    'modelAssumption': True,
} for c in _SPLIT_CH]

DATA['signalThesis'] = {
    'asOf': GEN_DATE,
    'source': 'transmissionSignal',
    'validationStatus': _TS_CFG.get('validation', {}).get('status', 'pending'),
    'mechanismRejected': (_TS_CFG.get('validation', {}).get('status') == 'mechanism-rejected'),
    'primaryContradiction': _primary,
    'consensus': _CONSENSUS,
    'consensusExtra': _consensus_extra,
    'divergence': _DIVERGENCE,
    'divergenceExtra': _split_extra,
    'scopeNote': ('本板块为观测层推导：只描述当前各资产「在定价什么、张力在哪」，'
                  '不构成方向结论或交易信号。断点收敛机制的前瞻验证未通过，'
                  '不写「压力将向下游传导」「边缘补跌核心」等方向句。'),
    'falsifiers': [
        '若信用通道压力分回落至 75 以下、广度升到 75 以上，断点消失，主要矛盾需改写。',
        '若实际利率回落到 2.5% 以下且通胀预期不动，该组分歧收敛，名义利率的「稳」由假象变为真稳。',
        '若加密压力分自极端回落而信用维持高位，则「风险先在边缘释放」被推翻。',
    ],
}
print('[gen_datajs] signalThesis OK (breaks=%d, consensus=%d, divergence=%d)'
      % (len(_BREAK_ROWS), len(_CONSENSUS), len(_DIVERGENCE)), file=sys.stderr, flush=True)

# ==================== 分析框架层: 尺度 / 关系台账 / 体检 ====================
# 三个方向对应此前评估的三处结构性缺陷:
#   方向一 时间尺度一等公民 —— 同一变量跨尺度反向, 从散落叙述升级为结构化冲突检测
#   方向二 层间关系台账     —— 每条耦合带预注册身份, rejected 不参与结论
#   方向五 框架一致性体检   —— 评分归因复现 / 板块解读一致性 / verified 占比
# 全部数据驱动, 每次运行现算; 身份(status)来自预注册契约, 禁止按当日样本反改。

# ---------- 方向一: 时间尺度标签与尺度冲突检测 ----------
# 利率类序列的 tfm 变化是百分点(需 ×100 为 bp), 价格/指数类是百分比;
# 用 rates 集合区分单位。四类尺度: d 日 / w 周 / m 月 / h6 半年。
_TSCALE_SPECS = [
    ('dgs10',  '10Y 国债收益率',  'rate',  True),
    ('tips10', '10Y 实际利率',   'rate',  True),
    ('bei10',  '10Y 盈亏平衡通胀', 'rate',  True),
    ('spx',    '标普 500',       'price', False),
    ('hy',     '高收益债 OAS',   'spread', True),
    ('dxy',    '美元指数',       'price', False),
    ('gold',   '黄金',           'price', False),
    ('btc',    '比特币',         'price', False),
]

def _scale_change(key, kind, as_bp):
    """返回 {d,w,m,h6} 各尺度变化与统一显示的数值串/方向。"""
    tf = tfm(key) or {}
    out = {}
    for h in ('d', 'w', 'm', 'h6'):
        v = tf.get(h)
        if v is None or not _math.isfinite(float(v)):
            out[h] = {'raw': None, 'text': '—', 'dir': None}
            continue
        raw = float(v)
        disp = raw * 100 if as_bp else raw          # 利率/OAS: 百分点→bp; 价格: 百分比
        unit = 'bp' if as_bp else '%'
        txt = ('+' if disp > 0 else '') + ('%.0f' if as_bp else '%.2f') % disp + unit
        out[h] = {'raw': round(disp, 3), 'text': txt, 'dir': ('up' if raw > 0 else 'down' if raw < 0 else 'flat')}
    return out

_scale_signals = []
_scale_conflicts = []
for _k, _label, _kind, _bp in _TSCALE_SPECS:
    if not (RAW.get(_k) or series90(_k)):
        continue
    _chg = _scale_change(_k, _kind, _bp)
    _dirs = {h: (_chg[h]['dir'] if _chg[h]['dir'] else None) for h in ('d', 'w', 'm', 'h6')}
    # 冲突判定: 周线与月线反号(一正一负), 或有 3 个及以上尺度方向不一致
    _wm_conflict = (_dirs['w'] and _dirs['m'] and _dirs['w'] != _dirs['m'])
    _vals = [v for v in _dirs.values() if v]
    _spread_dirs = len(set(_vals)) >= 3
    _is_conflict = bool(_wm_conflict or _spread_dirs)
    _signal = {
        'key': _k, 'label': _label, 'kind': _kind,
        'unit': 'bp' if _bp else '%',
        'asOf': date_of(_k),
        'pctl': round(pct(_k), 1),
        'changes': _chg,
        'conflict': _is_conflict,
        'conflictType': ('周月反向' if _wm_conflict else ('多尺度分化' if _spread_dirs else None)),
    }
    _scale_signals.append(_signal)
    if _is_conflict:
        _scale_conflicts.append({
            'key': _k, 'label': _label,
            'type': _signal['conflictType'],
            'week': _chg['w']['text'], 'month': _chg['m']['text'],
            'day': _chg['d']['text'], 'h6': _chg['h6']['text'],
            'note': _signal['conflictType'] + '：同一变量在不同时间窗上方向相反，属定价尺度分歧，不构成方向结论。',
        })

DATA['scaleSignals'] = {
    'asOf': GEN_DATE,
    'modelAssumption': True,
    'method': ('四类尺度 d/w/m/h6 由各序列现算；利率与 OAS 的变化从百分点换算为 bp，'
               '价格与指数为百分比；周线与月线反号记「周月反向」，三个及以上尺度方向不一致记「多尺度分化」。'
               '冲突只描述定价状态，不推导方向或收敛。'),
    'signals': _scale_signals,
    'conflicts': _scale_conflicts,
    'conflictCount': len(_scale_conflicts),
}
print('[gen_datajs] scaleSignals OK (%d 信号 / %d 尺度冲突)' % (len(_scale_signals), len(_scale_conflicts)), file=sys.stderr, flush=True)

# ---------- 方向二: 层间关系台账 ----------
# 身份(status)来自 relations.json 预注册契约, 只做结构校验与计数, 不按当日数据反改。
try:
    _REL = json.load(open(SCRIPT_DIR / 'relations.json', encoding='utf-8'))
except Exception:
    _REL = {'relations': [], 'statusRule': {}}
_rel_rows = []
for _r in _REL.get('relations', []):
    _row = dict(_r)
    _row['displayable'] = _r.get('status') in ('verified', 'conditional')
    _rel_rows.append(_row)
_rel_by_status = {}
for _r in _rel_rows:
    _rel_by_status[_r['status']] = _rel_by_status.get(_r['status'], 0) + 1
_rel_by_evidence = {}
for _r in _rel_rows:
    _et = _r.get('evidenceType', 'return')
    _rel_by_evidence[_et] = _rel_by_evidence.get(_et, 0) + 1

DATA['relationLedger'] = {
    'asOf': _REL.get('asOf', GEN_DATE),
    'purpose': _REL.get('purpose', ''),
    'statusRule': _REL.get('statusRule', {}),
    'layers': _REL.get('layers', {}),
    'evidenceTypes': _REL.get('evidenceTypes', {}),
    'directionRule': _REL.get('directionRule', ''),
    'relations': _rel_rows,
    'byStatus': _rel_by_status,
    'byEvidenceType': _rel_by_evidence,
    'total': len(_rel_rows),
    'verifiedCount': _rel_by_status.get('verified', 0),
    'modelAssumption': True,
    'note': ('身份为预注册结论，非当日样本推断；rejected 的关系留档但不进结论，'
             'untested 只显示状态不给方向。禁止事后改标签迁就样本。'
             '事实型耦合（血缘/状态一致/条件触发）见 couplingEdges，一律不承载方向结论。'),
}
print('[gen_datajs] relationLedger OK (%d 条: %s)'
      % (len(_rel_rows), ','.join('%s=%d' % (k, v) for k, v in sorted(_rel_by_status.items()))), file=sys.stderr, flush=True)

# ---------- 方向五: 框架一致性体检 ----------
# 指标1 评分归因复现: 历史生产 stance vs 当前配置从落盘归因分量独立重算的 stance 一致率。
#   路径A(不可改): 评分历史落盘当时的生产 stance。
#   路径B(当下算): 仅用落盘 scoreParts + 当前 scoreWeights/阈值重算, 不读取路径A。
#   含义: 检验「归因链是否完整 + 配置是否稳定」; 权重改过则历史复现率下降。不检验预测能力。
# 指标2 板块解读一致性: 配置四轴状态 vs 宏观信号复合量, 检查是否互相打脸
# 指标3 关系台账 verified 占比
def _stance_from_parts(_parts):
    """独立重算 stance: 只用落盘归因分量 + 当前权重/阈值, 不读生产 stance。
    四个分量必须齐备, 否则返回 None(不臆造)。"""
    if not isinstance(_parts, dict):
        return None
    if not all(isinstance(_parts.get(k), (int, float)) for k in ('regime', 'valuation', 'trend', 'carry')):
        return None
    _s = sum(_ARW.get(k, 0) * _parts.get(k, 0) for k in _ARW) / _ARWS
    return ('overweight' if _s >= _AR.get('overweightCut', 62) else
            'underweight' if _s <= _AR.get('underweightCut', 38) else 'neutral')

try:
    _SHIST = json.load(open(SCRIPT_DIR / 'allocation_score_history.json', encoding='utf-8'))
except Exception:
    _SHIST = {'snapshots': []}
_repro_total = 0; _repro_match = 0; _repro_mismatch = []
for _snap in (_SHIST.get('snapshots') or []):
    for _p in (_snap.get('positions') or []):
        _prod = _p.get('stance')
        _recomputed = _p.get('stanceRecomputed') or _stance_from_parts(_p.get('scoreParts'))
        if _prod and _recomputed:
            _repro_total += 1
            if _prod == _recomputed:
                _repro_match += 1
            else:
                _repro_mismatch.append('%s %s:%s→%s' % (
                    _snap.get('date', '?'), _p.get('class', '?'), _prod, _recomputed))
if _repro_total:
    _repro_rate = round(_repro_match / _repro_total * 100, 1)
    _repro_note = '%d/%d 条归因可复现' % (_repro_match, _repro_total)
    if _repro_mismatch:
        _repro_note += '；不一致: ' + '、'.join(_repro_mismatch[:3])
else:
    _repro_rate = None
    _repro_note = '评分历史缺可重算的归因分量, 无法计算复现率'

# 板块解读一致性: 宏观复合量 growth/inflation 与配置四轴 status 的方向对照
_ax = ((DATA.get('allocationRadar') or {}).get('axes') or {})
_comp = ((DATA.get('macroSignal') or {}).get('dominantMeta') or {}).get('composites') or {}
_consistency_checks = []
_growth_map = {'expansion': 'strong', 'slowdown': 'weak', 'contraction': 'weak'}
_g_ax = (_ax.get('growth') or {}).get('status')
_g_ms = _comp.get('growth')
if _g_ax and _g_ms:
    _agree = (_growth_map.get(_g_ax) == _g_ms) or (_g_ax == 'slowdown' and _g_ms == 'weak')
    _consistency_checks.append({
        'axis': '增长', 'allocation': _g_ax, 'macroSignal': _g_ms,
        'agree': bool(_agree),
        'note': ('两处口径一致' if _agree else '两处口径不同：配置=%s / 宏观信号=%s。四轴投票制与复合量阈值不同，属口径差异，需并写不可互相替代。' % (_g_ax, _g_ms)),
    })
_infl_ax = (_ax.get('inflation') or {}).get('status')
_infl_ms = _comp.get('inflation')
if _infl_ax and _infl_ms:
    _infl_map = {'rising': 'high', 'stable': 'mod', 'falling': 'low'}
    _agree = _infl_map.get(_infl_ax) == _infl_ms
    _consistency_checks.append({
        'axis': '通胀', 'allocation': _infl_ax, 'macroSignal': _infl_ms,
        'agree': bool(_agree),
        'note': ('两处口径一致' if _agree else '两处口径不同：配置=%s / 宏观信号=%s。核心 PCE 与 CPI 加速度阈值不同，需并写。' % (_infl_ax, _infl_ms)),
    })

# 板块状态一致性矩阵(事实型观测): 9 板块 regime.signal 同向/背离计数。
# 口径提示: 各板块 signal 词表不同(risk-off/mixed/bullish/reflation...), 只做标签一致度而非方向结论。
_REGIME_BOARDS = ['assets', 'rates', 'fed', 'liquidity', 'economy', 'credit', 'volatility', 'recession', 'crypto']
_regime_rows = []
for _b in _REGIME_BOARDS:
    _reg = (DATA.get(_b) or {}).get('regime') or {}
    _sig = _reg.get('signal') if isinstance(_reg, dict) else None
    _lab = _reg.get('label') if isinstance(_reg, dict) else None
    if _sig:
        _regime_rows.append({'board': _b, 'label': _lab, 'signal': _sig})
# 同向只按 signal 字面相等判定; 不引入跨词表的方向映射(那是模型假设, 会制造伪一致)
_sig_groups = {}
for _row in _regime_rows:
    _sig_groups.setdefault(_row['signal'], []).append(_row['board'])
_same_pairs = sum(len(v) * (len(v) - 1) // 2 for v in _sig_groups.values())
_total_pairs = len(_regime_rows) * (len(_regime_rows) - 1) // 2
_diff_pairs = max(_total_pairs - _same_pairs, 0)
_regime_matrix = {
    'boards': _regime_rows,
    'groups': {k: v for k, v in sorted(_sig_groups.items(), key=lambda x: -len(x[1]))},
    'sameSignalPairs': _same_pairs,
    'totalPairs': _total_pairs,
    'divergentPairs': _diff_pairs,
    'alignPct': round(_same_pairs / _total_pairs * 100, 1) if _total_pairs else None,
    'note': ('按 regime.signal 字面一致计数，非方向结论；各板块 signal 词表不同，'
             '字面相同才记同向，避免引入跨词表映射制造伪一致。属事实型观测 evidence=observed。'),
}

_rel_verified = len(_rel_rows)
_verified_n = _rel_by_status.get('verified', 0)
DATA['frameworkAudit'] = {
    'asOf': GEN_DATE,
    'modelAssumption': True,
    'metrics': [
        {'id': 'reproduction', 'label': '评分归因复现率',
         'value': _repro_rate, 'unit': '%', 'status': ('ok' if _repro_rate is not None and _repro_rate >= 80 else ('warn' if _repro_rate is not None else 'na')),
         'detail': _repro_note,
         'recomputedFrom': 'scoreParts + 当前 scoreWeights/阈值',
         'note': ('路径A=历史落盘当时的生产 stance(不可改); 路径B=当下仅用落盘归因分量与当前权重阈值独立重算。'
                  '衡量归因链完整性与配置稳定性(权重改过则复现率下降), 不是预测胜率; 分量缺失时跳过不臆造。')},
        {'id': 'consistency', 'label': '板块解读一致性',
         'value': (sum(1 for c in _consistency_checks if c['agree'])), 'unit': '项',
         'status': ('ok' if all(c['agree'] for c in _consistency_checks) else 'warn'),
         'detail': '%d/%d 项口径一致' % (sum(1 for c in _consistency_checks if c['agree']), len(_consistency_checks)),
         'checks': _consistency_checks,
         'regimeMatrix': _regime_matrix,
         'note': '配置四轴状态与宏观信号复合量的方向对照；口径不同不是错误，但必须并写，不得互相替代。另附 9 板块 regime 字面一致矩阵（事实型观测，非方向结论）。'},
        {'id': 'verified', 'label': '关系台账已验证占比',
         'value': round(_verified_n / _rel_verified * 100, 1) if _rel_verified else None, 'unit': '%',
         'status': ('ok' if _rel_verified and _verified_n / _rel_verified >= 0.5 else 'warn'),
         'detail': '%d/%d 条 verified' % (_verified_n, _rel_verified),
         'byEvidence': _rel_by_evidence,
         'note': ('仅统计 return 类预注册关系的 verified 占比；事实型耦合（血缘/状态一致/条件触发）'
                  '不计入此项（它们无方向结论，无需回测验证）。rejected/untested 属诚实披露，非缺陷。')},
    ],
    'note': ('体检指标用于暴露框架自身的不自洽，不构成投资建议。口径不一致会明确标注并写要求，'
             '不会静默取其一。评分复现率在双算记录积累前保持「无数据」而非用旧诊断数充当。'),
}
print('[gen_datajs] frameworkAudit OK (repro=%s, consistency=%d项, verified=%d/%d)'
      % (_repro_rate, len(_consistency_checks), _verified_n, _rel_verified), file=sys.stderr, flush=True)

# ============ 事实型层间耦合 (structural / observed / conditional) ============
# 铁律: 这三种证据都只是观测, 不承载方向结论. couplingEdges 每条 direction=None, displayable=False.
# 唯一可承载方向的是 relationLedger 里 return 类且 status=verified/conditional 的关系.

# ---------- 动作2: 数据血缘 (源码静态扫描, 一层变量回溯, 不改生产逻辑) ----------
try:
    _SRC = open(SCRIPT_DIR / 'gen_datajs.py', encoding='utf-8').read()
except Exception:
    _SRC = ''
# 截断点: 血缘代码自身之后的段落不参与扫描(避免自指), 只扫到 frameworkAudit 打印前
_CUT = _SRC.find('# ============ 事实型层间耦合')
if _CUT > 0:
    _SRC = _SRC[:_CUT]
# 只有真正的观测板块算"消费方"; meta/globalRegime 等是汇总层, couplingEdges 是新增元数据层
_OBS_SECTIONS = {'assets', 'rates', 'fed', 'liquidity', 'economy', 'credit', 'volatility',
                 'recession', 'crypto', 'tradeRadar', 'aiChain', 'macroSignal',
                 'marketPositioning', 'allocationRadar', 'transmissionSignal', 'signalThesis', 'scaleSignals'}
_GET_FNS = 'val|pct|tfm|s|g|series90|series30|date_of|yoy|raw_calc_pct'
_SRC_LINES = _SRC.split('\n')
# 每个 DATA['section'] 赋值所在行号; 一个序列/变量归到"其后最近的 DATA 块" (变量先算, 板块后消费)
_assign_line = []   # (line_no, section)
for _ln, _line in enumerate(_SRC_LINES, 1):
    _am = re.search(r"DATA\['(\w+)'\]\s*=", _line)
    if _am:
        _assign_line.append((_ln, _am.group(1)))

def _owner_section(line_no):
    """取该行之后最近的 DATA 赋值块; 无后续块则返回 None."""
    _cand = [sec for ln, sec in _assign_line if ln > line_no]
    return _cand[0] if _cand else None

_key_sections = {}   # key -> set(section)
_section_keys = {}   # section -> set(key)

def _add(sec, key):
    if sec and sec in _OBS_SECTIONS and (key in C or key in RAW):
        _section_keys.setdefault(sec, set()).add(key)
        _key_sections.setdefault(key, set()).add(sec)

# 1) 直接取值调用: val('k') 出现在第 n 行, 归到其后最近的 DATA 块
for _ln, _line in enumerate(_SRC_LINES, 1):
    _sec = _owner_section(_ln)
    if not _sec:
        continue
    for _fn, _k in re.findall(r"\b(" + _GET_FNS + r")\(\s*'([^']+)'", _line):
        _add(_sec, _k)
# 2) 变量定义 name=fn('k'): 归到定义行之后最近的 DATA 块, 再把该变量在下游块的使用归到同块
_var_owner = {}   # var -> section (按定义行归属)
for _ln, _line in enumerate(_SRC_LINES, 1):
    _dm = re.match(r"^(\w+)\s*=\s*(" + _GET_FNS + r")\(\s*'([^']+)'", _line)
    if _dm:
        _var_owner[_dm.group(1)] = (_owner_section(_ln), _dm.group(3))
# 变量被哪个(些)块使用: 出现该变量的行, 归到其后最近的 DATA 块
for _var, (_def_sec, _k) in _var_owner.items():
    if not _def_sec:
        continue
    _used_secs = set()
    for _ln, _line in enumerate(_SRC_LINES, 1):
        if re.search(r"\b" + re.escape(_var) + r"\b", _line):
            _u = _owner_section(_ln)
            if _u:
                _used_secs.add(_u)
    for _u in _used_secs:
        _add(_u, _k)

# 被 >=2 个板块消费的序列 = 客观共享节点
_shared = sorted([(k, sorted(v)) for k, v in _key_sections.items() if len(v) >= 2],
                 key=lambda x: (-len(x[1]), x[0]))
_top_shared = _shared[:18]
_lineage = {
    'asOf': GEN_DATE,
    'method': ('源码静态扫描 gen_datajs.py: 每个取值调用/变量定义按"其后最近的 DATA 赋值块"归属, '
               '变量再按实际使用行归到下游消费块。只保留 computed/raw 真实存在的序列键。'
               '不改生产逻辑, 不推断因果, 不含方向。'),
    'totalKeys': len(_key_sections),
    'sharedCount': len(_shared),
    'sharedSeries': [{'key': k, 'sections': secs, 'sectionCount': len(secs)} for k, secs in _top_shared],
    'sectionKeys': {sec: sorted(keys) for sec, keys in sorted(_section_keys.items())},
    'modelAssumption': False,
    'note': ('数据血缘是代码结构事实, 表示"哪些板块读了同一条序列", 不等于经济因果或方向传导。'
             '变量回溯只做一层, 多层间接引用可能漏计, 属已知的保守偏差。'),
}

# ---------- 动作4: 条件传导现算 (受限解析表, 模糊条件标需人工判读) ----------
# tag -> (computed key, 判定类型). 只用 computed 里真实存在的键.
_TAG_MAP = {
    '2Y': ('dgs2', 'dir'), '10Y': ('dgs10', 'dir'), 'TIPS': ('tips10', 'dir'),
    'BEI': ('bei10', 'dir'), 'RRP': ('rrp', 'dir'), 'TGA': ('tga', 'dir'),
    'SOFR': ('sofr', 'thr'), 'NetLiq': ('netliq', 'dir'), 'Res': ('resbal', 'dir'),
    'VIX': ('vix', 'thr'), 'VVIX': ('vvix', 'thr'), 'MOVE': ('move', 'thr'),
    'OVX': ('ovx', 'thr'), 'Spread': ('spread10_2', 'sign'), 'Term': ('vix3m', 'dir'),
}
# 阈值类 when -> (比较符, 阈值). 只对明确的数值条件解析, 其余需人工判读.
_THR_PARSE = {
    '>20': ('gt', 20), '>50': ('gt', 50), '>110': ('gt', 110), '>120': ('gt', 120),
    '低于3万亿': ('lt', 3000),  # netliq 以 $B 计, 3万亿=3000B
    '耗尽': ('lt_pct', 40),      # RRP 用分位低于 40 近似"缓冲耗尽", 明确标注为代理判据
}
_DIR_WORDS = ('上行', '上升', '回升', '转正', '陡峭化', '飙升')

def _eval_condition(when, tag, board):
    """返回 (matched, basis); matched=None 表示需人工判读, 绝不臆断."""
    _mp = _TAG_MAP.get(tag)
    if not _mp:
        return None, 'tag「%s」无可解析的序列映射, 需人工判读' % tag
    _key, _kind = _mp
    if _key == 'spread10_2':
        _a, _b = (C.get('dgs10') or {}).get('value'), (C.get('dgs2') or {}).get('value')
        if _a is None or _b is None:
            return None, '10Y-2Y 序列缺失'
        _v, _p, _w = _a - _b, None, None
    else:
        _c = C.get(_key) or {}
        _v, _p, _w = _c.get('value'), _c.get('pct'), (_c.get('tf') or {}).get('w')
    if when in _DIR_WORDS:
        if _w is None:
            return None, '%s 周变化缺失, 需人工判读' % _key
        _m = _w > 0
        return _m, '%s 周变化 %+.4g (%s)' % (_key, _w, '上行' if _m else '非上行')
    _tp = _THR_PARSE.get(when)
    if _tp:
        _op, _th = _tp
        if _op == 'lt_pct':
            if _p is None:
                return None, '%s 分位缺失' % _key
            _m = _p < _th
            return _m, '%s 分位 %s < %s (代理判据, 非官方定义)' % (_key, _p, _th)
        if _v is None:
            return None, '%s 数值缺失' % _key
        _m = _v > _th if _op == 'gt' else _v < _th
        return _m, '%s = %s %s %s' % (_key, _v, '>' if _op == 'gt' else '<', _th)
    return None, '条件「%s」不在受限解析表内, 需人工判读' % when

_active = []
for _board in ('rates', 'liquidity', 'volatility'):
    _tm = (DATA.get(_board) or {}).get('transmissionMap') or {}
    for _ind in (_tm.get('indicators') or []):
        _tag = _ind.get('tag')
        for _imp in (_ind.get('impact') or []):
            _when = _imp.get('when')
            if not _when:
                continue
            _matched, _basis = _eval_condition(_when, _tag, _board)
            _active.append({
                'board': _board, 'channel': _imp.get('channel') or _ind.get('channel'),
                'channelLabel': next((ch.get('label') for ch in (_tm.get('channels') or []) if ch.get('key') == (_imp.get('channel') or _ind.get('channel'))), None),
                'tag': _tag, 'indicator': _ind.get('name'),
                'condition': _when, 'asset': _imp.get('asset'),
                'statedDirection': _imp.get('dir'), 'statedWhy': _imp.get('why'),
                'matched': _matched, 'basis': _basis,
            })
_triggered = sum(1 for a in _active if a['matched'] is True)
_manual = sum(1 for a in _active if a['matched'] is None)
_active_tx = {
    'asOf': GEN_DATE,
    'totalEdges': len(_active),
    'triggered': _triggered,
    'notTriggered': sum(1 for a in _active if a['matched'] is False),
    'manualRead': _manual,
    'edges': _active,
    'modelAssumption': True,
    'note': ('把 transmissionMap 的 when 条件与当日 computed 读数比对, 只输出"机制开关位置"。'
             '受限解析表只判定明确条件; 模糊条件标 matched=null 需人工判读, 绝不臆断。'
             'statedDirection 是策展文案里的条件方向, 不是本模块给出的方向结论, 也不进入结论。'),
}

# ---------- 汇总: 事实型耦合边 (全部 direction=null, displayable=False) ----------
_coupling = []
# structural: 每条共享序列生成一条边 (L0 序列 -> 消费它的板块集合)
for _k, _secs in _top_shared:
    _coupling.append({
        'id': 'S-' + _k, 'evidenceType': 'structural', 'layer': 'L0→L1/L2',
        'from': _k, 'to': ' / '.join(_secs[:6]) + ('…' if len(_secs) > 6 else ''),
        'detail': '同一序列被 %d 个板块消费' % len(_secs),
        'strength': len(_secs), 'direction': None, 'displayable': False,
        'modelAssumption': False,
    })
# observed: 同 signal 的板块组生成边
for _sig, _boards in sorted(_regime_matrix['groups'].items(), key=lambda x: -len(x[1])):
    if len(_boards) < 2:
        continue
    _coupling.append({
        'id': 'O-' + _sig, 'evidenceType': 'observed', 'layer': 'L2→L2',
        'from': ' / '.join(_boards[:6]) + ('…' if len(_boards) > 6 else ''),
        'to': '共同状态 ' + _sig,
        'detail': '%d 个板块 regime.signal 字面同为「%s」' % (len(_boards), _sig),
        'strength': len(_boards), 'direction': None, 'displayable': False,
        'modelAssumption': False,
    })
# conditional: 当前触发的传导边
for _a in [x for x in _active if x['matched'] is True]:
    _coupling.append({
        'id': 'C-' + str(len(_coupling)), 'evidenceType': 'conditional', 'layer': 'L1→L2',
        'from': _a['board'] + ' · ' + str(_a['tag']),
        'to': str(_a['asset']) + ' (' + str(_a['condition']) + ')',
        'detail': _a['basis'], 'strength': 1, 'direction': None, 'displayable': False,
        'modelAssumption': True,
    })
DATA['couplingEdges'] = {
    'asOf': GEN_DATE,
    'total': len(_coupling),
    'byType': {t: sum(1 for e in _coupling if e['evidenceType'] == t)
               for t in ('structural', 'observed', 'conditional')},
    'directionFree': all(e['direction'] is None and e['displayable'] is False for e in _coupling),
    'edges': _coupling,
    'lineage': _lineage,
    'activeTransmission': _active_tx,
    'modelAssumption': True,
    'note': ('事实型层间耦合 = 数据血缘 + 状态一致 + 条件触发, 共 %d 条可观测边。'
             '每条方向字段留空、不可进入结论展示，只描述"层与层之间此刻存在的可观测量", '
             '不构成任何方向结论。唯一可承载方向的仍是 relationLedger 中 return 类已验证关系。' % len(_coupling)),
}
print('[gen_datajs] couplingEdges OK (%d 条: %s; 触发传导 %d/%d)'
      % (len(_coupling), ','.join('%s=%d' % (k, v) for k, v in DATA['couplingEdges']['byType'].items()),
         _triggered, len(_active)), file=sys.stderr, flush=True)

# ============ 统一状态向量 S_t (一屏状态指纹) ============
# 把并列板块的状态收敛到 8 个宏观维度, 每维给状态标签 + 短/中/长三尺度证据 + 跨源对照。
# 铁律: 只描述「状态」不产出「方向结论」。所有维度 modelAssumption=True, direction 字段不存在。
# 尺度证据来自已现算的 scaleSignals(d/w/m/h6) 与板块 regime, 不新造数据。
_SV_SCALE = {s.get('key'): s for s in (DATA.get('scaleSignals') or {}).get('signals', [])}
_SV_COMP = ((DATA.get('macroSignal') or {}).get('dominantMeta') or {}).get('composites') or {}
_SV_AX = ((DATA.get('allocationRadar') or {}).get('axes') or {})

def _sv_scale(key):
    """从 scaleSignals 取一个变量的四尺度文本; 缺失返回 None(不臆造)。"""
    s = _SV_SCALE.get(key)
    if not s:
        return None
    ch = s.get('changes') or {}
    out = {}
    for short, full in (('d', '日'), ('w', '周'), ('m', '月'), ('h6', '半年')):
        v = ch.get(short)
        if isinstance(v, dict) and v.get('text'):
            out[short] = {'label': full, 'text': v['text']}
    return {'label': s.get('label'), 'unit': s.get('unit'),
            'pctl': s.get('pctl'), 'conflict': bool(s.get('conflict')), 'scales': out} or None

def _sv_board(board):
    reg = (DATA.get(board) or {}).get('regime') or {}
    if not isinstance(reg, dict):
        return None
    return {'signal': reg.get('signal'), 'label': reg.get('label')}

# 维度定义: id / 名称 / 来源板块 / 状态锚(配置轴或复合量) / 尺度证据键
_SV_DIMS = [
    ('growth', '增长', ['economy', 'assets'], (_SV_AX.get('growth') or {}).get('status') or _SV_COMP.get('growth'), []),
    ('inflation', '通胀', ['economy', 'rates'], (_SV_AX.get('inflation') or {}).get('status') or _SV_COMP.get('inflation'), ['bei10']),
    ('rates', '利率', ['rates', 'fed'], (_SV_AX.get('rates') or {}).get('status'), ['dgs10', 'tips10']),
    ('liquidity', '流动性', ['liquidity'], (_SV_AX.get('liquidity') or {}).get('status') or _SV_COMP.get('liquidity'), []),
    ('credit', '信用', ['credit'], ('stress' if _SV_COMP.get('creditStress') else None), ['hy']),
    ('volatility', '波动率', ['volatility'], _sv_board('volatility').get('signal') if _sv_board('volatility') else None, []),
    ('breadth', '市场广度', ['assets'], _SV_COMP.get('breadth'), ['spx']),
    # 美元/风险偏好没有单一权威状态锚: recession.signal=bullish 含义是「衰退风险低」, 不是美元方向。
    # 故状态留空, 只呈现板块 signal 与尺度证据, 避免把跨维度语义错配成方向状态。
    ('dollarRisk', '美元与风险偏好', ['crypto', 'recession'], None, ['dxy', 'gold', 'btc']),
]
_sv_rows = []
for _id, _name, _boards, _status, _keys in _SV_DIMS:
    _ev = []
    for _k in _keys:
        _sc = _sv_scale(_k)
        if _sc:
            _ev.append(dict(_sc, key=_k))
    _brd = []
    for _b in _boards:
        _rb = _sv_board(_b)
        if _rb and _rb.get('signal'):
            _brd.append(dict(_rb, board=_b))
    # 跨源对照: 板块 regime signal 的字面一致度(与体检矩阵同口径, 不跨词表映射)
    _sigs = [x['signal'] for x in _brd]
    _agree = len(set(_sigs)) <= 1 if _sigs else None
    _sv_rows.append({
        'id': _id, 'name': _name, 'status': _status,
        'boards': _brd, 'scaleEvidence': _ev,
        'boardCount': len(_brd),
        'crossSourceAgree': _agree,
        'statusSource': ('allocationRadar.axes' if _status and _id in ('growth', 'inflation', 'rates', 'liquidity')
                         else 'macroSignal.composites' if _status else
                         ('regime.signal' if _status else '无单一状态锚(仅列证据)')),
    })
# 跨源一致只统计 >=2 个板块的维度; 单板块的「一致」不构成跨源验证, 标 None。
for _r in _sv_rows:
    if _r['boardCount'] < 2:
        _r['crossSourceAgree'] = None
_sv_agree_n = sum(1 for r in _sv_rows if r['crossSourceAgree'] is True)
_sv_agree_total = sum(1 for r in _sv_rows if r['crossSourceAgree'] is not None)
DATA['stateVector'] = {
    'asOf': GEN_DATE,
    'modelAssumption': True,
    'purpose': ('一屏状态指纹: 把并列板块收敛到 8 个宏观维度 × 短/中/长尺度, '
                '每维标注状态、证据来源与跨源一致性。只描述状态, 不产出方向结论或配置建议。'),
    'dimensions': _sv_rows,
    'dimensionCount': len(_sv_rows),
    'crossSourceAgree': _sv_agree_n,
    'crossSourceTotal': _sv_agree_total,
    'crossSourcePct': round(_sv_agree_n / _sv_agree_total * 100, 1) if _sv_agree_total else None,
    'scaleConflictCount': (DATA.get('scaleSignals') or {}).get('conflictCount', 0),
    'couplingEdgeCount': (DATA.get('couplingEdges') or {}).get('total', 0),
    'note': ('状态标签来自配置四轴/宏观复合量/板块 regime 的现成输出; 尺度证据来自 scaleSignals 四窗口现算。'
             '跨源一致只按 signal 字面相等判定, 不跨词表映射。无方向字段, 不构成投资建议。'),
}
print('[gen_datajs] stateVector OK (%d 维, 跨源一致 %d/%d, 尺度冲突 %d)'
      % (len(_sv_rows), _sv_agree_n, _sv_agree_total, DATA['stateVector']['scaleConflictCount']),
      file=sys.stderr, flush=True)

# ---------- 张力发现池 v2 ----------
# 与上面预设白名单的 transmissionSignal.tensions 并存但职责不同：
# 白名单是"验证已知怀疑"，这里是"从当下事实里发现新的不相容"。
# 任何条目都不带方向字段，也不进入情景概率/配置建议。
try:
    import tension_discovery as _TD
    _td_labels = {}
    for _ch in (_TS_CFG.get('channels') or []):
        for _d in (_ch.get('indicators') or []):
            if _d.get('key') and _d.get('label'):
                _td_labels[_d['key']] = _d['label']
    DATA['tensionPool'] = _TD.discover(
        RAW, GEN_DATE, SCRIPT_DIR,
        releases=DATA['economy'].get('releases') or [],
        state_vector=DATA.get('stateVector') or {},
        scale_signals=DATA.get('scaleSignals') or {},
        labels=_td_labels)
    print('[gen_datajs] tensionPool OK (%d 条: %s, history=%d 快照)'
          % (DATA['tensionPool']['count'],
             ','.join('%s=%d' % kv for kv in sorted(DATA['tensionPool']['byKind'].items())),
             DATA['tensionPool']['history']['snapshotCount']), file=sys.stderr, flush=True)
except Exception as _e:
    print('[gen_datajs] tensionPool SKIP: %s' % _e, file=sys.stderr, flush=True)

# ---------- 数据健康面板 (消费 build_data 生成的 data_health.json) ----------
# 把数据时效与覆盖显式暴露到前端: 频率分级 SLA、需关注序列的真实原因、已退役序列的替代路径。
# 不展示 200 条 OK 明细, 只给摘要 + 问题清单, 避免噪声。
try:
    H = json.load(open(SCRIPT_DIR / 'data_health.json', encoding='utf-8'))
    _hseries = H.get('series', {})
    _freq_labels = {'annual': '年度', 'quarterly': '季度', 'slow_monthly': '慢发布月度',
                    'monthly': '月度', 'weekly': '周度', 'daily': '日度'}
    _sla_rules = H.get('slaRules') or {}
    _status_count = {}
    _by_freq = {}
    _issues, _retired = [], []
    for _k, _v in _hseries.items():
        _st = _v.get('status', '?')
        _status_count[_st] = _status_count.get(_st, 0) + 1
        _f = _v.get('frequency', '?')
        _by_freq.setdefault(_f, {'label': _freq_labels.get(_f, _f), 'total': 0,
                                 'stale': 0, 'insufficient': 0})
        _by_freq[_f]['total'] += 1
        if _st == 'STALE':
            _by_freq[_f]['stale'] += 1
            _issues.append({
                'key': _k, 'status': _st,
                'frequency': _freq_labels.get(_f, _f),
                'age': _v.get('age'), 'slaDays': _v.get('slaDays'),
                'sampleSize': _v.get('sampleSize'), 'minSample': _v.get('minSample'),
                'lastDate': _v.get('last_date'), 'source': _v.get('source'),
                'reason': _v.get('note') or ('最新数据距今 %s 天, 超过 %s 天 SLA'
                                             % (_v.get('age'), _v.get('slaDays'))),
            })
        elif _st == 'NO_DATA':
            _issues.append({'key': _k, 'status': _st, 'frequency': _freq_labels.get(_f, _f),
                            'sampleSize': _v.get('sampleSize'),
                            'source': _v.get('source'), 'reason': '无可用数据'})
        elif _st == 'INSUFFICIENT':
            _by_freq[_f]['insufficient'] += 1
            _issues.append({'key': _k, 'status': _st, 'frequency': _freq_labels.get(_f, _f),
                            'age': _v.get('age'), 'slaDays': _v.get('slaDays'),
                            'sampleSize': _v.get('sampleSize'), 'minSample': _v.get('minSample'),
                            'lastDate': _v.get('last_date'), 'source': _v.get('source'),
                            'reason': _v.get('note') or '样本量不足以支撑分位/趋势判断'})
        elif _st == 'RETIRED':
            _retired.append({'key': _k, 'reason': _v.get('note') or _v.get('source')})
    _special = []
    for _k in ('deficit_gdp', 'debt_total'):
        _v = _hseries.get(_k)
        if _v and (_v.get('note') or _v.get('releasedAt')):
            _special.append({'key': _k, 'note': _v.get('note', ''),
                             'source': _v.get('source', ''),
                             'releasedAt': _v.get('releasedAt'),
                             'nextRelease': _v.get('nextRelease'),
                             'referenceLabel': _v.get('referenceLabel')})
    # SLA 规则表: 让阈值可见, 用户能区分「数据真的新鲜」和「阈值放宽后才达标」
    _sla_table = [{'key': _fk, 'label': _fv.get('label', _fk),
                   'maxAge': _fv.get('max_age'), 'releaseLag': _fv.get('release_lag')}
                  for _fk, _fv in _sla_rules.items()]
    # 分位双窗口审计: 长历史已拉到 1000+ 点, 但生产分位仍用 252; 并列展示让深度差可见
    _DEPTH_KEYS = ('dgs10', 'dgs2', 'tips10', 'sofr', 'hy', 'vix', 'spx')
    _depth_rows = []
    for _dk in _DEPTH_KEYS:
        _arr = s(_dk)
        _n = len(_arr)
        if _n < 5:
            continue
        _depth_rows.append({
            'key': _dk, 'points': _n,
            'pct252': hist_pct_rank(_dk, 252),
            'pct1000': hist_pct_rank(_dk, 1000),
            'win252Actual': min(252, _n), 'win1000Actual': min(1000, _n),
            'full1000': _n >= 1000,
        })
    DATA['dataHealth'] = {
        'asOf': H.get('generated_at'),
        'summary': {
            'total': len(_hseries),
            'ok': _status_count.get('OK', 0) + len([v for v in _hseries.values() if str(v.get('status', '')).startswith('OK(')]),
            'stale': _status_count.get('STALE', 0),
            'noData': _status_count.get('NO_DATA', 0),
            'insufficient': _status_count.get('INSUFFICIENT', 0),
            'retired': len(_retired),
        },
        'byFrequency': _by_freq,
        'issues': _issues,
        'retiredSeries': _retired,
        'specialNotes': _special,
        'slaTable': _sla_table,
        'depthAudit': _depth_rows,
        'slaRule': ('age 按数据参考期计算 (FRED fredgraph.csv 只给 observation_date)。'
                    '阈值 = 发布滞后 + 一个发布间隔, 逐档阈值见下表。'
                    '年度财政序列按发布日判读, 单独标注。'),
        'purpose': ('数据时效与覆盖的自检披露: 已退役序列注明替代路径, 需关注序列给出真实原因。'
                    'SLA 是"数据新鲜度"判据, 不代表信号有效性; 样本量下限衡量可用性, '
                    'age 达标但样本不足的序列标为 INSUFFICIENT, 不伪装成正常。'),
    }
    print('[gen_datajs] dataHealth OK (%d 条: OK=%d STALE=%d INSUFFICIENT=%d NO_DATA=%d RETIRED=%d)'
          % (len(_hseries), DATA['dataHealth']['summary']['ok'],
             _status_count.get('STALE', 0), _status_count.get('INSUFFICIENT', 0),
             _status_count.get('NO_DATA', 0), len(_retired)),
          file=sys.stderr, flush=True)
except Exception as _e:
    print('[gen_datajs] dataHealth SKIP: %s' % _e, file=sys.stderr, flush=True)

# ============ 统一风险预算视图 (riskBudget) ============
# 体系一致性层: 把三个已经各自成立的模块并列到同一张表, 不新造判断。
# 配置层 = 总敞口上限(risk-only); 交易层 = 闸门与持有期; 张力层 = 未决异常。
# 三者口径不同, 只做三件事: 同屏展示、逐轴对照、显式标出分歧。绝不合成方向/仓位建议。
def _rb_get(obj, *path, default=None):
    cur = obj
    for p in path:
        if not isinstance(cur, dict):
            return default
        cur = cur.get(p)
    return default if cur is None else cur

_ar_rb = _rb_get(DATA, 'allocationRadar', 'riskBudget', default={}) or {}
_ar_axes = _rb_get(DATA, 'allocationRadar', 'axes', default={}) or {}
_tr_gate = _rb_get(DATA, 'tradeRadar', 'liquidityGate', default={}) or {}
_sv_rows = _rb_get(DATA, 'stateVector', 'dimensions', default=[]) or []
_tp_obj = DATA.get('tensionPool') or {}
_dh_sum = _rb_get(DATA, 'dataHealth', 'summary', default={}) or {}

_rb_axes = []
for _aid, _aname in (('growth', '增长'), ('inflation', '通胀'), ('rates', '利率'), ('liquidity', '流动性')):
    _a_status = _rb_get(_ar_axes, _aid, 'status')
    _s_status = next((r.get('status') for r in _sv_rows if r.get('id') == _aid), None)
    if _a_status and _s_status:
        _agree = _a_status == _s_status
        _cmp = '一致' if _agree else '分歧'
    else:
        _agree = None
        _cmp = '未覆盖'
    _rb_axes.append({'id': _aid, 'name': _aname, 'allocationStatus': _a_status,
                     'stateVectorStatus': _s_status, 'comparison': _cmp, 'agreement': _agree})

_rb_cap = _ar_rb.get('cap')
_rb_gate = _tr_gate.get('status') or 'unknown'
_rb_div = []
if isinstance(_rb_cap, (int, float)) and _rb_cap <= 0.6 and _rb_gate == 'green':
    _rb_div.append('配置层总敞口上限偏低（%s），但交易层闸门为绿灯：两层的风险约束不同步。'
                   % _ar_rb.get('label', str(_rb_cap)))
if isinstance(_rb_cap, (int, float)) and _rb_cap >= 0.8 and _rb_gate in ('yellow', 'red'):
    _rb_div.append('交易层闸门已收紧（%s），但配置层仍维持正常敞口上限。' % _tr_gate.get('label', _rb_gate))
for _r in _rb_axes:
    if _r['agreement'] is False:
        _rb_div.append('%s轴：配置状态与状态向量状态不一致（%s / %s）。'
                       % (_r['name'], _r['allocationStatus'], _r['stateVectorStatus']))
_tp_kinds = _tp_obj.get('byKind') or {}
if (_tp_kinds.get('cross_source') or 0) > 0 or (_tp_kinds.get('scale_conflict') or 0) > 0:
    _rb_div.append('张力池存在跨源/跨尺度不相容 %d 条；状态向量冲突计数 %d。'
                   % (int(_tp_kinds.get('cross_source') or 0) + int(_tp_kinds.get('scale_conflict') or 0),
                      int(_rb_get(DATA, 'stateVector', 'scaleConflictCount', default=0) or 0)))
_dh_issue = int(_dh_sum.get('stale') or 0) + int(_dh_sum.get('insufficient') or 0) + int(_dh_sum.get('noData') or 0)
if _dh_issue > 0:
    _rb_div.append('数据健康有 %d 条需关注序列，任何跨层对照都受其时效约束。' % _dh_issue)

DATA['riskBudget'] = {
    'asOf': GEN_DATE,
    'modelAssumption': True,
    'purpose': ('把配置层的风险上限、交易层的闸门、张力层的未决异常放到同一张表；'
                '只对齐口径与标出分歧，不产出方向、不生成仓位、不替代任一原模块。'),
    'layers': {
        'allocation': {'cap': _rb_cap, 'label': _ar_rb.get('label'),
                       'scope': _ar_rb.get('scope', 'risk-only'),
                       'factors': _ar_rb.get('factors') or []},
        'trading': {'gate': _rb_gate, 'label': _tr_gate.get('label'),
                    'horizonDays': _tr_gate.get('baseHorizonDays')},
        'tension': {'count': _tp_obj.get('count', 0), 'byKind': _tp_kinds,
                    'maxSeverity': max([x.get('severity') or 0 for x in (_tp_obj.get('items') or [])] or [0])},
    },
    'axisAlignment': _rb_axes,
    'divergences': _rb_div,
    'note': ('三层的观察窗口与判据不同：配置层季度级、交易层 5–10 日、张力层滚动窗口。'
             '不一致不等于错误，而是需要保留的分歧；本视图不把分歧翻译成行动。'),
}

# ============ 今日焦点 (focus) ============
# 单一入口: 把"今天最该看的异常"聚合到一屏, 每条保留来源期次与跳转目标。
# 异常条目按严重度/意外幅度降序; 健康与分歧项权重为 0, 置于末尾。不做方向排序; 无异常时明确写"无"。
_focus_items = []
for _t in (_tp_obj.get('items') or [])[:3]:
    _focus_items.append({
        'kind': '张力发现', 'badge': _t.get('kindLabel') or '自动发现',
        'title': str(_t.get('a') or '') + ' ↔ ' + str(_t.get('b') or ''),
        'detail': ('分位差 ' + _radar_fmt(_t.get('gap'), 1) + ' · 严重度 '
                   + _radar_fmt(_t.get('severity'), 1) + ' · 持续 '
                   + str(_t.get('durationDays', 0)) + ' 日；证伪：' + str(_t.get('falsify') or '')),
        'asOf': _t.get('asOf'), 'target': 'signal', 'weight': float(_t.get('severity') or 0),
    })
_rel_rows = []
for _r in (DATA.get('economy', {}).get('releases') or []):
    try:
        _s = float(_r.get('surprise'))
    except (TypeError, ValueError):
        continue
    if _r.get('consensus') is None:
        continue
    _rel_rows.append((abs(_s), _r))
for _abs_s, _r in sorted(_rel_rows, key=lambda x: x[0], reverse=True)[:2]:
    _focus_items.append({
        'kind': '数据公布', 'badge': str(_r.get('tag') or ''),
        'title': str(_r.get('indicator') or '') + ' · ' + str(_r.get('periodLabel') or ''),
        'detail': str(_r.get('noteFact') or
                      ('实际 ' + str(_r.get('actualStr')) + ' / 一致预期 ' + str(_r.get('consensusStr')))),
        'asOf': _r.get('releaseDate'), 'target': 'economy', 'weight': _abs_s,
    })
if _dh_issue > 0:
    _focus_items.append({
        'kind': '数据健康', 'badge': '时效与样本',
        'title': str(_dh_issue) + ' 条序列需关注',
        'detail': ('过期 ' + str(_dh_sum.get('stale', 0)) + ' · 样本不足 '
                   + str(_dh_sum.get('insufficient', 0)) + ' · 无数据 '
                   + str(_dh_sum.get('noData', 0)) + '；跨层对照须先看观测日。'),
        'asOf': GEN_DATE, 'target': 'signal', 'weight': 0,
    })
for _d in (_rb_div or [])[:2]:
    _focus_items.append({
        'kind': '体系分歧', 'badge': '跨层对照', 'title': '配置 / 交易 / 张力不同步',
        'detail': _d, 'asOf': GEN_DATE, 'target': 'signal', 'weight': 0,
    })
if not _focus_items:
    _focus_items.append({'kind': '状态说明', 'badge': '今日焦点', 'title': '无新增异常',
                         'detail': '张力池、数据公布与数据健康均未触发展示阈值；这不代表风险消失。',
                         'asOf': GEN_DATE, 'target': 'signal', 'weight': 0})
_focus_ranked = sorted([x for x in _focus_items if x['weight'] > 0],
                       key=lambda x: x['weight'], reverse=True)
_focus_notes = [x for x in _focus_items if x['weight'] <= 0]
_focus_items = _focus_ranked + _focus_notes
for _fi in _focus_items:
    _fi['weight'] = round(_fi['weight'], 2)

DATA['focus'] = {
    'asOf': GEN_DATE, 'generatedAt': GEN_AT,
    'purpose': ('今天最该看的异常：自动发现张力 + 数据公布意外 + 数据健康告警 + 跨层分歧。'
                '每条都可跳回原板块核验；不排序方向、不给建议。'),
    'items': _focus_items,
    'counts': {'tension': len(_tp_obj.get('items') or []), 'releaseSurprise': len(_rel_rows),
               'dataIssue': _dh_issue, 'divergence': len(_rb_div), 'shown': len(_focus_items)},
    'note': ('焦点只是导航与聚合，不是新的结论层。严重度与意外幅度来自原模块现算；'
             '数据健康与分歧项权重为 0，仅作阅读提醒。'),
}
print('[gen_datajs] riskBudget/focus OK (分层=3, 轴对照=%d, 分歧=%d, 焦点=%d)'
      % (len(_rb_axes), len(_rb_div), len(_focus_items)), file=sys.stderr, flush=True)

_norm_neg_zero(DATA)
out = HEADER + 'const DATA = ' + json.dumps(DATA, ensure_ascii=False, indent=2) + ';\n'
with open(REPO_DIR / 'data.js', 'w', encoding='utf-8', newline='\n') as f:
    f.write(out)
print('[gen_datajs] DONE — data.js generated:', len(out), 'chars, sections:', list(DATA.keys()), file=sys.stderr, flush=True)

# ---------- 缓存破坏: 更新 index.html 中 data.js 的版本号 ----------
ts = datetime.datetime.now().strftime('%Y%m%d%H%M%S')
idx_path = REPO_DIR / 'index.html'
try:
    with open(idx_path, 'r', encoding='utf-8') as f:
        html = f.read()
    # 替换 data.js 的版本号 (吃掉整个查询字符串, 避免残留 ?v=initial 之类)
    html = re.sub(r'data\.js(\?[^"]*)?', f'data.js?v={ts}', html)
    with open(idx_path, 'w', encoding='utf-8', newline='\n') as f:
        f.write(html)
    print(f'[gen_datajs] cache-bust updated: data.js?v={ts}', file=sys.stderr, flush=True)
except Exception as e:
    print(f'[gen_datajs] WARNING — failed to update index.html: {e}', file=sys.stderr, flush=True)
