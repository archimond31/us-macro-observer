#!/usr/bin/env python3
"""
build_data.py — 从官方公开数据源拉取真实数据，生成 data.js
=================================================================
数据源:
  - FRED fredgraph.csv      利率/信用/波动率/经济/资产价格/美联储资产负债表
  - NY Fed Markets API      SOFR / RRP / SRF
  - Treasury FiscalData     TGA 余额
  - Yahoo Finance (UA)      黄金/白银/ETF/外汇/NDX/RUT/波动率/30Y
  - BEA NIPA API (需 BEA_API_KEY)  最新实际GDP (T10101/5/6), 覆盖 FRED GDPC1 滞后
  - Atlanta Fed GDPNow (免key)       本季实时预估 (端点可能变更, 失败静默跳过)
  - CoinGlass API (需 COINGLASS_API_KEY)  BTC/ETH 现货 ETF 每日净流量 (flow-history, 替代被 Cloudflare 拦截的 farside)

自动计算: 日/周/月/半年变化 (1/5/21/126 个交易日)、1年历史分位数
输出: ../data.js
"""
import csv, io, json, os, sys, time, subprocess, re
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, date
from html import unescape
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
REPO_DIR = SCRIPT_DIR.parent

def http_get(url, timeout=25, use_ua=False, headers=None):
    """通过 curl 拉取。注意: 本环境代理对 Mozilla UA 会卡死，FRED/NYFed/DTS 必须不带 UA；Yahoo 需要 UA。
    --compressed 让 curl 自动接受并解压 gzip 响应 (Yahoo/CBOE 默认 gzip, 否则 json.loads 会因二进制头报 Expecting value)。"""
    last_err = None
    for attempt in range(3):
        try:
            cmd = ['curl', '-s', '--compressed', '--max-time', str(timeout)]
            if use_ua:
                cmd += ['-H', 'User-Agent: Mozilla/5.0 (Windows NT 10.0; Win64; x64)']
            for h in (headers or []):
                cmd += ['-H', h]
            cmd.append(url)
            r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout + 15, encoding='utf-8', errors='replace')
            if r.returncode == 0 and r.stdout.strip():
                return r.stdout
            last_err = f'curl exit {r.returncode}'
        except Exception as e:
            last_err = str(e)
        time.sleep(1.5 * (attempt + 1))
    raise RuntimeError(last_err or 'unknown')

# ---------- FRED ----------
def fred(series_id, days=380):
    end = datetime.now().strftime('%Y-%m-%d')
    start = (datetime.now() - timedelta(days=days)).strftime('%Y-%m-%d')
    url = f'https://fred.stlouisfed.org/graph/fredgraph.csv?id={series_id}&cosd={start}&coed={end}'
    try:
        text = http_get(url)
        rows = list(csv.reader(io.StringIO(text)))
        if len(rows) < 2: return []
        out = []
        for r in rows[1:]:
            if len(r) >= 2 and r[1] not in ('', '.'):
                # 校验日期格式, 防止 FRED 错误页/HTML 垃圾行进入序列 (如下架序列)
                if len(r[0]) != 10 or r[0][4] != '-' or r[0][7] != '-':
                    continue
                try: out.append((r[0], float(r[1])))
                except ValueError: pass
        return out
    except Exception as e:
        print(f'  [FRED:{series_id}] FAIL {e}')
        return []

# ---------- NY Fed ----------
def nyfed_sofr(n=130):
    try:
        data = json.loads(http_get(f'https://markets.newyorkfed.org/api/rates/secured/sofr/last/{n}.json'))
        return [(x['effectiveDate'], float(x['percentRate'])) for x in reversed(data.get('refRates', []))]
    except Exception as e:
        print(f'  [NYFED:SOFR] FAIL {e}'); return []

def nyfed_rrp(n=130):
    try:
        data = json.loads(http_get(f'https://markets.newyorkfed.org/api/rates/reverserepo/all/last/{n}.json'))
        ops = data.get('repo', {}).get('operations', [])
        out = []
        for x in reversed(ops):
            amt = x.get('totalAmtAccepted') or x.get('totalAmtSubmitted')
            if amt: out.append((x['operationDate'], float(amt) / 1e9))  # → $B
        return out
    except Exception as e:
        print(f'  [NYFED:RRP] FAIL {e}'); return []

def nyfed_srf(n=60):
    try:
        data = json.loads(http_get(f'https://markets.newyorkfed.org/api/rates/standingrepo/all/last/{n}.json'))
        ops = data.get('repo', {}).get('operations', [])
        out = []
        for x in reversed(ops):
            amt = x.get('totalAmtAccepted') or 0
            out.append((x['operationDate'], float(amt) / 1e6))  # → $M
        return out
    except Exception as e:
        print(f'  [NYFED:SRF] FAIL {e}'); return []

# ---------- TGA (Treasury General Account) ----------
# 首选 FRED 官方序列 WTREGEN (单位 $M=百万美元, 美联储 H.4.1 口径, 即市场普遍引用的 TGA 余额)
# 注意: 旧代码用的 WTREGENL 在 FRED 上不存在(返回404), 会静默回退到易错的 Treasury DTS
def fetch_tga_fred(days=420):
    s = fred('WTREGEN', days=days)
    if not s:
        return []
    return [(d, v / 1000.0) for d, v in s]   # $M → $B

# 兜底: Treasury FiscalData DTS (日度, 但字段口径有歧义, 仅作回退)
def fetch_tga_dts(days=380):
    start = (datetime.now() - timedelta(days=days)).strftime('%Y-%m-%d')
    out = []
    for page in range(1, 5):
        url = ('https://api.fiscaldata.treasury.gov/services/api/fiscal_service/v1/accounting/dts/operating_cash_balance'
               f'?filter=record_date:gte:{start}&sort=-record_date&page%5Bsize%5D=400&page%5Bnumber%5D={page}')
        try:
            data = json.loads(http_get(url))
        except Exception as e:
            print(f'  [DTS:TGA] page{page} FAIL {e}'); break
        rows = data.get('data', [])
        if not rows: break
        for x in rows:
            if x.get('account_type', '').startswith('Treasury General Account'):
                # close_today_bal 对 Opening Balance 行恒为字符串 "null", 需 fallback 到 open_today_bal
                bal = x.get('close_today_bal')
                if not bal or bal == 'null':
                    bal = x.get('open_today_bal')
                if bal and bal != 'null':
                    out.append((x['record_date'], float(bal) / 1e3))  # $M → $B
        if rows[-1].get('record_date', '9999') <= start:
            break
    seen = {}
    for d, v in out: seen[d] = v
    return sorted(seen.items())

def fetch_tga(days=420):
    """TGA 主源: FRED WTREGEN (H.4.1 口径); 当 FRED 明显滞后时, 用 Treasury DTS 补齐最新日度数据。
    实测 FRED WTREGEN 常滞后 5-7 天, 而 DTS 通常次日更新, 因此以"最新日期"为准做源选择。"""
    fred_s = fetch_tga_fred(days)
    dts_s = fetch_tga_dts(days)
    fred_last = fred_s[-1][0] if fred_s else None
    dts_last = dts_s[-1][0] if dts_s else None
    # 日期比较: 取更晚的数据源; 若相等则优先 FRED (H.4.1 市场通用口径)
    if fred_s and (not dts_s or fred_last >= dts_last):
        if dts_last and fred_last < dts_last:
            # 不会走到, 但保留逻辑对称
            print(f'  [TGA] FRED WTREGEN 最新 {fred_last}, DTS 更新到 {dts_last}; 主源仍用 FRED')
        return fred_s
    if dts_s:
        print(f'  [TGA] FRED WTREGEN 最新 {fred_last}, 改用更及时的 Treasury DTS ({dts_last})')
        return dts_s
    return fred_s if fred_s else []

# ---------- PMI (FRED 已下架 ISM 序列 NAPMPMI/NAPM; 改用 S&P Global 美国 PMI, 经 Trading Economics 稳定抓取) ----------
# 静态底座: S&P Global 美国 PMI **终值** (final, 非 flash)。来源为 sigmanomics 发布史(数据来自 FMP),
# 逐月与 Trading Economics 新闻稿交叉核对 (例: 2026-09 mfg 55.9 / 2026-07 svc 54.6 / 2026-06 svc 51.2)。
# 2026-07~09 曾是历史缺口: TE 指标页只公开最新月+前值月, 旧底座又在 2026-06 截止, 图上出现 6→10 月跳点。
# 本次把底座补齐到 2026-11, 并在 fetch_pmi() 中从上一份 raw_series.json 锁存已验证月份, 防止再次断档。
# 注意: 旧底座多处混用了 flash 或非 S&P 口径值 (如 2026-06 服务业 55.0, 实际终值 51.2), 已整体校正。
_STATIC_SPG_MFG = [
    ("2024-12-01",49.4),("2025-01-01",51.2),("2025-02-01",52.7),("2025-03-01",50.2),
    ("2025-04-01",50.2),("2025-05-01",52.0),("2025-06-01",52.9),("2025-07-01",49.8),
    ("2025-08-01",53.0),("2025-09-01",52.0),("2025-10-01",52.5),("2025-11-01",52.2),
    ("2025-12-01",51.8),("2026-01-01",52.4),("2026-02-01",51.6),("2026-03-01",52.3),
    ("2026-04-01",54.5),("2026-05-01",55.1),("2026-06-01",55.7),("2026-07-01",53.9),
    ("2026-08-01",53.9),("2026-09-01",55.9),("2026-10-01",54.9),("2026-11-01",53.8),
]
_STATIC_SPG_SVC = [
    ("2024-12-01",56.8),("2025-01-01",52.9),("2025-02-01",51.0),("2025-03-01",54.4),
    ("2025-04-01",50.8),("2025-05-01",53.7),("2025-06-01",52.9),("2025-07-01",55.7),
    ("2025-08-01",54.5),("2025-09-01",54.2),("2025-10-01",54.8),("2025-11-01",54.1),
    ("2025-12-01",52.5),("2026-01-01",52.7),("2026-02-01",51.7),("2026-03-01",49.8),
    ("2026-04-01",51.0),("2026-05-01",50.7),("2026-06-01",51.2),("2026-07-01",54.6),
    ("2026-08-01",56.5),("2026-09-01",58.8),("2026-10-01",56.1),("2026-11-01",53.8),
]

def _month_num(name):
    """英文月份名(含 Sept 等写法)→ 1-12; 失败返回 None。"""
    key = name[:3].title()
    for fmt, val in (('%b', key), ('%B', name)):
        try:
            return datetime.strptime(val, fmt).month
        except ValueError:
            pass
    return None

def _infer_year(month, explicit, other_month, other_year, today):
    """TE 常把年份只写在后一个月份上('... in November from ... in October of 2026');
    最新月缺年份时从前值月份推, 跨年(1月 vs 12月)自动 +1。"""
    if explicit:
        return int(explicit)
    if other_year:
        return int(other_year) + (1 if month < other_month else 0)
    return today.year + (0 if month <= today.month else -1)

def _te_indicator_latest(html, today=None):
    """从 TE 指标页 meta description 提取最新值 + 前值。
    2026 起文案形如 'decreased to 53.80 points in November from 54.90 points in October of 2026',
    旧正则要求月份后紧跟年份, 永远匹配不到 → 每季都回退静态底座。"""
    today = today or date.today()
    m = re.search(r'<meta id="metaDesc" name="description" content="([^"]+)"', html)
    text = unescape(m.group(1)) if m else ''
    if not text:
        m = re.search(r'<div role="tabpanel" class="tab-pane" id="stats">(.*?)</h2>', html, re.S)
        text = unescape(re.sub(r'<[^>]+>', ' ', m.group(1))) if m else ''
    pat = re.compile(
        r'to\s+(-?[\d.]+)\s+points?\s+in\s+([A-Za-z]+)'
        r'(?:\s+of\s+((?:19|20)\d{2}))?'
        r'(?:\s+from\s+(-?[\d.]+)\s+points?\s+in\s+([A-Za-z]+)'
        r'(?:\s+of\s+((?:19|20)\d{2}))?)?', re.I)
    m = pat.search(text)
    if not m:
        return None
    v1, mon1, y1, v2, mon2, y2 = m.groups()
    m1, m2 = _month_num(mon1), (_month_num(mon2) if mon2 else None)
    if m1 is None:
        return None
    y2 = _infer_year(m2, y2, m1, y1, today) if m2 else None
    y1 = _infer_year(m1, y1, m2, y2, today)
    return {'latest': (f'{y1}-{m1:02d}-01', float(v1)),
            'previous': (f'{y2}-{m2:02d}-01', float(v2)) if m2 else None}

def _te_related_latest(html, label):
    """从 TE 指标页 Related 表解析指标 Last/Previous/Reference, 如 NY Empire State Manufacturing Index。"""
    for row in re.findall(r'<tr[^>]*>(.*?)</tr>', html, re.S):
        cells = [re.sub(r'\s+', ' ', unescape(re.sub(r'<[^>]+>', ' ', c))).strip()
                 for c in re.findall(r'<t[dh][^>]*>(.*?)</t[dh]>', row, re.S)]
        if len(cells) >= 5 and label.lower() in cells[0].lower():
            dm = re.search(r'([A-Za-z]+)\s+((?:19|20)\d{2})', cells[4])
            if not dm:
                continue
            mon, yr = _month_num(dm.group(1)), int(dm.group(2))
            if mon is None:
                continue
            try:
                prev = (f'{yr - (1 if mon == 1 else 0):04d}-{mon - 1 or 12:02d}-01', float(cells[2]))
            except ValueError:
                prev = None
            return {'latest': (f'{yr}-{mon:02d}-01', float(cells[1])), 'previous': prev}
    return None

def _te_pmi_latest(slug, today=None):
    """抓取 Trading Economics 某 PMI 页面最新值+月份, 返回 _te_indicator_latest 结构或 None。"""
    try:
        html = http_get(f'https://tradingeconomics.com/united-states/{slug}', timeout=15, use_ua=True)
    except Exception as e:
        print(f'  [PMI] TE {slug} 抓取失败: {e}'); return None
    obs = _te_indicator_latest(html, today)
    if not obs:
        print(f'  [PMI] TE {slug} 未匹配到数值')
    return obs

def _pmi_merge(base, *observations):
    """把 (date,value) 合并进 base(按月去重, 新值覆盖旧值), 保留最近 36 个月。"""
    d = {}
    for dt, v in base:
        d[dt[:7]] = v
    for obs in observations:
        if obs and obs[0]:
            d[obs[0][:7]] = obs[1]
    return [(k + '-01', d[k]) for k in sorted(d)][-36:]

def _pmi_cached():
    """从上一份 raw_series.json 锁存 PMI 月度值。
    TE 指标页只暴露最新月+前值月, 若 CI 连续跳过某月, 仅靠静态底座会再次断档。
    缓存只用于补齐底座未覆盖的月份, 静态终值优先, TE 实时观测最高优先。"""
    out = {'mfg': [], 'svc': []}
    p = SCRIPT_DIR / 'raw_series.json'
    if not p.exists():
        return out
    try:
        d = json.loads(p.read_text(encoding='utf-8'))
        for k in out:
            v = d.get(k, [])
            if isinstance(v, list):
                out[k] = [(str(a)[:10], float(b)) for a, b in v
                          if b not in (None, '', '.')]
    except Exception as e:
        print(f'  [PMI] 历史缓存读取失败(忽略): {e}')
    return out

def fetch_pmi(today=None):
    """
    获取美国 PMI (制造业 + 服务业), 口径统一为 S&P Global **终值**(非 flash)。
    FRED 的 ISM 序列(NAPMPMI/NAPM)已下架; TE 页面 manufacturing-pmi / services-pmi 提供最新月+前值月。
    返回 {'mfg':[(d,v)...], 'svc':[...], 'is_fallback':bool, 'asof':str}
    - 实时抓取成功: 缓存 + 终值底座 + 最新两月观测合并, is_fallback=False
    - 实时抓取彻底失败: 退回缓存/终值底座, is_fallback=True (前端需打明确警告标)
    - 缓存来自上一份 raw_series.json, 防止 TE 只暴露两月导致历史跳点
    """
    mfg = _te_pmi_latest('manufacturing-pmi', today)
    svc = _te_pmi_latest('services-pmi', today)
    is_fallback = not (mfg or svc)
    cache = _pmi_cached()
    mfg_obs = ([mfg['latest']] + ([mfg['previous']] if mfg['previous'] else [])) if mfg else []
    svc_obs = ([svc['latest']] + ([svc['previous']] if svc['previous'] else [])) if svc else []
    # 顺序: 缓存(补历史) → 静态终值底座(校正) → TE 实时观测(最新), 后写覆盖先写。
    mfg_s = _pmi_merge(cache['mfg'] + _STATIC_SPG_MFG, *mfg_obs)
    svc_s = _pmi_merge(cache['svc'] + _STATIC_SPG_SVC, *svc_obs)
    asof = max((d[:7] for d, _ in mfg_obs + svc_obs), default=None)
    print(f'  [PMI] S&P Global → mfg {mfg_obs}, svc {svc_obs} (fallback={is_fallback}, asof={asof})')
    return {'mfg': mfg_s, 'svc': svc_s, 'is_fallback': is_fallback, 'asof': asof}

# ---------- Empire State Manufacturing (NY Fed, FRED 无此序列) ----------
# 静态兜底: Empire State 总体经济活动指数 (扩散指数, >0 扩张)
_STATIC_EMPIRE = [
    ("2025-01-01",-5.1),("2025-02-01",-6.3),("2025-03-01",-7.0),("2025-04-01",-9.0),
    ("2025-05-01",-8.4),("2025-06-01",-8.2),("2025-07-01",-6.2),("2025-08-01",-10.6),
    ("2025-09-01",-13.2),("2025-10-01",-13.5),("2025-11-01",-16.2),("2025-12-01",-14.5),
    ("2026-01-01",-10.2),("2026-02-01",-18.7),("2026-03-01",-24.4),("2026-04-01",-34.8),
    ("2026-05-01",-28.5),("2026-06-01",-12.6),("2026-07-01",-0.6),
]

def fetch_empire():
    """
    获取纽约联储 Empire State 制造业指数 (总体经济活动扩散指数)。
    FRED 不收录此序列。NY Fed overview 页的数值由 JS 动态加载, 静态 HTML 抓不到;
    TE 的 empire-state-manufacturing-index 页也已改成通用落地页 → 改用 TE
    manufacturing-pmi 页 Related 表里的 'NY Empire State Manufacturing Index' 行。
    返回 {'data':[...], 'is_fallback':bool, 'asof':str}
    """
    obs = None
    try:
        html = http_get('https://tradingeconomics.com/united-states/manufacturing-pmi', timeout=15, use_ua=True)
        obs = _te_related_latest(html, 'Empire State Manufacturing Index')
    except Exception as e:
        print(f'  [Empire] TE 抓取失败: {e}')

    if obs:
        d = {dt[:7]: v for dt, v in _STATIC_EMPIRE}
        for dt, v in [obs['latest']] + ([obs['previous']] if obs['previous'] else []):
            d[dt[:7]] = v
        data = [(k + '-01', d[k]) for k in sorted(d)][-24:]
        print(f'  [Empire] latest {obs["latest"]}, fallback=False')
        return {'data': data, 'is_fallback': False, 'asof': obs['latest'][0][:7]}
    print(f'  [Empire] 所有源失败, 使用静态兜底 ({len(_STATIC_EMPIRE)} pts)')
    return {'data': list(_STATIC_EMPIRE), 'is_fallback': True, 'asof': None}

# (deprecated) 以下 fetch_ism_pmi 为旧实现, 已被 fetch_pmi 取代, 保留仅供回溯
# ---------- ISM PMI (FRED 已下架 NAPMPMI/NAPM, 从替代源抓取) ----------
def _parse_ism_csv(text):
    """解析 CSV 格式的 ISM PMI 数据为 [(date, value), ...]"""
    out = []
    try:
        rows = list(csv.reader(io.StringIO(text)))
        for r in rows[1:]:  # skip header
            if len(r) >= 2 and r[1].strip():
                try:
                    # 支持 "Jun 30, 2026" 或 "2026-06-30" 格式
                    ds = r[0].strip()
                    if ',' in ds:
                        dt = datetime.strptime(ds, '%b %d, %Y')
                        ds = dt.strftime('%Y-%m-%d')
                    elif len(ds) == 10 and ds[4] == '-':
                        pass  # already YYYY-MM-DD
                    else:
                        continue
                    out.append((ds, float(r[1])))
                except (ValueError, TypeError):
                    continue
    except Exception:
        pass
    return out

def fetch_ism_pmi():
    """
    获取 ISM 制造业 PMI 和服务业(非制造业) PMI。
    FRED 的 NAPMPMI/NAPM 已返回 404, 改用多源回退策略:
      1) ycharts.com (HTML table 解析)
      2) 静态近期数据兜底 (确保前端不空白)
    返回 {'mfg': [...], 'svc': [...]} 每个 [...] 为 [(date_str, value), ...]
    """
    result = {'mfg': [], 'svc': []}

    # 源1: ycharts.com — 有历史数据表格
    try:
        html = http_get('https://ycharts.com/indicators/us_pmi', timeout=15)
        # 提取 <td> 中的日期和数值: 模式如 "June 30, 2026" + "53.30"
        import re as _re
        # ycharts 表格每行: <td>Month Day, Year</td><td>Value</td>
        td_pairs = _re.findall(r'<td[^>]*>([^<]+)</td>\s*<td[^>]*>([\d.]+)</td>', html)
        if len(td_pairs) >= 12:  # 至少 12 个月数据才可信
            mfg = []
            for dstr, vstr in td_pairs[-36:]:  # 最近 36 个月
                try:
                    dt = datetime.strptime(dstr.strip(), '%B %d, %Y')
                    mfg.append((dt.strftime('%Y-%m-%d'), float(vstr)))
                except (ValueError, TypeError):
                    continue
            if mfg:
                result['mfg'] = mfg
                print(f'  [ISM:PMI] ycharts → {len(mfg)} pts (mfg), latest {mfg[-1]}')
    except Exception as e:
        print(f'  [ISM:PMI] ycharts 失败: {e}')

    # 源2: 服务业 PMI 也尝试从 ycharts 抓取 (不同 URL)
    if not result['svc']:
        try:
            html = http_get('https://ycharts.com/indicators/us_non_manufacturing_pmi', timeout=15)
            import re as _re
            td_pairs = _re.findall(r'<td[^>]*>([^<]+)</td>\s*<td[^>]*>([\d.]+)</td>', html)
            if len(td_pairs) >= 12:
                svc = []
                for dstr, vstr in td_pairs[-36:]:
                    try:
                        dt = datetime.strptime(dstr.strip(), '%B %d, %Y')
                        svc.append((dt.strftime('%Y-%m-%d'), float(vstr)))
                    except (ValueError, TypeError):
                        continue
                if svc:
                    result['svc'] = svc
                    print(f'  [ISM:PMI] ycharts → {len(svc)} pts (svc), latest {svc[-1]}')
        except Exception as e:
            print(f'  [ISM:PMI] ycharts svc 失败: {e}')

    # 兜底: 如果上述源全部失败, 使用静态近期数据 (手动更新, 标记来源)
    if not result['mfg']:
        # 2024-01 ~ 2026-06 的 ISM 制造业 PMI 历史值 (来源: ISM 官方发布 / Investing.com 存档)
        # 格式: (YYYY-MM-DD, value) — 日期设为每月第一个工作日
        _static_mfg = [
            ("2024-01-02",49.1),("2024-02-01",47.8),("2024-03-01",50.3),("2024-04-01",49.2),
            ("2024-05-01",48.5),("2024-06-01",48.7),("2024-07-01",46.8),("2024-08-01",47.2),
            ("2024-09-01",47.2),("2024-10-01",46.5),("2024-11-01",48.4),("2024-12-02",49.2),
            ("2025-01-07",49.3),("2025-02-03",48.4),("2025-03-03",50.3),("2025-04-01",49.0),
            ("2025-05-01",48.7),("2025-06-02",48.5),("2025-07-01",49.0),("2025-08-01",48.0),
            ("2025-09-02",48.7),("2025-10-01",49.1),("2025-11-03",48.7),("2025-12-01",48.2),
            ("2026-01-05",47.9),("2026-02-02",52.6),("2026-03-02",52.4),("2026-04-01",52.7),
            ("2026-05-01",54.0),("2026-07-01",53.3),
        ]
        result['mfg'] = _static_mfg
        print(f'  [ISM:PMI] ⚠ 使用静态兜底数据 ({len(_static_mfg)} pts, latest {_static_mfg[-1]})')

    if not result['svc']:
        _static_svc = [
            ("2024-01-03",52.0),("2024-02-02",52.6),("2024-03-01",53.4),("2024-04-01",50.4),
            ("2024-05-01",51.8),("2024-06-03",53.8),("2024-07-01",51.6),("2024-08-01",50.9),
            ("2024-09-03",54.1),("2024-10-01",56.0),("2024-11-03",55.0),("2024-12-03",53.4),
            ("2025-01-07",54.1),("2025-02-03",53.4),("2025-03-03",54.9),("2025-04-01"),
            ("2025-05-01",53.6),("2025-06-03"),("2025-07-01",52.7),("2025-08-01"),
            ("2025-09-02"),("2025-10-01"),("2025-11-03"),("2025-12-03"),
            ("2026-01-05",54.6),("2026-02-02"),("2026-03-02"),("2026-04-01"),
            ("2026-05-01"),("2026-07-01"),
        ]
        # 补全缺失值 (服务业 PMI 通常在 50-57 区间)
        _svc_full = []
        _prev = 53.0
        for i, item in enumerate(_static_svc):
            if len(item) == 2:
                _svc_full.append(item)
                _prev = item[1]
            else:
                # 用前值填充缺失
                _ds = item[0]
                _svc_full.append((_ds, _prev))
        result['svc'] = _svc_full
        print(f'  [ISM:PMI] ⚠ 服务业 PMI 使用静态兜底数据 ({len(_svc_full)} pts)')

    return result

# ---------- Yahoo ----------
def yahoo(symbol, rng='2y'):
    enc = symbol.replace('^', '%5E').replace('=', '%3D')
    last_err = None
    for host in ('query1', 'query2'):
        url = f'https://{host}.finance.yahoo.com/v8/finance/chart/{enc}?range={rng}&interval=1d'
        try:
            data = json.loads(http_get(url, use_ua=True,
                                       headers=['Accept: application/json', 'Accept-Language: en-US,en;q=0.9']))
            res = data['chart']['result'][0]
            ts = res.get('timestamp', [])
            closes = res['indicators']['quote'][0]['close']
            out = []
            for t, c in zip(ts, closes):
                if c is not None:
                    out.append((datetime.utcfromtimestamp(t).strftime('%Y-%m-%d'), float(c)))
            if out:
                return out
            last_err = 'empty series'
        except Exception as e:
            last_err = str(e)
        time.sleep(1.0)
    print(f'  [YH:{symbol}] FAIL {last_err}')
    return []


def merge_series(base, overlay, min_overlay_len=30):
    """用 base 的长历史回填 overlay，再用 overlay 的最近值覆盖。
    用于 Yahoo 实时源偶发短历史时，用 FRED 等官方源补全长序列。
    要求 overlay 至少 min_overlay_len 个点才执行覆盖，避免完全用死数据替换实时值。
    返回按日期排序的 [(date, value), ...]。"""
    if not base:
        return overlay
    if not overlay or len(overlay) < min_overlay_len:
        return base
    merged = dict(base)
    for d, v in overlay:
        merged[d] = v
    return sorted(merged.items())

def cboe_vol(file_name):
    """CBOE 官方日度波动率历史 CSV 兜底 (VIX/GVZ/OVX)。
    FRED 已下架 VIXCLS/OVXCLS/GVZCLS, Yahoo 又常抽风, 故 CBOE 官方 CSV 作最后兜底。返回 [(date, close), ...] 或 []。"""
    url = f'https://cdn.cboe.com/api/global/us_indices/daily_prices/{file_name}'
    try:
        text = http_get(url, use_ua=True, headers=['Accept: text/csv'])
        rows = list(csv.reader(io.StringIO(text)))
        if len(rows) < 2:
            return []
        hdr = [h.strip().lower() for h in rows[0]]
        di = next((i for i, h in enumerate(hdr) if 'date' in h), -1)
        ci = next((i for i, h in enumerate(hdr) if 'close' in h), -1)
        if di < 0 or ci < 0:
            return []
        out = []
        for r in rows[1:]:
            if len(r) > max(di, ci) and r[di] and r[ci] not in ('', '.'):
                try:
                    out.append((r[di], float(r[ci])))
                except ValueError:
                    pass
        return out
    except Exception as e:
        print(f'  [CBOE:{file_name}] FAIL {e}')
        return []
        return []

# ---------- Crypto ETF 流量 (CoinGlass API, 需免费 key: coinglass.com) ----------
# 抓取 BTC / ETH 现货 ETF 日度净流量(百万美元), 失败则返回空(不阻塞管线)
def http_get_auth(url, api_key, params=None, timeout=20):
    """带 API key header 的 curl 拉取 (CoinGlass 等需 header 鉴权的源)。"""
    import urllib.parse as _up
    if params:
        url = url + ('&' if '?' in url else '?') + _up.urlencode(params)
    last_err = None
    for attempt in range(3):
        try:
            cmd = ['curl', '-s', '--max-time', str(timeout),
                   '-H', f'CG-API-KEY: {api_key}',
                   '-H', 'Accept: application/json']
            cmd.append(url)
            r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout + 15, encoding='utf-8', errors='replace')
            if r.returncode == 0 and r.stdout.strip():
                return r.stdout
            last_err = f'curl exit {r.returncode}'
        except Exception as e:
            last_err = str(e)
        time.sleep(1.5 * (attempt + 1))
    raise RuntimeError(last_err or 'unknown')

def fetch_coinglass_etf_flows(key, days=60):
    """从 CoinGlass /api/etf/{bitcoin,ethereum}/flow-history 抓取每日净流量。
    返回 {'btc':[(date,flow$M),...], 'eth':[...]} 或 None(无 key/失败)。"""
    if not key:
        print('  [ETF:CoinGlass] 未配置 COINGLASS_API_KEY, 跳过')
        return None
    base = 'https://open-api-v4.coinglass.com/api/etf'
    out = {'btc': [], 'eth': []}
    for asset, outkey in (('bitcoin', 'btc'), ('ethereum', 'eth')):
        try:
            url = f'{base}/{asset}/flow-history'
            txt = http_get_auth(url, key, params={'interval': '1d', 'limit': days}, timeout=20)
            js = json.loads(txt)
            if not js or js.get('code') != '0' or not js.get('data'):
                print(f'  [ETF:CoinGlass:{asset}] 无数据 code={js.get("code") if js else "none"}')
                continue
            rows = []
            for row in js['data']:
                ts = row.get('timestamp'); flow = row.get('flow_usd')
                if ts is None or flow is None:
                    continue
                ds = datetime.utcfromtimestamp(int(ts) / 1000).strftime('%Y-%m-%d')
                rows.append((ds, round(flow / 1e6, 1)))
            rows.sort()
            out[outkey] = rows
            if rows:
                print(f'  [ETF:CoinGlass:{asset}] → {len(rows)} 条, 最新 {rows[-1]}')
        except Exception as e:
            print(f'  [ETF:CoinGlass:{asset}] FAIL {e}')
    if not (out['btc'] or out['eth']):
        return None
    return out

# ---------- BEA 官方 API (需免费 key: apps.bea.gov/api/signup) ----------
# 提供比 FRED GDPC1 更当前的"已发布实际 GDP":
#   T10101 = 实际GDP环比年化% (Line 1 "Gross domestic product")
#   T10105 = 名义GDP水平 (十亿$, 当前$)
#   T10106 = 实际GDP水平 (十亿$, 链式2017$, 与 FRED GDPC1 同单位)
# 单位与 FRED 完全一致, 可直接覆盖 S['gdp_real']/S['gdp']
_QE = {'1': '03-31', '2': '06-30', '3': '09-30', '4': '12-31'}
def _q_end(qtr):
    """'2026Q2' -> '2026-06-30'"""
    try:
        return f'{qtr[:4]}-{_QE[qtr[5]]}'
    except Exception:
        return qtr

def fetch_bea_gdp(key, years='2024,2025,2026'):
    if not key:
        return None
    base = 'https://apps.bea.gov/api/data'
    def get(table):
        url = (f'{base}?UserID={key}&method=GetData&DatasetName=NIPA&TableName={table}'
               f'&Frequency=Q&Year={years}&ResultFormat=JSON')
        try:
            txt = http_get(url, timeout=30)
            j = json.loads(txt)
            data = j['BEAAPI']['Results']['Data']
        except Exception as e:
            print(f'  [BEA] {table} 拉取失败: {e}')
            return []
        out = []
        for row in data:
            if row.get('LineNumber') == '1' and row.get('LineDescription') == 'Gross domestic product':
                try:
                    out.append((_q_end(row['TimePeriod']), float(row['DataValue'])))
                except Exception:
                    pass
        return sorted(out)
    real_q = get('T10101')     # 实际GDP环比年化%
    nom_lv = get('T10105')     # 名义GDP水平
    real_lv = get('T10106')     # 实际GDP水平
    if not (real_lv or nom_lv or real_q):
        return None
    return {'real_qoq': real_q, 'nominal_level': nom_lv, 'real_level': real_lv}

# ---------- Atlanta Fed GDPNow (本季实时预估, 免 key) ----------
# 该站公开 JSON 端点多次变更, 这里多候选 URL + 柔性解析; 全部失败则静默跳过 (不阻塞管线)
def fetch_gdpnow():
    candidates = [
        'https://www.atlantafed.org/research/controllers/summaryofcomments.json',
        'https://www.atlantafed.org/research/controllers/gdpnowall.json',
        'https://www.atlantafed.org/api/gdpnow/',
    ]
    for url in candidates:
        try:
            txt = http_get(url, timeout=12, use_ua=True)
            j = json.loads(txt)
        except Exception:
            continue
        now = asof = qtr = None
        if isinstance(j, dict):
            now = j.get('nowcast') or j.get('value')
            asof = j.get('asofdate') or j.get('date') or j.get('asOfDate')
            qtr = j.get('forecastquarter') or j.get('quarter')
            sub = j.get('gdpnow')
            if (now is None) and isinstance(sub, list) and sub:
                now = sub[-1].get('nowcast') or sub[-1].get('value')
                asof = asof or sub[-1].get('asofdate') or sub[-1].get('date')
                qtr = qtr or sub[-1].get('quarter') or sub[-1].get('forecastquarter')
        if now is None:
            continue
        try:
            v = float(now)
        except Exception:
            continue
        d = None
        if asof:
            try: d = datetime.strptime(asof, '%Y-%m-%d').strftime('%Y-%m-%d')
            except Exception: d = None
        d = d or datetime.now().strftime('%Y-%m-%d')
        print(f'  [GDPNow] 本季预估 {v}% (截至 {asof}, {qtr or "?"})')
        return [(d, v)]
    return None

# ---------- 美国国债拍卖利率 (Treasury Fiscal Data, 公开免 key) ----------
def fetch_treasury_auctions(lookback_years=2.5):
    """抓取各期限美国国债拍卖中标利率与需求指标, 归并到 canonical tenor。
    源: U.S. Treasury Fiscal Data auctions_query API (公开, 免 API key)。
    返回结构化 dict:
      { as_of, source, note,
        tenors: [ { key,label,group,type,
                     latest:{date,rate,rate_type,prev_date,prev_rate,change_bp,
                             bid_to_cover,indirect_pct,offering_b,reopening,security_term},
                     history:[{date,rate}, ...] }, ... ] }   # 升序 by tenor
    失败返回 None (不阻塞主管线)。
    """
    def _f(x):
        try: return float(x) if x not in (None, 'null', '') else None
        except Exception: return None
    def _billion(x):
        v = _f(x)
        return round(v / 1e9, 2) if v is not None else None
    def _pct(num, den):
        n, d = _f(num), _f(den)
        if n is None or d is None or d == 0: return None
        return round(n / d * 100, 1)
    def _st_label(g):
        return {'bill': 'Bill 国库券', 'note': 'Note 中期票据', 'bond': 'Bond 长期国债', 'tips': 'TIPS 通胀保值'}.get(g, g)

    import datetime as _dt
    start = (_dt.datetime.now() - _dt.timedelta(days=int(lookback_years * 365))).strftime('%Y-%m-%d')
    base = 'https://api.fiscaldata.treasury.gov/services/api/fiscal_service/v1/accounting/od/auctions_query'
    fields = ('auction_date,record_date,security_type,security_term,original_security_term,'
              'inflation_index_security,'
              'high_yield,high_investment_rate,high_discnt_rate,bid_to_cover_ratio,'
              'offering_amt,total_accepted,indirect_bidder_accepted,reopening')
    # 注意: API 中 TIPS 的 security_type 是 'Note'/'Bond' (并带 inflation_index_security='Yes'),
    # 并非 'TIPS'; 国库券的 original_security_term 不可靠(重开发行为 17-Week 等), 须用 security_term 基准期限。
    # 因此: 国库券按 security_term 精确匹配基准期限; 附息国债/债券按 security_term 精确匹配; TIPS 按 original_security_term 匹配并跳过重开发行(同期限)。
    BILL_TERMS = {  # security_term -> (key, label, group)
        '4-Week': ('auct_4w', '4周', 'bill'), '8-Week': ('auct_8w', '8周', 'bill'),
        '13-Week': ('auct_13w', '13周', 'bill'), '26-Week': ('auct_26w', '26周', 'bill'),
        '52-Week': ('auct_52w', '52周', 'bill'),
    }
    NOMINAL_TERMS = {  # security_term -> (key, label, group)
        '2-Year': ('auct_2y', '2年', 'note'), '3-Year': ('auct_3y', '3年', 'note'),
        '5-Year': ('auct_5y', '5年', 'note'), '7-Year': ('auct_7y', '7年', 'note'),
        '10-Year': ('auct_10y', '10年', 'note'), '20-Year': ('auct_20y', '20年', 'note'),
        '30-Year': ('auct_30y', '30年', 'bond'),
    }
    TIPS_T = {  # original_security_term -> (key, label, group)
        '5-Year': ('auct_tips5y', '5年 TIPS', 'tips'),
        '10-Year': ('auct_tips10y', '10年 TIPS', 'tips'),
        '30-Year': ('auct_tips30y', '30年 TIPS', 'tips'),
    }
    ORDER = ['auct_4w', 'auct_8w', 'auct_13w', 'auct_26w', 'auct_52w',
             'auct_2y', 'auct_3y', 'auct_5y', 'auct_7y', 'auct_10y', 'auct_20y', 'auct_30y',
             'auct_tips5y', 'auct_tips10y', 'auct_tips30y']
    KEYMETA = {}
    for _v in list(BILL_TERMS.values()) + list(NOMINAL_TERMS.values()) + list(TIPS_T.values()):
        KEYMETA[_v[0]] = (_v[1], _v[2])

    # 分页抓取 (urllib.request, 失败静默跳过不阻塞管线; CI 环境无本地代理, 直连 Treasury API)
    rows = []
    size = 5000
    for p in range(1, 25):
        url = (f'{base}?fields={fields}&filter=record_date:gte:{start}'
               f'&sort=-auction_date&page[size]={size}&page[number]={p}')
        try:
            req = urllib.request.Request(url, headers={'User-Agent': 'Mozilla/5.0'})
            j = json.load(urllib.request.urlopen(req, timeout=30))
        except Exception as e:
            print(f'  [AUCT] 第{p}页抓取失败: {e}')
            break
        batch = j.get('data', [])
        rows.extend(batch)
        total = j.get('meta', {}).get('total-count', 0)
        if not batch or len(rows) >= total:
            break

    if not rows:
        print('  [AUCT] 无数据返回, 跳过')
        return None

    buckets = {k: [] for k in ORDER}
    for r in rows:
        st = r.get('security_type')
        term = r.get('security_term')          # 基准期限标签 (bill/note/bond 最可靠)
        ot = r.get('original_security_term')
        is_tips = (r.get('inflation_index_security') == 'Yes')
        if is_tips and ot in TIPS_T:
            key, rtype = TIPS_T[ot][0], 'yield'
        elif st == 'Bill' and term in BILL_TERMS:
            key, rtype = BILL_TERMS[term][0], 'investment'
        elif st in ('Note', 'Bond') and term in NOMINAL_TERMS:
            key, rtype = NOMINAL_TERMS[term][0], 'yield'
        else:
            continue
        rate = _f(r.get('high_investment_rate')) if rtype == 'investment' else _f(r.get('high_yield'))
        if rate is None:
            continue  # 结果尚未出炉 (拍卖日=今日/未来)
        buckets[key].append({
            'date': r.get('auction_date'),
            'rate': rate, 'rate_type': rtype,
            'bid_to_cover': _f(r.get('bid_to_cover_ratio')),
            'offering_b': _billion(r.get('offering_amt')),
            'indirect_pct': _pct(r.get('indirect_bidder_accepted'), r.get('total_accepted')),
            'reopening': (r.get('reopening') == 'Yes'),
            'security_term': r.get('security_term'),
        })

    tenors = []
    as_of = None
    for key in ORDER:
        recs = sorted(buckets[key], key=lambda x: x['date'] or '')
        if not recs:
            continue
        meta = KEYMETA[key]
        latest = recs[-1]
        prev = recs[-2] if len(recs) >= 2 else None
        change_bp = round((latest['rate'] - prev['rate']) * 100, 1) if prev else None
        tenors.append({
            'key': key, 'label': meta[0], 'group': meta[1], 'type': _st_label(meta[1]),
            'latest': {
                'date': latest['date'], 'rate': latest['rate'], 'rate_type': latest['rate_type'],
                'prev_date': prev['date'] if prev else None,
                'prev_rate': prev['rate'] if prev else None,
                'change_bp': change_bp,
                'bid_to_cover': latest['bid_to_cover'],
                'indirect_pct': latest['indirect_pct'],
                'offering_b': latest['offering_b'],
                'reopening': latest['reopening'],
                'security_term': latest['security_term'],
            },
            'history': [{'date': x['date'], 'rate': x['rate']} for x in recs],
        })
        if as_of is None or (latest['date'] or '') > as_of:
            as_of = latest['date']

    if not tenors:
        print('  [AUCT] 归并后无有效期限, 跳过')
        return None
    print(f'  [AUCT] 抓取 {len(rows)} 条拍卖记录, 覆盖 {len(tenors)} 个期限, 最新拍卖日 {as_of}')
    return {
        'as_of': as_of,
        'source': 'U.S. Treasury Fiscal Data · auctions_query (公开免 key)',
        'note': '国库券按投资利率(债券等价收益率)列示; 附息国债/TIPS 按中标收益率(high yield)列示。Δbp 为相对前次同期限拍卖的中标利率变动。',
        'tenors': tenors,
    }

# ---------- 计算 ----------
def chg(series, back):
    """变化值: 最新 - back个点之前 (series按时间升序)"""
    if len(series) < back + 1: return None
    return series[-1][1] - series[-1 - back][1]

def pct_chg(series, back):
    if len(series) < back + 1: return None
    prev = series[-1 - back][1]
    if prev == 0: return None
    return (series[-1][1] / prev - 1) * 100

def percentile(series, window=252):
    """最新值在最近window个点中的分位 (0-100)"""
    vals = [v for _, v in series[-window:]]
    if len(vals) < 5: return 50
    cur = vals[-1]
    rank = sum(1 for v in vals if v <= cur)
    return round(rank / len(vals) * 100)

def tf(series, is_pct=False):
    """四尺度变化 dict: d/w/m/h6"""
    f = pct_chg if is_pct else chg
    return {
        'd': f(series, 1), 'w': f(series, 5),
        'm': f(series, 21), 'h6': f(series, 126)
    }

def fmt(v, digits=2, sign=True, unit=''):
    if v is None: return '—'
    s = f'{v:+.{digits}f}' if sign else f'{v:.{digits}f}'
    return s + unit

def last(series):
    return series[-1] if series else (None, None)

print('=' * 60)
print(' US Macro Observer · 真实数据管线')
print('=' * 60)
T0 = time.time()

# ================= 拉取全部序列 =================
S = {}  # series store
FRED_IDS = {
    # 利率
    'DGS1MO': 'dgs1mo', 'DGS3MO': 'dgs3mo', 'DGS6MO': 'dgs6mo', 'DGS1': 'dgs1',
    'DGS2': 'dgs2', 'DGS3': 'dgs3', 'DGS5': 'dgs5', 'DGS7': 'dgs7',
    'DGS10': 'dgs10', 'DGS20': 'dgs20', 'DGS30': 'dgs30',
    'DFII5': 'tips5', 'DFII10': 'tips10', 'DFII30': 'tips30', 'T10YIE': 'bei10',
    'DFEDTARU': 'ffr_up', 'DFEDTARL': 'ffr_lo', 'IORB': 'iorb', 'DPCREDIT': 'disc',
    'FEDFUNDS': 'ffr_eff',  # 有效联邦基金利率 (比 DFEDTARU/L 更当前, 用于目标区间回退)
    # 美联储资产负债表 (周度) — MBSST 已下架, MBS 持仓用 WSHOMCB
    'WALCL': 'walcl', 'TREAST': 'treast', 'WSHOMCB': 'mbst', 'WRESBAL': 'resbal',
    # 流动性
    'RRPONTSYD': 'rrp',
    # 信用 (ICE BofA OAS)
    'BAMLC0A0CM': 'ig', 'BAMLC0A4CBBB': 'bbb', 'BAMLH0A0HYM2': 'hy',
    'BAMLH0A1HYBB': 'bb', 'BAMLH0A2HYB': 'b', 'BAMLH0A3HYC': 'ccc',
    'BAMLC0A1CAAA': 'aaa', 'BAMLC0A2CAA': 'aa', 'BAMLC0A3CA': 'a',
    # 波动率 (VIX/OVX/GVZ 的 FRED CLS 序列已于 2014/2019 下架, 改从 Yahoo 取实时值, 见 YH_IDS)
    # 注意: VIX9D/VIX3M/SKEW 已被 FRED 下架 (CBOE 授权), 改从 Yahoo 取
    # 金融条件
    'NFCI': 'nfci',
    # 资产
    'SP500': 'spx', 'NASDAQCOM': 'ndx_comp', 'DJIA': 'dji',
    'DCOILWTICO': 'wti', 'DCOILBRENTEU': 'brent', 'DTWEXBGS': 'dxy_broad',
    'CBBTCUSD': 'btc', 'CBETHUSD': 'eth',
    # 经济
    'UNRATE': 'unrate', 'PAYEMS': 'payems', 'CPIAUCSL': 'cpi', 'CPILFESL': 'core_cpi',
    # CPI 未季调 (NSA) 序列: BLS 官方公布同比口径用未季调指数, 与 SA 口径差 ~0.1pp
    'CPIAUCNS': 'cpi_nsa', 'CPILFENS': 'core_cpi_nsa',
    'PCEPILFE': 'core_pce', 'PCEPI': 'pce', 'GDP': 'gdp', 'GDPC1': 'gdp_real',
    'WEI': 'wei',
    'PCEC96': 'pce_real', 'RSAFS': 'retail',
    'UMCSENT': 'umich', 'ICSA': 'claims', 'DGORDER': 'durables',
    # CPI 分项 (用于通胀拆解)
    'CPIENGSL': 'cpi_energy', 'CPIUFDSL': 'cpi_food', 'CUSR0000SAH1': 'cpi_shelter',
    'CUSR0000SASLE': 'cpi_core_svcs', 'CUSR0000SACL1E': 'cpi_core_goods',
    # Phase1: 劳动力市场
    'JTSJOL': 'jolts', 'JTS3000QUR': 'quits_rate', 'CES0500000003': 'wage_yoy',
    'CIVPART': 'participation', 'CCSA': 'cont_claims',
    # Phase1: 衰退信号
    'SAHMREALTIME': 'sahm_real', 'RECPROUSM156N': 'recession_prob',
    'T10Y3M': 't10y3m', 'STLFSI4': 'stlfsi',
    # Phase1: 通胀预期
    'T5YIFR': 't5y5y', 'MICH': 'mich_infl',
    # Phase1: 住房
    'MORTGAGE30US': 'mortgage30', 'HOUST': 'housing_starts',
    'CSUSHPINSA': 'case_shiller', 'PERMITNSA': 'permits',
    # 超级核心通胀: PCE 服务除能源除住房 (链式价格指数, 月度, 2017=100)
    # 原方案用 PCESV(名义水平)+PCESH(404) 相减; 改用 BEA 官方直接序列
    'IA001260M': 'supercore',
    # 地区联储调查: 费城联储制造业扩散指数 (月度, FRED 可用)
    # 纽约联储 Empire State 制造业 FRED 无此序列, 由 fetch_empire() 单独抓取
    'GACDFSA066MSFRBPHI': 'philly',
    # Phase1: 制造业/调查
    # 注意: FRED 已下架 ISM PMI 序列 (NAPMPMI/NAPM 均 404), 改用 fetch_pmi() 从 S&P Global (Trading Economics) 获取
    'INDPRO': 'indpro',
    # Phase1: 财政
    'FYFSGDA188S': 'deficit_gdp', 'GFDEBTN': 'debt_total',
    # Phase3: 信用违约率
    'DRSFRMACBS': 'default_rate',
}
# 低频序列需要更长窗口: 季度序列 1500d (~16个季度, 支持同比); 月度序列 760d (~25个月)
QUARTERLY = {'gdp', 'gdp_real', 'deficit_gdp', 'default_rate'}
MONTHLY = {'unrate', 'payems', 'cpi', 'core_cpi', 'cpi_nsa', 'core_cpi_nsa', 'core_pce', 'pce', 'pce_real', 'retail',
           'umich', 'durables', 'cpi_energy', 'cpi_food', 'cpi_shelter', 'cpi_core_svcs', 'cpi_core_goods',
           'jolts', 'quits_rate', 'wage_yoy', 'participation', 'cont_claims',
           'sahm_real', 'recession_prob', 'stlfsi', 'indpro',
           'mich_infl', 'mortgage30', 'housing_starts', 'case_shiller', 'permits',
           'mfg_pmi', 'svc_pmi', 'supercore', 'philly',
           # 补充: FEDFUNDS 月度末发布, Empire State 月度调查, 此前漏归类被按日度误判
           'ffr_eff', 'empire'}
# 周度序列: WEI(实时周度经济指数) 每周六更新, 用更宽阈值避免误报"过期"
WEEKLY = {'wei', 'gdpnow', 'nfci', 'claims', 'dxy_broad'}
# 慢发布序列: PCE 系列通常滞后 ~45-60 天发布, 用更宽阈值避免误报"过期"
SLOW_RELEASE = {'core_pce', 'pce', 'pce_real',
                'case_shiller'}  # Case-Shiller 房价滞后 ~2-3 月发布 (9月数据 12月初才出)

# ============ 新鲜度 SLA (按频率分级) ============
# FRED fredgraph.csv 只提供 observation_date(数据参考期), 不提供 release date。
# 月度序列的参考期是月初, 实际发布滞后约 30-45 天; 季度参考期是季初, 发布滞后约 90-120 天。
# 因此 age 一律按"参考期"计算, SLA 阈值 = 发布滞后 + 一个发布间隔 + 少量缓冲,
# 否则每一条正常月度序列都会被误报为"过期"(2026-12 实测 23 条 67 天月度序列假警报)。
ANNUAL = {'deficit_gdp'}   # 财政年度序列, 次年秋季才发布
FREQ_SLA = {
    'annual':       {'max_age': 560, 'label': '年度',       'release_lag': 300},
    'quarterly':    {'max_age': 250, 'label': '季度',       'release_lag': 120},
    'slow_monthly': {'max_age': 110, 'label': '慢发布月度', 'release_lag': 75},
    'monthly':      {'max_age': 78,  'label': '月度',       'release_lag': 45},
    'weekly':       {'max_age': 14,  'label': '周度',       'release_lag': 4},
    'daily':        {'max_age': 7,   'label': '日度',       'release_lag': 3},
}
def freq_of(key):
    if key in ANNUAL: return 'annual'
    if key in QUARTERLY: return 'quarterly'
    if key in SLOW_RELEASE: return 'slow_monthly'
    if key in MONTHLY: return 'monthly'
    if key in WEEKLY: return 'weekly'
    return 'daily'

# 核心分位数/regime 序列: 需要 ~1000 个交易日 (约 4 年) 支撑 252 日滚动分位与 1000 点历史中位数。
# 此前所有日频统一 380 天 (≈252 交易日), 只能勉强覆盖一个 252 窗口, 无法做跨周期分位。
# 仅对以下被 gen_datajs 做 hist_pct_rank / _ts_pctl / 跨周期比较的序列拉长, 其余保持 380 天以控制 raw_series 体积。
LONG_HISTORY = {
    'dgs10', 'dgs2', 'dgs30', 'tips10', 't5y5y', 'bei10', 'real',
    'sofr', 'nfci', 'dxy_broad', 'dxy', 'resbal',
    'spx', 'ndx_comp', 'dji', 'vix', 'vvix', 'move', 'skew',
    'hyg', 'lqd', 'credit', 'hy', 'ig', 'aaa', 'bbb',
}
for fid, key in FRED_IDS.items():
    days = 1500 if key in QUARTERLY else (760 if key in MONTHLY
            else (1500 if key in LONG_HISTORY else 380))
    S[key] = fred(fid, days=days)
    d, v = last(S[key])
    print(f'  FRED {fid:14s} → {len(S[key]):4d} pts, latest {d} = {v}')

# ---------- 财政序列时效修复 ----------
# GFDEBTN (debt_total) 在 FRED 常滞后 1-2 季; Treasury Fiscal Data 的 debt_to_penny 为日度且次日更新。
# 实测季末值与 GFDEBTN 逐点吻合 (2026-03-31: 39,065,421 $M 两边一致), 故用 Treasury 季末值补齐。
def fetch_debt_total_treasury(days=1500):
    """取 debt_to_penny 的日度总额, 按日历季末重采样为 $M (百万美元) 季度序列。
    口径经核对与 FRED GFDEBTN 完全一致; 失败返回 [] 不阻塞。"""
    import datetime as _dt
    start = (_dt.datetime.now() - _dt.timedelta(days=days)).strftime('%Y-%m-%d')
    # 注意: URL 含 page[size] 方括号, curl 默认启用 URL globbing 会报 exit 3 (URL using bad/illegal format)。
    # http_get 无法传 -g, 故用 %5B/%5D 百分号编码绕过 (urllib/curl 均正确解码)。
    url = ('https://api.fiscaldata.treasury.gov/services/api/fiscal_service/v2/accounting/od/debt_to_penny'
           f'?filter=record_date:gte:{start}&sort=-record_date&page%5Bsize%5D=1000'
           '&fields=record_date,tot_pub_debt_out_amt')
    try:
        data = json.loads(http_get(url, timeout=30))
        rows = data.get('data', [])
    except Exception as e:
        print(f'  [debt_to_penny] FAIL {e}')
        return []
    qend = {}
    for x in rows:  # 已按 record_date 降序, 每个季度首个即季末交易日
        try:
            d = _dt.date.fromisoformat(x['record_date'])
            v = float(x['tot_pub_debt_out_amt']) / 1e6  # $ → $M
        except Exception:
            continue
        q = (d.year, (d.month - 1) // 3)
        if q not in qend:
            qend[q] = (x['record_date'], round(v, 3))
    out = sorted(qend.values())
    print(f'  [debt_to_penny] {len(out)} 季末点, 最新 {out[-1] if out else None}')
    return out

_treasury_debt = fetch_debt_total_treasury()
if _treasury_debt:
    _fred_debt = dict(S.get('debt_total', []))
    merged = dict(_treasury_debt)
    for d, v in _fred_debt.items():
        merged.setdefault(d, v)  # FRED 历史打底, Treasury 覆盖相同日期(口径一致)
    S['debt_total'] = sorted(merged.items())
    print(f'  [debt_total] Treasury 补齐 → {len(S["debt_total"])} pts, latest {last(S["debt_total"])}')

# FYFSGDA188S 是年度序列, FRED 用"财年起点"作参考期(如 2025-01-01 代表 FY2025),
# 实际发布在次年 10 月(2026-10-28 发布 FY2025), 下一发布 2026-12-23。
# 因此 age 按参考期算会虚增到 ~700 天, 属于口径误判而非抓取失败。此处登记发布元数据,
# 供 health / 前端展示"年频, 已发布"而非"过期"。值仍以 FRED 官方为准, 不手填。
_FYFSGDA_META = {'referenceDate': '2025-01-01', 'referenceLabel': 'FY2025',
                 'releasedAt': '2026-10-28', 'nextRelease': '2026-12-23',
                 'note': '年度序列: FRED 参考期为财年起点, 实际发布在次年10月; age 按发布日而非参考期判读'}

# PMI (FRED 已下架 ISM; 改用 S&P Global 美国 PMI, 经 Trading Economics)
print('  -- PMI (S&P Global via Trading Economics) --')
_ism = fetch_pmi()
if _ism['mfg']:
    S['mfg_pmi'] = _ism['mfg']
    print(f'  S&P Global MfgPMI  → {len(S["mfg_pmi"])} pts, latest {last(S["mfg_pmi"])}')
if _ism['svc']:
    S['svc_pmi'] = _ism['svc']
    print(f'  S&P Global SvcPMI  → {len(S["svc_pmi"])} pts, latest {last(S["svc_pmi"])}')
PMI_META = {'is_fallback': _ism.get('is_fallback', False), 'asof': _ism.get('asof'), 'source': 'S&P Global (via Trading Economics)'}

# Empire State Manufacturing (NY Fed, 非 FRED 序列)
print('  -- Empire State Manufacturing (NY Fed) --')
_emp = fetch_empire()
if _emp['data']:
    S['empire'] = _emp['data']
    print(f'  Empire State → {len(S["empire"])} pts, latest {last(S["empire"])} (fallback={_emp["is_fallback"]})')
EMPIRE_META = {'is_fallback': _emp.get('is_fallback', False), 'asof': _emp.get('asof')}

print('  -- NY Fed / DTS / Yahoo --')
S['sofr'] = nyfed_sofr(500);   print(f'  NYFED SOFR → {len(S["sofr"])} pts, latest {last(S["sofr"])}')   # 500期≈2年, 供 SOFR-IORB 历史走势图
S['rrp_api'] = nyfed_rrp();    print(f'  NYFED RRP → {len(S["rrp_api"])} pts, latest {last(S["rrp_api"])}')
S['srf'] = nyfed_srf();        print(f'  NYFED SRF → {len(S["srf"])} pts, latest {last(S["srf"])}')
S['tga'] = fetch_tga();        print(f'  DTS TGA → {len(S["tga"])} pts, latest {last(S["tga"])}')

YH_IDS = {
    '^GSPC': 'spx_yahoo', '^NDX': 'ndx', '^RUT': 'rut', '^DJI': 'dji_yahoo', '^SOX': 'sox',
    'GC=F': 'gold', 'SI=F': 'silver',
    'NG=F': 'natgas', 'HG=F': 'copper', 'DX-Y.NYB': 'dxy', 'CL=F': 'wti_rt', 'BZ=F': 'brent_rt',
    'EURUSD=X': 'eurusd', 'GBPUSD=X': 'gbpusd', 'USDJPY=X': 'usdjpy', 'USDCNH=X': 'usdcnh',
    'TLT': 'tlt', 'IEF': 'ief', 'LQD': 'lqd', 'HYG': 'hyg', 'SPY': 'spy', 'QQQ': 'qqq',
    '^VVIX': 'vvix', '^MOVE': 'move', '^SKEW': 'skew', '^VIX3M': 'vix3m', '^VIX9D': 'vix9d',
    '^VIX': 'vix', '^OVX': 'ovx', '^GVZ': 'gvz', '^TYX': 'tyx', '^TNX': 'tnx'
}

# AI 产业链 (黄仁勋五层蛋糕): 应用/模型/基础设施/芯片/能源 代表公司实时行情
# key 与 scripts/ai_chain.json 中的 company.key 一一对应
AI_YH_IDS = {
    'MSFT': 'msft', 'CRM': 'crm', 'NOW': 'now', 'PLTR': 'pltr', 'ADBE': 'adbe', 'SNOW': 'snow',
    'GOOGL': 'googl', 'META': 'meta', 'AMZN': 'amzn',
    'ORCL': 'orcl', 'CRWV': 'crwv', 'ANET': 'anet', 'VRT': 'vrt', 'DELL': 'dell',
    'NVDA': 'nvda', 'AMD': 'amd', 'AVGO': 'avgo', 'TSM': 'tsm', 'ARM': 'arm',
    'MRVL': 'mrvl', 'AMAT': 'amat', 'ASML': 'asml', 'MU': 'mu',
    'COHR': 'cohr', 'LITE': 'lite',
    'CEG': 'ceg', 'VST': 'vst', 'NEE': 'nee', 'GEV': 'gev', 'TLN': 'tln', 'CCJ': 'ccj', 'OKLO': 'oklo', 'ETN': 'etn',
    # A 股 (上交所 .SS / 深交所 .SZ)
    '300308.SZ': 'zhongji', '300502.SZ': 'xys', '601138.SS': 'fii',
    '000977.SZ': 'inspur', '002463.SZ': 'huadian', '002230.SZ': 'iflytek',
    '688256.SS': 'cambricon', '688041.SS': 'hygon',
    # 韩股 (Korean Exchange .KS)
    '005930.KS': 'ssamsung', '000660.KS': 'skhynix', '042700.KS': 'hansmi'
}
# 全市场交易雷达代理宇宙 (统一在 trade_universe.json 维护, 避免符号散落在代码里)
try:
    _TU = json.load(open(SCRIPT_DIR / 'trade_universe.json', encoding='utf-8'))
    _known_syms = set(YH_IDS)
    _known_keys = set(YH_IDS.values()) | set(AI_YH_IDS.values())
    _radar_new = 0
    for _it in _TU.get('instruments', []):
        _sym, _key = _it.get('symbol', ''), _it.get('key', '')
        if _sym and _key and _sym not in _known_syms and _key not in _known_keys:
            YH_IDS[_sym] = _key
            _known_syms.add(_sym)
            _known_keys.add(_key)
            _radar_new += 1
    print(f'  [tradeRadar] 全市场宇宙新增 {_radar_new} 个代理序列 (总计 {len(YH_IDS)} 个 Yahoo 符号)')
except Exception as _e:
    print(f'  [tradeRadar] 宇宙配置读取失败 ({_e}), 沿用既有序列')

for sym, key in YH_IDS.items():
    S[key] = yahoo(sym)
    print(f'  YH {sym:10s} → {len(S[key]):4d} pts, latest {last(S[key])}')
    time.sleep(0.4)

# 30Y 国债: Yahoo ^TYX 是实时主源，但偶发只返回短历史。
# 若 TYX 短于 DGS30，用 FRED DGS30 长历史回填，再用 TYX 最新值覆盖，保证前端的 90天/2年图完整。
if S.get('tyx') and S.get('dgs30') and len(S['tyx']) < len(S['dgs30']):
    _orig_len = len(S['tyx'])
    S['tyx'] = merge_series(S['dgs30'], S['tyx'], min_overlay_len=10)
    print(f'  [TYX回填] ^TYX 原 {_orig_len} pts < DGS30 {len(S["dgs30"])} pts, 已用 DGS30 回填至 {len(S["tyx"])} pts')

_MERGED_SRC = {}   # 记录"FRED 打底 + Yahoo 覆盖末点"的序列, 供 data_health 诚实标注来源

# 10Y 名义利率: FRED DGS10 比市场收盘慢 1 个交易日。
# 与 ^TYX 同口径用 Yahoo ^TNX 覆盖最新点，但先做口径校验:
#   (a) Yahoo 序列至少 10 点且末点日期晚于 FRED;
#   (b) 重叠末点差 <= 0.25pt，排除符号/口径错配。
# 任一条件不满足则保持 FRED 原序列，绝不把可疑值写进面板。
if (S.get('tnx') and S.get('dgs10') and len(S['tnx']) >= 10
        and last(S['tnx'])[0] > last(S['dgs10'])[0]
        and abs(last(S['tnx'])[1] - last(S['dgs10'])[1]) <= 0.25):
    _old = last(S['dgs10'])
    S['dgs10'] = merge_series(S['dgs10'], S['tnx'], min_overlay_len=10)
    _MERGED_SRC['dgs10'] = (f'FRED:DGS10+Yahoo:^TNX (FRED 末点 {_old[0]} → Yahoo 覆盖至 {last(S["dgs10"])[0]})')
    print(f'  [DGS10合并] FRED 末点 {_old} → 合并后末点 {last(S["dgs10"])}, 共 {len(S["dgs10"])} pts')

# 股指: FRED 的 SP500 / DJIA 是"官方收盘价", 发布滞后 1–2 个交易日 ——
# CI 在 16:10 UTC 跑时, 前一交易日(21:00 UTC 收盘)的收盘价往往还没进 FRED, 于是资产表会停在 2–3 天前。
# 2026-11-05 标普单日 -4.36%, 而面板仍显示 11-03 的旧值, 属于该滞后的直接后果。
# Yahoo ^GSPC / ^DJI 与 FRED 同一交易日的值完全一致(实测 11-03、11-04 逐点相同), 故按 ^TYX 的既有模式:
# 用 FRED 长历史打底 + Yahoo 最近值覆盖, 既保历史长度又拿到最新收盘。
# 仅在 Yahoo 末点确实更新时才覆盖, 避免 Yahoo 抓取失败(空序列/短序列)把数据拉回旧值。
for _fr, _yh, _fid, _ysym in (('spx', 'spx_yahoo', 'SP500', '^GSPC'),
                              ('dji', 'dji_yahoo', 'DJIA', '^DJI')):
    if S.get(_yh) and S.get(_fr) and len(S[_yh]) >= 10 and last(S[_yh])[0] > last(S[_fr])[0]:
        _old = last(S[_fr])
        S[_fr] = merge_series(S[_fr], S[_yh], min_overlay_len=10)
        _MERGED_SRC[_fr] = f'FRED:{_fid}+Yahoo:{_ysym} (FRED 末点 {_old[0]} → Yahoo 覆盖至 {last(S[_fr])[0]})'
        print(f'  [{_fr.upper()}合并] FRED 末点 {_old} → 合并后末点 {last(S[_fr])}, 共 {len(S[_fr])} pts')

# AI 公司行情 (与主线行情分开, 便于阅读日志)
for sym, key in AI_YH_IDS.items():
    S[key] = yahoo(sym)
    print(f'  YH {sym:10s} → {len(S[key]):4d} pts, latest {last(S[key])}')
    time.sleep(0.4)

# 波动率三件套 (VIX/GVZ/OVX): FRED 已下架, Yahoo 是唯一实时源; 若 Yahoo 失败则用 CBOE 官方 CSV 兜底
_CBOE_FALLBACK = {'vix': 'VIX_History.csv', 'gvz': 'GVZ_History.csv', 'ovx': 'OVX_History.csv'}
for _k, _f in _CBOE_FALLBACK.items():
    if not S.get(_k):
        _cb = cboe_vol(_f)
        if _cb:
            S[_k] = _cb
            print(f'  [CBOE兜底] {_k} ← {_f} ({len(_cb)} pts, latest {_cb[-1]})')

# Crypto ETF 流量 (CoinGlass API, 需 COINGLASS_API_KEY; 无 key 则跳过, 图表显示"数据暂缺")
_etf_key = os.environ.get('COINGLASS_API_KEY')
_etf_flows = fetch_coinglass_etf_flows(_etf_key)
if _etf_flows:
    S['etf_btc_flow'] = _etf_flows['btc']
    S['etf_eth_flow'] = _etf_flows['eth']

# ETH/BTC 比率序列 (从 FRED 的 BTC/ETH 原始价格计算)
if S.get('btc') and S.get('eth'):
    _btc_dict = {d: v for d, v in S['btc']}
    _eth_dict = {d: v for d, v in S['eth']}
    _ethbtc = []
    for d in sorted(_btc_dict.keys()):
        if d in _eth_dict and _btc_dict[d] and _eth_dict[d]:
            _ethbtc.append((d, round(_eth_dict[d] / _btc_dict[d], 6)))
    if _ethbtc:
        S['eth_btc_ratio'] = _ethbtc
        print(f'  [ETH/BTC] → {len(_ethbtc)} pts, latest {_ethbtc[-1]}')

# 与上次运行合并: 本次拉取失败(空)或返回短历史的序列, 用昨日缓存回填/合并,
# 避免瞬时故障导致前端曲线截断。30Y/SOX 等 Yahoo 指数偶发只返回几个月历史,
# 合并后保留长历史 + 最新实时值。
try:
    PREV = json.load(open(SCRIPT_DIR / 'raw_series.json'))
    healed = []
    merged = []
    for k in list(S.keys()):
        prev = PREV.get(k, [])
        if not S[k] and prev:
            S[k] = prev
            healed.append(k)
        elif prev and len(S[k]) < len(prev) * 0.85:
            _old_len = len(S[k])
            # min_overlay_len=1: 即使本次只返回 1 个最新点, 也要覆盖到长历史上
            S[k] = merge_series(prev, S[k], min_overlay_len=1)
            merged.append(f'{k}:{_old_len}->{len(S[k])}')
    if healed:
        print(f'  [缓存回补] {len(healed)} 个序列沿用上次数据: {", ".join(healed)}')
    if merged:
        print(f'  [缓存合并] {len(merged)} 个序列合并长历史: {", ".join(merged)}')
except Exception:
    pass

# BEA 官方最新实际GDP (覆盖 FRED GDPC1/GDP, 单位一致; 仅当配置了 BEA_API_KEY)
_bea = fetch_bea_gdp(os.environ.get('BEA_API_KEY'))
if _bea:
    if _bea['real_level']:
        S['gdp_real'] = _bea['real_level']
    if _bea['nominal_level']:
        S['gdp'] = _bea['nominal_level']
    _bq = _bea['real_qoq'][-1][1] if _bea['real_qoq'] else '?'
    print(f'  [BEA] 已用官方最新GDP覆盖 FRED (实际 {len(_bea["real_level"])} 季 / 名义 {len(_bea["nominal_level"])} 季, 环比年化最新 {_bq}%)')
else:
    print('  [BEA] 未配置 BEA_API_KEY, 沿用 FRED GDPC1 (可能滞后约2季度)')
# Atlanta Fed GDPNow 本季实时预估 (免 key, 端点可能失效, 失败静默跳过)
_gnow = fetch_gdpnow()

# ================= 联邦基金目标区间: IORB 反推即时同步 =================
# 经验规律(2025-09~2026-09 全样本 380 个交易日零例外): IORB = 目标区间上限 - 0.10。
# FOMC 决议当天 FRED 的 IORB 先更新(次营业日), 而 DFEDTARU/DFEDTARL 常再滞后 1-3 天。
# 若只等 DFEDTARU, 决议后会短暂出现"准备金利率已变、目标区间未变"的自相矛盾,
# 导致利率卡片/政策表/降息概率/隐含路径/regime 文案全部停留在旧区间。
# 这里在写 raw_series.json 与 reg() 之前修正 S 序列, 使所有下游(raw/computed/health/data.js)自动跟随。
# 自愈性: FRED 追上 DFEDTARU 后, 本条件(日期领先 + 偏离≥12bp)自动不成立, 无需人工清理。
# 注: 序列元素可能是 tuple(FRED 直出) 或 list(缓存回载), 统一重建为 list 后再改, 避免元组不可写。
_FFR_DERIVED = None
if S.get('iorb') and S.get('ffr_up'):
    _d_io, _v_io = last(S['iorb'])
    _d_up0, _v_up0 = last(S['ffr_up'])
    if _v_io is not None and _v_up0 is not None and _d_io and _d_up0 and _d_io > _d_up0:
        _up_new = round(_v_io + 0.10, 4)      # 上限 = IORB + 10bp
        _lo_new = round(_up_new - 0.25, 4)    # 标准 25bp 区间宽度
        if abs(_up_new - _v_up0) >= 0.12:  # 25bp 调整的 IORB 前置缺口恰为 15bp; 阈值取 12bp 留噪声余量
            for _k, _val in (('ffr_up', _up_new), ('ffr_lo', _lo_new)):
                _seq = [[a, b] for a, b in (S.get(_k) or [])]
                if _seq and _seq[-1][0] == _d_io:
                    _seq[-1] = [_d_io, _val]
                else:
                    _seq.append([_d_io, _val])
                S[_k] = _seq
            _FFR_DERIVED = (_d_up0, _v_up0, _d_io, _lo_new, _up_new)
            print(f'  [数据源自检] FOMC 决议同步: IORB {_d_io} 领先 DFEDTARU {_d_up0} '
                  f'→ 联邦基金目标区间 {_v_up0}% 修正为 {_lo_new}%-{_up_new}% (按 IORB+10bp 反推)')

# 保存原始数据供检查
with open(SCRIPT_DIR / 'raw_series.json', 'w') as f:
    json.dump({k: v for k, v in S.items()}, f)
print(f'\n原始序列已存 raw_series.json ({time.time()-T0:.1f}s)')

# ================= 汇总关键数值 =================
R = {}  # results
def reg(key, series, is_pct=False, unit='', digits=2):
    d, v = last(series)
    if v is None:
        R[key] = None; print(f'  !! {key} no data'); return
    # 时效性检测: 抓取失败 + 缓存回补会造成数据陈旧, 这里标记并在 CI 日志告警
    try:
        _age = (datetime.now() - datetime.strptime(d, '%Y-%m-%d')).days
    except Exception:
        _age = 0
    # 时效性阈值: 按频率分级, 阈值已含"参考期→发布日"的自然滞后 (见 FREQ_SLA)
    _freq = freq_of(key)
    _sla = FREQ_SLA[_freq]
    _max_age = _sla['max_age']
    _stale = _age > _max_age
    R[key] = {
        'date': d, 'value': v, 'pct': percentile(series),
        'tf': tf(series, is_pct), 'series30': [round(v, 4) for _, v in series[-30:]],
        'series90': [round(v, 4) for _, v in series[-90:]],
        'unit': unit, 'digits': digits, 'stale': _stale, 'age': _age,
        'frequency': _freq, 'slaDays': _max_age,
    }
    if _stale:
        print(f'  [过期警告] {key} [{_sla["label"]}] 最新 {d} 距今 {_age} 天 (> {_max_age}), 可能抓取失败+缓存回补')

print('\n-- 计算变化与分位 --')
# FRED 中的资产价格序列用百分比变化(与 Yahoo 资产口径一致), 利率/余额类仍用点位/绝对差
FRED_PCT_ASSETS = {'spx', 'ndx_comp', 'dji', 'wti', 'brent', 'dxy_broad', 'btc', 'eth'}
for k in FRED_IDS.values(): reg(k, S[k], is_pct=(k in FRED_PCT_ASSETS))
for k in ['sofr', 'tga']: reg(k, S[k])
# rrp_api / srf 为已退役的 NY Fed 旧 API 抓取尝试 (动态页已不可抓, 长期 0 点);
# 实际 RRP 余额由 FRED RRPONTSYD (key='rrp') 提供, SRF 仅作叙事信号不依赖序列值。
# 保留 S 键以兼容 rrp_api→rrp 的回退分支, 但不进 reg/health 的 NO_DATA 告警。
_RETIRED_SERIES = {'rrp_api': 'NY Fed RRP 旧API(动态页停抓) → 实际用 FRED RRPONTSYD(rrp)',
                   'srf': 'NY Fed SRF 旧API(动态页停抓) → 仅叙事信号, 不依赖序列值'}
# 波动率指数用点位差(pt)而非百分比, 与 FRED 的 VIX 口径一致
YH_LEVEL = {'vvix', 'move', 'skew', 'vix9d', 'vix3m', 'vix', 'ovx', 'gvz', 'tyx', 'tnx'}
for k in YH_IDS.values(): reg(k, S[k], is_pct=(k not in YH_LEVEL))

# AI 产业链公司行情 (价格 level, 四尺度 百分比变化供动量计算; 不进 YH_LEVEL)
# 必须用 is_pct=True：韩股/A股等绝对价格基数大(₩1000+ / ¥100+)，若用绝对差会显示成 +27000% 这种荒谬值，
# 且动量分公式 _ai_momentum 期望的是百分比收益。
for k in AI_YH_IDS.values():
    if S.get(k): reg(k, S[k], is_pct=True)

# PMI (非 FRED 序列, 需单独注册)
if S.get('mfg_pmi'): reg('mfg_pmi', S['mfg_pmi'])
if S.get('svc_pmi'): reg('svc_pmi', S['svc_pmi'])
# Empire State (非 FRED 序列, 需单独注册)
if S.get('empire'): reg('empire', S['empire'])

# GDPNow 本季实时预估 (单点, 注册供卡片展示; 无数据则跳过)
if _gnow:
    reg('gdpnow', _gnow)

# 美国国债拍卖利率 (Treasury Fiscal Data, 公开免 key) — 结构化 blob 存入 R, 不进 reg/HEALTH 时间序列体系
AUCT = fetch_treasury_auctions()

# Crypto 专用序列: ETH/BTC 比率 + ETF 流量
if S.get('eth_btc_ratio'):
    reg('eth_btc_ratio', S['eth_btc_ratio'])
if S.get('etf_btc_flow'):
    # ETF 流量单位已经是 $M, 用绝对差
    reg('etf_btc_flow', S['etf_btc_flow'], is_pct=False, unit='$M')
if S.get('etf_eth_flow'):
    reg('etf_eth_flow', S['etf_eth_flow'], is_pct=False, unit='$M')

# 净流动性(同单位 $B) = WALCL($M→$B) - RRP($B) - TGA($B)
# WALCL 为周三快照, RRP/TGA 为日度 → 以 TGA 日度日期为锚, WALCL 做前向填充(每周三值沿用到下周三),
# RRP 用最近邻(±1天), 从而把 netliq 更新到最新 TGA 日期, 避免图表被滞后 FRED WTREGEN 卡住。
def merge_netliq():
    from bisect import bisect_left
    walcl = {d: v / 1000.0 for d, v in S['walcl']}           # $M → $B
    rrp = dict(S['rrp_api'] if S['rrp_api'] else S['rrp'])    # $B
    tga = dict(S['tga'])                                      # $B
    if not tga:
        return []

    def nearest(dates_map, d0, tol=1):
        ds = sorted(dates_map)
        if not ds: return None
        i = bisect_left(ds, d0)
        cands = [ds[j] for j in (i - 1, i) if 0 <= j < len(ds)]
        if not cands: return None
        best = min(cands, key=lambda d: abs((datetime.fromisoformat(d) - datetime.fromisoformat(d0)).days))
        if abs((datetime.fromisoformat(best) - datetime.fromisoformat(d0)).days) <= tol:
            return dates_map[best]
        return None

    # WALCL 前向填充: 对每个 TGA 日期, 取不超过它的最新 WALCL 值
    walcl_dates = sorted(walcl)
    def walcl_for(d0):
        i = bisect_left(walcl_dates, d0)
        if i == 0:
            # d0 早于第一个 WALCL, 若差距在 7 天内可借用第一个值, 否则缺省
            first = walcl_dates[0]
            if abs((datetime.fromisoformat(d0) - datetime.fromisoformat(first)).days) <= 7:
                return walcl[first]
            return None
        return walcl[walcl_dates[i - 1]]

    out = []
    for d in sorted(tga):
        w = walcl_for(d)
        r = nearest(rrp, d)
        if w is not None and r is not None:
            out.append((d, w - r - tga[d]))
    return out  # $B
S['netliq'] = merge_netliq()
print(f'  NETLIQ → {len(S["netliq"])} pts, latest {last(S["netliq"])}')
reg('netliq', S['netliq'])

# ================= 数据源自检 (health check) =================
# 对所有序列做新鲜度自检; 对已知主源停更/陈旧的指标, 自动切到备用源取最新数据
HEALTH = {}
def _src_of(k):
    for fid, key in FRED_IDS.items():
        if key == k: return 'FRED:' + fid
    for sym, key in YH_IDS.items():
        if key == k: return 'Yahoo:' + sym
    for sym, key in AI_YH_IDS.items():
        if key == k: return 'Yahoo:' + sym
    return {'sofr': 'NYFed:SOFR', 'rrp_api': 'NYFed:RRP', 'srf': 'NYFed:SRF',
            'tga': 'FRED:WTREGEN→DTS', 'netliq': 'derived'}.get(k, '?')

def _age_of(d):
    try: return (datetime.now() - datetime.strptime(d, '%Y-%m-%d')).days
    except Exception: return 0

# 样本量下限: age 健康不等于数据可用, 单点序列做不了分位/趋势判断。
# 按频率分级; 季末重采样的 debt_total 用显式覆盖, 避免被误判成日频少点。
_SAMPLE_MIN = {'annual': 5, 'quarterly': 8, 'slow_monthly': 12,
               'monthly': 12, 'weekly': 12, 'daily': 30}
_SAMPLE_OVERRIDE = {'debt_total': 8}
for k, r in R.items():
    _freq = freq_of(k)
    _nobs = len(S.get(k) or [])
    if r is None:
        HEALTH[k] = {'status': 'NO_DATA', 'source': _src_of(k),
                     'frequency': _freq, 'slaDays': FREQ_SLA[_freq]['max_age'],
                     'sampleSize': _nobs}
        continue
    _need = _SAMPLE_OVERRIDE.get(k, _SAMPLE_MIN.get(_freq, 20))
    _status = 'STALE' if r.get('stale') else 'OK'
    _extra = {'sampleSize': _nobs, 'minSample': _need}
    if _nobs < _need:
        _status = 'INSUFFICIENT'
        _extra['note'] = ('仅 %d 个观测点，不足 %d 点下限，无法做分位/趋势判断；'
                          '属发布节奏或取数窗口的固有属性，非抓取失败。' % (_nobs, _need))
    HEALTH[k] = {'status': _status, 'source': _src_of(k),
                 'last_date': r['date'], 'age': r.get('age'), 'value': r.get('value'),
                 'fallback': r.get('fallback', False),
                 'frequency': r.get('frequency', _freq), 'slaDays': r.get('slaDays', FREQ_SLA[_freq]['max_age']),
                 **_extra}

# 已退役序列: 显式登记, 不计入 NO_DATA 告警 (前端健康面板展示为"已退役")
if '_RETIRED_SERIES' in globals():
    for _k, _why in _RETIRED_SERIES.items():
        HEALTH[_k] = {'status': 'RETIRED', 'source': _why, 'note': _why}

# debt_total: Treasury 季末值补齐后, 标注为双源 (口径经核对与 FRED GFDEBTN 一致)
if _treasury_debt and 'debt_total' in HEALTH:
    HEALTH['debt_total']['source'] = 'Treasury:debt_to_penny→季末 + FRED:GFDEBTN (口径一致)'
    HEALTH['debt_total']['note'] = 'FRED 滞后, 用 Treasury Fiscal Data 季末值补齐; 逐点核对与 GFDEBTN 吻合'

# FRED 打底 + Yahoo 覆盖末点的股指: 来源标注改为双源, 避免 data_health 仍显示 FRED 滞后口径
for _k, _s in (_MERGED_SRC or {}).items():
    if HEALTH.get(_k):
        HEALTH[_k]['source'] = _s
        HEALTH[_k]['merged'] = True

# 年度财政序列: age 按"发布日"重算, 而非财年起点参考期 (FYFSGDA188S 参考期 2025-01-01 实际 2026-10-28 发布)
if R.get('deficit_gdp') and '_FYFSGDA_META' in globals():
    _rel = _FYFSGDA_META['releasedAt']
    _rel_age = (datetime.now() - datetime.strptime(_rel, '%Y-%m-%d')).days
    R['deficit_gdp'].update({'age': _rel_age, 'stale': False,
                             'referenceDate': _FYFSGDA_META['referenceDate']})
    HEALTH['deficit_gdp'].update({
        'age': _rel_age, 'status': 'OK',
        'referenceDate': _FYFSGDA_META['referenceDate'],
        'referenceLabel': _FYFSGDA_META['referenceLabel'],
        'releasedAt': _rel, 'nextRelease': _FYFSGDA_META['nextRelease'],
        'note': _FYFSGDA_META['note'],
        'ageBasis': 'release_date',  # 区别于其他序列的 reference_date 口径
    })
    print(f'  [deficit_gdp] 年度序列按发布日 {_rel} 判读 (age {_rel_age}d), 参考期 {_FYFSGDA_META["referenceLabel"]}, 下次发布 {_FYFSGDA_META["nextRelease"]}')

# IORB 反推的目标区间: 修正来源标注, 便于审计该数值是"官方直出"还是"推导"
if _FFR_DERIVED:
    _hd_note = f'IORB {_FFR_DERIVED[2]} 领先 DFEDTARU {_FFR_DERIVED[0]}, 按 IORB+10bp 反推'
    for _k in ('ffr_up', 'ffr_lo'):
        if HEALTH.get(_k):
            HEALTH[_k]['source'] = 'FRED:IORB→derive (FOMC 决议同步)'
            HEALTH[_k]['note'] = _hd_note
            HEALTH[_k]['fallback'] = True

# 联邦基金目标区间兜底: 若 DFEDTARU/DFEDTARL 再次停更, 用月度有效利率 FEDFUNDS 推导
# 推导规则: 上限 = ceil(有效利率*4)/4, 下限 = 上限 - 0.25 (标准 25bp 区间)
# 注: 若已由 IORB 反推修正(_FFR_DERIVED), ffr_up 不再 stale, 本分支自然不触发; 保留显式守卫以防未来改动重置 stale。
if R.get('ffr_up') and R['ffr_up'].get('stale') and S.get('ffr_eff') and not _FFR_DERIVED:
    d_eff, eff = last(S['ffr_eff'])
    if eff is not None:
        up = ((eff * 4 + 0.999) // 1) / 4.0
        lo = up - 0.25
        for key, val in (('ffr_up', up), ('ffr_lo', lo)):
            age = _age_of(d_eff)
            R[key].update({'date': d_eff, 'value': val, 'stale': False, 'age': age, 'fallback': True})
            HEALTH[key] = {'status': 'OK(fallback→FEDFUNDS)', 'source': 'FRED:FEDFUNDS→derive',
                           'last_date': d_eff, 'age': age, 'value': val, 'fallback': True}
        print(f'  [数据源自检] 联邦基金目标区间改用 FEDFUNDS 有效利率({eff}%)推导: {lo}%-{up}%')

# BEA / GDPNow 数据源标注 (覆盖 FRED 后修正 health 的来源说明)
if _bea:
    for _k in ('gdp_real', 'gdp'):
        if _k in HEALTH:
            HEALTH[_k]['source'] = 'BEA:NIPA T10106/5 (override FRED:GDPC1/GDP)'
    HEALTH['bea_gdp'] = {'status': 'OK', 'source': 'BEA:NIPA T10101/5/6',
                         'note': f'实际 {len(_bea["real_level"])} 季 / 名义 {len(_bea["nominal_level"])} 季'}
if _gnow:
    HEALTH['gdpnow'] = {'status': 'OK', 'source': 'AtlantaFed:GDPNow',
                        'last_date': _gnow[0][0], 'value': _gnow[0][1]}

# 国债拍卖利率: 结构化 blob, 单独登记健康状态 (非时间序列)
if AUCT:
    HEALTH['treasury_auctions'] = {'status': 'OK', 'source': AUCT['source'],
                                   'last_date': AUCT['as_of'],
                                   'note': f'{len(AUCT["tenors"])} 个期限拍卖中标利率+投标倍数+间接认购%'}

with open(SCRIPT_DIR / 'data_health.json', 'w') as f:
    json.dump({'generated_at': datetime.now().strftime('%Y-%m-%d %H:%M'),
               'slaRules': FREQ_SLA, 'series': HEALTH}, f, indent=2, default=str)
_retired = [k for k, v in HEALTH.items() if v['status'] == 'RETIRED']
_stale = [k for k, v in HEALTH.items() if v['status'] in ('STALE', 'NO_DATA', 'INSUFFICIENT')]
print(f'[数据源自检] 共 {len(HEALTH)} 个序列 (退役 {len(_retired)}), 健康 {len(HEALTH)-len(_stale)-len(_retired)}, 需关注 {len(_stale)}')
if _stale:
    print(f'[数据源自检] 需关注: {", ".join(_stale)}')

with open(SCRIPT_DIR / 'computed.json', 'w') as f:
    R['generated_at'] = datetime.now().strftime('%Y-%m-%d %H:%M')
    R['pmi_meta'] = PMI_META
    R['empire_meta'] = EMPIRE_META
    if AUCT:
        R['treasury_auctions'] = AUCT
    json.dump(R, f, default=str)
print(f'计算结果已存 computed.json')

# ================= Fed 事件: FOMC 官方日程 + 真实官员讲话 =================
# 美联储官方公布的 2026 / 2027 例行会议日程 (来源: federalreserve.gov, 每年初公布全年)
# sep=True 表示该次会议伴随经济展望摘要 (SEP / 点阵图)
FOMC_SCHEDULE = [
    ('2026-01-27', '2026-01-28', False, 'FOMC 会议'),
    ('2026-03-17', '2026-03-18', True,  'FOMC 会议 + SEP'),
    ('2026-04-28', '2026-04-29', False, 'FOMC 会议'),
    ('2026-06-16', '2026-06-17', True,  'FOMC 会议 + SEP'),
    ('2026-07-28', '2026-07-29', False, 'FOMC 会议'),
    ('2026-09-15', '2026-09-16', True,  'FOMC 会议 + SEP'),
    ('2026-10-27', '2026-10-28', False, 'FOMC 会议'),
    ('2026-12-08', '2026-12-09', True,  'FOMC 会议 + SEP'),
    ('2027-01-26', '2027-01-27', False, 'FOMC 会议'),
]
JACKSON_HOLE = {'start': '2026-08-27', 'end': '2026-08-29', 'chair_date': '2026-08-28',
                'label': '杰克逊霍尔年会 (主席讲话窗口)'}

# 现任联储官员姓氏 → 显示名 (讲话页 slug 仅含姓氏, 用于还原姓名)
FED_ROSTER = {
    'powell': 'Jerome H. Powell', 'wars': 'Kevin Warsh', 'jefferson': 'Philip N. Jefferson',
    'cook': 'Lisa D. Cook', 'waller': 'Christopher J. Waller', 'bowman': 'Michelle W. Bowman',
    'barr': 'Michael S. Barr', 'kugler': 'Adriana D. Kugler', 'logan': 'Lorie K. Logan',
    'goolsbee': 'Austan Goolsbee', 'daly': 'Mary C. Daly', 'bostic': 'Raphael Bostic',
    'harker': 'Patrick Harker', 'kashkari': 'Neel Kashkari', 'williams': 'John C. Williams',
    'schmid': 'Jeffrey R. Schmid', 'musalem': 'Alberto G. Musalem', 'barkin': 'Thomas Barkin',
    'collins': 'Susan M. Collins',
}
def _tone_from_title(title):
    """标题关键词语气估算 (非官方打分, 仅供参考)"""
    t = title.lower()
    hawk = sum(t.count(w) for w in ['inflation', 'disinfl', 'restrictive', 'tighten', 'higher', 'price', 'hawkish'])
    dove = sum(t.count(w) for w in ['ease', 'cut', 'soft land', 'accommodat', 'cooling', 'landing', 'employment', 'labor', 'dovish'])
    if hawk > dove: return 'hawkish'
    if dove > hawk: return 'dovish'
    return 'neutral'

def fetch_speeches(n=12):
    """抓取美联储官方讲话页真实近期讲话。返回 [{date,speaker,title,url,stance}]。失败返回 []。"""
    html = None
    for use_ua in (False, True):
        try:
            html = http_get('https://www.federalreserve.gov/newsevents/speeches.htm', use_ua=use_ua)
            if html and 'speech' in html.lower():
                break
        except Exception as e:
            print(f'  [FED:speeches] attempt(ua={use_ua}) FAIL {e}')
    if not html:
        print('  [FED:speeches] 无法获取页面'); return []
    # slug 形如 jefferson20260716a → 日期 2026-07-16 嵌在链接里, 比页面 M/D/YYYY 文本更可靠
    pat = re.compile(r'href="(/newsevents/(?:speech|testimony)/([a-z]+)(\d{8})([a-z])\.htm)"[^>]*>([^<]+)</a>', re.I)
    seen, out = set(), []
    for m in pat.finditer(html):
        full, surname, datestr, _, title = m.groups()
        if datestr + surname in seen: continue
        seen.add(datestr + surname)
        date = f'{datestr[:4]}-{datestr[4:6]}-{datestr[6:8]}'
        speaker = FED_ROSTER.get(surname.lower(), surname.title())
        out.append({'date': date, 'speaker': speaker, 'title': unescape(title).strip(),
                    'url': 'https://www.federalreserve.gov' + full, 'stance': _tone_from_title(title)})
        if len(out) >= n: break
    print(f'  [FED:speeches] → {len(out)} 条真实讲话')
    return out

def write_events():
    ev = {
        'fetched_at': datetime.now().strftime('%Y-%m-%d'),
        'fomc': [{'start': a, 'end': b, 'sep': sep, 'label': lab} for a, b, sep, lab in FOMC_SCHEDULE],
        'jackson_hole': JACKSON_HOLE,
        'speeches': fetch_speeches(),
    }
    with open(SCRIPT_DIR / 'events.json', 'w') as f:
        json.dump(ev, f, ensure_ascii=False)
    print('事件数据已存 events.json')

write_events()

# ============ 市场定位数据 (P0-P1: 谁在动 / 定价到什么程度) ============
# 目标: 回答"为什么动 + 谁在动"——CFTC 持仓(谁)、期限溢价 ACM(10Y拆解)、SLOOS(信贷领先)、
#       NFCI 分项(压力定位)、家庭净资产/银行信贷(实体传导)
# 数据源: CFTC 官网周报 + FRED (THREEFYTP10/DRTSCILM/NFCI分项/TNWBSHNO/TOTLL)
# 失败静默跳过, 不阻断主流程。输出 positioning.json

_CFTC_TARGETS = [
    ('E-MINI S&P 500',          'E-mini S&P 500',    '股市(投机净持仓)'),
    ('UST 10Y NOTE',            '10Y 美债期货',      '长端利率(投机净持仓)'),
    ('UST 2Y NOTE',             '2Y 美债期货',       '短端利率(投机净持仓)'),
    ('EURO FX',                 '欧元',              '美元(投机净持仓)'),
    ('NASDAQ-100',              'Nasdaq 100',        '科技股(投机净持仓)'),
]
_CFTC_NOTES = {label: note for _, label, note in _CFTC_TARGETS}

def _num_or_none(s):
    s = (s or '').strip()
    if not s or s == '.':
        return None
    try:
        return float(s.replace(',', ''))
    except Exception:
        return None

def fetch_cftc_positions():
    """CFTC 持仓周报 (FinFutWk.txt, legacy 期货口径)。
    返回 {合约: {'net': 非商业净持仓, 'nc_long':, 'nc_short':, 'oi':, 'date':, 'chg_net': 周变化}}
    legacy 列: [7]OI [8]非商业多头 [9]非商业空头 [10]非商业套利 [11]商业多头 [12]商业空头
              [13]总多头 [14]总空头 ... [24]非商业多头变化 [25]非商业空头变化"""
    out = {}
    try:
        txt = http_get('https://www.cftc.gov/dea/newcot/FinFutWk.txt', timeout=30, use_ua=True)
    except Exception as e:
        print(f'  [cftc] 抓取失败: {e}')
        return out
    import csv as _csv, io as _io
    try:
        rows = list(_csv.reader(_io.StringIO(txt)))
    except Exception as e:
        print(f'  [cftc] 解析失败: {e}')
        return out
    # 每个目标取 OI 最大的主合约行 (排除 Micro 迷你/交叉盘)
    _best = {}
    for r in rows:
        if not r or len(r) < 26:
            continue
        mkt = (r[0] or '').upper()
        if 'MICRO' in mkt or '/' in mkt:      # 排除迷你/交叉盘 (只保留主合约)
            continue
        for kw, label, note in _CFTC_TARGETS:
            if kw in mkt:
                oi = _num_or_none(r[7]) or 0
                if label not in _best or oi > _best[label][0]:
                    _best[label] = (oi, r)
                break
    for label, (oi, r) in _best.items():
        nc_l = _num_or_none(r[8]); nc_s = _num_or_none(r[9])
        if nc_l is None or nc_s is None:
            continue
        net = nc_l - nc_s
        chg_net = None
        dl = _num_or_none(r[24]) if len(r) > 24 else None
        ds = _num_or_none(r[25]) if len(r) > 25 else None
        if dl is not None and ds is not None:
            chg_net = dl - ds
        out[label] = {
            'net': round(net, 0), 'nc_long': round(nc_l, 0), 'nc_short': round(nc_s, 0),
            'oi': round(oi, 0) if oi else None,
            'chg_net': round(chg_net, 0) if chg_net is not None else None,
            'date': r[2] if len(r) > 2 else '',
            'note': _CFTC_NOTES[label],
        }
        print(f'  [cftc] {label}: 净持仓 {net:+,.0f} (OI {oi:,.0f}, 周变化 {chg_net:+,.0f})')
    return out

# ---------- CFTC 离散 COT (Traders in Financial Futures, TFF) ----------
# P1: 用 CFTC 官方 TFF 报告替换 legacy "投机 vs 套保" 二分法, 细化为
#     Dealer/中介 · Asset Manager/真实资金 · Leveraged/杠杆 三分法。
# 数据源: CFTC Public Reporting (SODA API, 数据集 gpe5-46if) — 字段名显式, 无需猜测列序。
# 失败静默跳过, 不阻断主流程。
_CFTC_DISAGG_TARGETS = [
    ('E-MINI S&P 500',        'E-mini S&P 500', '股市(机构定位)'),
    ('UST 10Y NOTE',          '10Y 美债期货',    '长端利率(机构定位)'),
    ('UST 2Y NOTE',           '2Y 美债期货',     '短端利率(机构定位)'),
    ('EURO FX',               '欧元',            '美元(机构定位)'),
    ('NASDAQ-100 Consolidated','Nasdaq 100',     '科技股(机构定位)'),
]
# TFF 三类参与者的持仓/变化字段 (注意 CFTC API 字段后缀不统一: dealer 带 _all, assetMgr/lev 不带)
_TFF_GROUPS = {
    'dealer':    {'long':'dealer_positions_long_all', 'short':'dealer_positions_short_all', 'spread':'dealer_positions_spread_all',
                  'cl':'change_in_dealer_long_all', 'cs':'change_in_dealer_short_all', 'csp':'change_in_dealer_spread_all'},
    'assetMgr':  {'long':'asset_mgr_positions_long', 'short':'asset_mgr_positions_short', 'spread':'asset_mgr_positions_spread',
                  'cl':'change_in_asset_mgr_long', 'cs':'change_in_asset_mgr_short', 'csp':'change_in_asset_mgr_spread'},
    'leveraged': {'long':'lev_money_positions_long', 'short':'lev_money_positions_short', 'spread':'lev_money_positions_spread',
                  'cl':'change_in_lev_money_long', 'cs':'change_in_lev_money_short', 'csp':'change_in_lev_money_spread'},
}

def fetch_cftc_disagg():
    """CFTC TFF 离散持仓 (dealer/assetMgr/leveraged 三分法)。
    返回 {合约label: {'date','oi','groups':{gk:{long,short,spread,net,chgNet,pctOi}},'mover','note'}}"""
    out = {}
    names = [t[0] for t in _CFTC_DISAGG_TARGETS]
    where = "contract_market_name in ('" + "', '".join(names) + "')"
    params = urllib.parse.urlencode({'$where': where, '$order': 'report_date_as_yyyy_mm_dd DESC', '$limit': '60'})
    url = 'https://publicreporting.cftc.gov/resource/gpe5-46if.json?' + params
    try:
        txt = http_get(url, timeout=40, use_ua=True)
        rows = json.loads(txt)
    except Exception as e:
        print(f'  [cftc-disagg] 抓取失败: {e}'); return out
    # 同一合约可能多条历史, 取最新 report_date
    _best = {}
    for r in rows:
        nm = r.get('contract_market_name')
        if nm not in names:
            continue
        dt = r.get('report_date_as_yyyy_mm_dd') or ''
        if nm not in _best or dt > _best[nm][0]:
            _best[nm] = (dt, r)
    for _tgt_name, _label, _note in _CFTC_DISAGG_TARGETS:
        if _tgt_name not in _best:
            continue
        _dt, _r = _best[_tgt_name]
        _oi = _num_or_none(_r.get('open_interest_all'))
        _date = (_dt or '')[:10]
        _groups = {}
        for _gk, _gf in _TFF_GROUPS.items():
            _l = _num_or_none(_r.get(_gf['long'])); _s = _num_or_none(_r.get(_gf['short'])); _sp = _num_or_none(_r.get(_gf['spread']))
            _cl = _num_or_none(_r.get(_gf['cl'])); _cs = _num_or_none(_r.get(_gf['cs']))
            if _l is None or _s is None:
                continue
            _net = _l - _s
            _chg = (_cl - _cs) if (_cl is not None and _cs is not None) else None
            _pct = (abs(_net) / _oi * 100) if _oi else None
            _groups[_gk] = {'long': round(_l, 0), 'short': round(_s, 0), 'spread': (round(_sp, 0) if _sp is not None else None),
                            'net': round(_net, 0), 'chgNet': (round(_chg, 0) if _chg is not None else None),
                            'pctOi': (round(_pct, 1) if _pct is not None else None)}
        # 谁在动: 周变化绝对值最大者
        _mover = None; _mover_abs = -1
        for _gk, _gv in _groups.items():
            if _gv.get('chgNet') is not None and abs(_gv['chgNet']) > _mover_abs:
                _mover_abs = abs(_gv['chgNet']); _mover = _gk
        out[_label] = {'date': _date, 'oi': (round(_oi, 0) if _oi else None), 'groups': _groups,
                       'mover': _mover, 'note': _note}
        print(f'  [cftc-disagg] {_label}: OI {_oi}, 三类 net='
              + str({k: v['net'] for k, v in _groups.items()}) + f', mover={_mover}')
    return out

def _fred_last(sid):
    """取 FRED 序列最新值, 返回 (date, value) 或 (None, None)"""
    try:
        txt = http_get(f'https://fred.stlouisfed.org/graph/fredgraph.csv?id={sid}', timeout=20, use_ua=False)
        lines = [l for l in txt.strip().splitlines() if l and ',' in l and not l.startswith('observation')]
        if not lines:
            return None, None
        d, v = lines[-1].split(',')[:2]
        try:
            return d, float(v)
        except Exception:
            return None, None
    except Exception as e:
        print(f'  [fred:{sid}] 抓取失败: {e}')
        return None, None

def fetch_positioning():
    """汇总 P0-P1 数据 → positioning.json"""
    # FRED CSV 偶发抓取失败会返回 (None, None); 直接落库会让 data.js 带裸 null,
    # 前端脏数据守卫会 fail fast。沿用上一份成功快照的有效值, 并在日志里标明。
    try:
        _prev = json.loads((SCRIPT_DIR / 'positioning.json').read_text(encoding='utf-8'))
    except Exception:
        _prev = {}

    def _fred_cached(sid, cached):
        """返回 (date, value, is_fresh)。缓存值已是目标单位, 不能再做实时值的单位换算。"""
        d, v = _fred_last(sid)
        if d and v is not None:
            return d, v, True
        if isinstance(cached, dict) and cached.get('date') and cached.get('value') is not None:
            print(f'  [positioning] {sid} 取数失败, 沿用缓存 {cached["date"]}')
            return cached['date'], cached['value'], False
        print(f'  [positioning] {sid} 取数失败且无缓存')
        return None, None, False

    data = {
        'fetched_at': datetime.now().strftime('%Y-%m-%d'),
        'cftc': fetch_cftc_positions(),
        'cftc_disagg': fetch_cftc_disagg(),
    }
    d, v, _fresh = _fred_cached('THREEFYTP10', _prev.get('termPremium'))
    data['termPremium'] = {'date': d, 'value': v, 'note': '10Y 期限溢价 (ACM 模型), 拆解 10Y = 预期短端路径 + 期限溢价'}
    d, v, _fresh = _fred_cached('DRTSCILM', _prev.get('sloos'))
    data['sloos'] = {'date': d, 'value': v, 'note': 'SLOOS 收紧工商业贷款标准净占比 (正=收紧, 领先信用周期 2-4 季)'}
    data['nfciParts'] = {}
    _prev_nfci = _prev.get('nfciParts') or {}
    for sid, key, label in [
        ('NFCILEVERAGE', 'leverage', '杠杆'),
        ('NFCIRISK', 'risk', '风险市场'),
        ('NFCICREDIT', 'credit', '信贷'),
        ('NFCINONFINLEVERAGE', 'nonfinlev', '非金融杠杆'),
    ]:
        d, v, _fresh = _fred_cached(sid, _prev_nfci.get(key))
        data['nfciParts'][key] = {'date': d, 'value': v, 'label': label}
    d, v, _fresh = _fred_cached('TNWBSHNO', _prev.get('householdNetWorth'))
    if _fresh and v is not None:
        v = round(v / 1e6, 2)
    data['householdNetWorth'] = {'date': d, 'value': v, 'unit': '$T', 'note': '美国家庭净资产 (→万亿美元), 消费与风险偏好锚'}
    d, v, _fresh = _fred_cached('TOTLL', _prev.get('bankCredit'))
    if _fresh and v is not None:
        v = round(v / 1000, 2)
    data['bankCredit'] = {'date': d, 'value': v, 'unit': '$T', 'note': '美国银行信贷总量 (→万亿美元), 信用创造水位'}
    try:
        with open(SCRIPT_DIR / 'positioning.json', 'w', encoding='utf-8') as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
        print(f'[positioning] positioning.json 已存 (CFTC legacy {len(data["cftc"])} 合约 + 离散 {len(data["cftc_disagg"])} 合约 + 期限溢价/SLOOS/NFCI分项/净资产/信贷)')
    except Exception as e:
        print(f'  [positioning] 写入失败: {e}')
    return data

fetch_positioning()

# ============ 加密链上数据 + 流动性 + 情绪 (2026-08-14 新增) ============
# 目标: 加密板块补充 ①链上活跃度 ②稳定币流动性蓄水池 ③市场情绪/杠杆 ④主导叙事判定原料
# 数据源: Blockchain.com API (链上) + CoinGecko (稳定币) + alternative.me (恐慌贪婪) + Binance (资金费率)
# 全部失败时静默跳过 (保留 None), 不阻断主流程。

def _crypto_json(url):
    """抓 JSON, 失败返回 None"""
    try:
        txt = http_get(url, timeout=15, use_ua=True)
        return json.loads(txt)
    except Exception:
        return None

def fetch_crypto_onchain():
    """链上数据 (Blockchain.com API): 活跃地址/交易数/交易量/BTC市值/mempool。"""
    out = {'active_addresses': None, 'transactions': None, 'trade_volume': None,
           'btc_market_cap': None, 'mempool': None}
    eps = {
        'active_addresses': 'active-addresses?timespan=30days&format=json',
        'transactions': 'n-transactions?timespan=30days&format=json',
        'trade_volume': 'trade-volume?timespan=30days&format=json',
        'btc_market_cap': 'market-cap?timespan=30days&format=json',
        'mempool': 'mempool-size?timespan=30days&format=json',
    }
    for key, ep in eps.items():
        try:
            d = _crypto_json(f'https://api.blockchain.info/charts/{ep}')
            if d and d.get('values'):
                # values: [{'x': unix_ts, 'y': val}] → [(date, val)]
                vals = []
                for p in d['values']:
                    ts = p.get('x'); v = p.get('y')
                    if ts is None or v is None: continue
                    dt = datetime.fromtimestamp(ts).strftime('%Y-%m-%d')
                    vals.append([dt, round(float(v), 4)])
                if vals:
                    out[key] = vals
        except Exception as e:
            print(f'  [crypto] {key} 抓取失败: {e}')
    print(f'  [crypto] 链上: 活跃地址{len(out["active_addresses"] or [])}点 / 交易数{len(out["transactions"] or [])}点 / 交易量{len(out["trade_volume"] or [])}点 / 市值{len(out["btc_market_cap"] or [])}点')
    return out

def fetch_crypto_stablecoins():
    """稳定币市值 (CoinGecko): USDT + USDC = 加密市场流动性蓄水池。返回 {'usdt_b': x, 'usdc_b': y, 'total_b': x+y}"""
    try:
        d = _crypto_json('https://api.coingecko.com/api/v3/coins/markets?vs_currency=usd&ids=tether,usd-coin&order=market_cap_desc')
        if not isinstance(d, list) or not d:
            return None
        caps = {c.get('symbol', '').lower(): c.get('market_cap') for c in d if c.get('market_cap')}
        usdt = caps.get('usdt'); usdc = caps.get('usdc')
        if usdt is None and usdc is None:
            return None
        total = (usdt or 0) + (usdc or 0)
        return {'usdt_b': round((usdt or 0) / 1e9, 1), 'usdc_b': round((usdc or 0) / 1e9, 1), 'total_b': round(total / 1e9, 1)}
    except Exception as e:
        print(f'  [crypto] 稳定币抓取失败: {e}')
        return None

def fetch_crypto_sentiment():
    """市场情绪: 恐慌贪婪指数 (alternative.me, 0-100) + BTC 资金费率 (Binance, 杠杆情绪)。"""
    out = {'fng': None, 'funding': None}
    try:
        d = _crypto_json('https://api.alternative.me/fng/?limit=2')
        if d and d.get('data'):
            v = d['data'][0]
            out['fng'] = {'value': int(v.get('value', 50)), 'label': v.get('value_classification', 'Neutral')}
    except Exception as e:
        print(f'  [crypto] 恐慌贪婪抓取失败: {e}')
    try:
        d = _crypto_json('https://fapi.binance.com/fapi/v1/premiumIndex?symbol=BTCUSDT')
        if d and d.get('lastFundingRate') is not None:
            out['funding'] = round(float(d['lastFundingRate']) * 100, 3)   # % (正=多头付费, 杠杆过热)
    except Exception as e:
        print(f'  [crypto] 资金费率抓取失败: {e}')
    return out

_crypto_onchain = fetch_crypto_onchain()
_crypto_stable = fetch_crypto_stablecoins()
_crypto_sent = fetch_crypto_sentiment()
if _crypto_onchain or _crypto_stable or _crypto_sent:
    try:
        with open(SCRIPT_DIR / 'crypto_meta.json', 'w', encoding='utf-8') as f:
            json.dump({'fetched_at': datetime.now().strftime('%Y-%m-%d'),
                       'onchain': _crypto_onchain, 'stablecoins': _crypto_stable,
                       'sentiment': _crypto_sent}, f, ensure_ascii=False, indent=2)
        print('[crypto] crypto_meta.json 已存 (链上/稳定币/情绪)')
    except Exception as e:
        print(f'  [crypto] crypto_meta.json 写入失败: {e}')
else:
    print('[crypto] 链上数据全部抓取失败, 跳过 crypto_meta.json')

print('完成。下一步: 用 computed.json 重建 data.js')

# ============ 经济数据公布对比 自动刷新 (actual/previous/consensus) ============
# 职责分工 (2026-10-12 重构, 修掉"公布对比长期停在旧月份"):
#   actual / previous / periodLabel / previousLabel  ← 本地官方序列 (raw_series.json, 取自 FRED/BEA)
#   consensus (市场预期) / releaseDate                ← Trading Economics 日历 (一致预期 + 真实发布日)
#
# 旧实现的三个死结:
#   1) TE 同时供 actual, 于是必须用 "locked": true 挡它写错值 (2026-09-03 TE 曾把尚未发布的
#      8月 NFP 写成 actual=-79K)。但 locked 是**永久锁** —— NFP/UNRATE/LPR 一旦手工确证就
#      再也不会被刷新, 到 2026-10-12 页面还停在 8月 (而 9月就业三件套 10-02 早已公布)。
#   2) core-pce-price-index 页没有 Calendar 表 → PCE 走 TE 路径永远返回空, 事实冻结。
#   3) SuperCore 根本不在抓取列表里 → 纯手工, 必然滞后。
#
# 现方案: 官方数值一律由本地序列现算 —— 可复现、无锁、自愈 (FRED/BEA 更新即跟随)。
#   TE 的 actual 仅在「同期 + 与本地序列交叉校验通过(≤tol)」时采纳, 用途是吸收 BLS/BEA 的
#   官方四舍五入 (例: CPI 未季调同比 3.3512%, 官方公布 3.4%; 本地原始值比 3.35 略低,
#   直接 '%.1f' 格式化会得 3.3%)。校验不通过 → 以本地为准并打警告,
#   从结构上堵死 09-03 那类"TE 写出离谱 actual"的污染路径, 因此 locked 机制不再需要。
#
# 抓取失败时保留原文件, 不阻断主流程。
_TE_CONSENSUS_PAGES = [
    # (slug, tag, indicator名, unit)
    ('inflation-cpi',                 'CPI',   'CPI 同比',            '%'),
    ('core-inflation-rate',           'Core',  '核心CPI 同比',        '%'),
    ('unemployment-rate',             'UNRATE', '失业率',             '%'),
    ('non-farm-payrolls',             'NFP',    '非农就业 (月增)',     'K'),
    ('labor-force-participation-rate', 'LPR',   '劳动参与率',          '%'),
    ('gdp-growth',                    'GDP',    'GDP 环比年化 (实际)', '%'),
    ('core-pce-price-index',          'PCE',    '核心PCE 同比',        '%'),
]

# tag → TE 页 slug (SuperCore 无 TE 页, 故不在此表 → 只用本地序列)
_TE_PAGE_BY_TAG = {t: s for s, t, _n, _u in _TE_CONSENSUS_PAGES}

# 本地官方口径: tag → (raw_series key, 变换, 交叉校验容差)
#   level   直接取水平值
#   diff    月度差分 (PAYEMS 单位=千人, 差分为非农月增 K)
#   yoy     同比 % (指数序列取 12 个月前同月)
#   qoq_ann 环比折年 % ((v/v_prev)^4 - 1)
# 容差用于判定 TE 同期 actual 是否可信; 取值为"官方四舍五入 + 修订"能造成的最大合理差。
_ACT_LOCAL = {
    'NFP':       ('payems',         'diff',    2.0),
    'UNRATE':    ('unrate',         'level',   0.1),
    'LPR':       ('participation',  'level',   0.1),
    'CPI':       ('cpi_nsa',        'yoy',     0.2),   # 官方同比口径用未季调指数
    'Core':      ('core_cpi_nsa',   'yoy',     0.2),
    'PCE':       ('core_pce',       'yoy',     0.15),
    'SuperCore': ('supercore',      'yoy',     0.15),
    'GDP':       ('gdp_real',       'qoq_ann', 0.25),
}

# 同日公布时面板内的显示顺序 (就业三件套 → 通胀 → 增长), 其余按 releaseDate 倒序
_ER_DISPLAY_ORDER = ['NFP', 'UNRATE', 'LPR', 'CPI', 'Core', 'PCE', 'SuperCore', 'GDP']

def _te_consensus_rows(slug):
    """抓取 TE 指标页 Calendar 表 → [(date, event, ref, actual, prev, consensus, tef), ...]
    返回空列表 = 抓取失败或页面无日历表 (如 PCE 页只有 Related 表)。"""
    try:
        html = http_get(f'https://tradingeconomics.com/united-states/{slug}', timeout=15, use_ua=True)
    except Exception as e:
        print(f'  [TE-consensus] {slug} 抓取失败: {e}')
        return []
    tables = re.findall(r'<table[^>]*>(.*?)</table>', html, re.S)
    if not tables:
        return []
    rows = []
    for tr in re.findall(r'<tr[^>]*>(.*?)</tr>', tables[0], re.S):
        cells = re.findall(r'<t[dh][^>]*>(.*?)</t[dh]>', tr, re.S)
        vals = [re.sub(r'\s+', ' ', re.sub(r'<[^>]+>', '', c)).strip() for c in cells]
        if len(vals) >= 8 and vals[0] and vals[0][:4].isdigit():
            rows.append(tuple(vals))
    return rows

def _te_parse_num(s):
    if not s or s in ('-', '—', ''):
        return None
    s = s.replace(',', '').replace('%', '').replace('K', '').strip()
    try:
        return float(s)
    except Exception:
        return None

def _months_back(ym, n):
    """'2026-09' 往前推 n 个月 → '2026-06'"""
    y, m = int(ym[:4]), int(ym[5:7])
    m -= n
    while m <= 0:
        m += 12; y -= 1
    while m > 12:
        m -= 12; y += 1
    return f'{y:04d}-{m:02d}'

def _month_end(y, m):
    """该月最后一个自然日 (不引 calendar 模块, 用 date 算术)"""
    ny, nm = (y + 1, 1) if m == 12 else (y, m + 1)
    return date(ny, nm, 1) - timedelta(days=1)

def _ref_key(tag, iso_date):
    """把参考期 ISO 日期归一成可比键: 月度 'YYYY-MM', 季度 'YYYY-Qn'"""
    y, m = int(iso_date[:4]), int(iso_date[5:7])
    if tag == 'GDP':
        return f'{y:04d}-Q{(m - 1) // 3 + 1}'
    return f'{y:04d}-{m:02d}'

def _period_label(tag, iso_date):
    """参考期 → 展示标签 (月度 '9月', 季度 'Q2')"""
    if tag == 'GDP':
        return 'Q%d' % ((int(iso_date[5:7]) - 1) // 3 + 1)
    return '%d月' % int(iso_date[5:7])

def _local_release(tag, series):
    """从本地官方序列现算最新一期的 (ref, actual, previous)。
    previous 与 actual 同口径: level→水平值, yoy→同比, diff→环比增量, qoq_ann→环比折年。
    返回 None = 序列缺失或点数不足。"""
    cfg = _ACT_LOCAL.get(tag)
    if not cfg:
        return None
    key, kind, _tol = cfg
    pts = sorted((d, v) for d, v in (series.get(key) or []) if isinstance(v, (int, float)))
    if len(pts) < 3:
        return None
    if kind == 'qoq_ann':
        q = {}
        for d, v in pts:
            q['%sQ%d' % (d[:4], (int(d[5:7]) - 1) // 3 + 1)] = (d, v)
        ks = sorted(q)
        if len(ks) < 3:
            return None
        (d1, v1), (d0, v0), (dm, vm) = q[ks[-1]], q[ks[-2]], q[ks[-3]]
        if v0 <= 0 or vm <= 0:
            return None
        return {'ref': d1, 'prevRef': d0, 'freq': 'quarterly',
                'actual': ((v1 / v0) ** 4 - 1) * 100, 'previous': ((v0 / vm) ** 4 - 1) * 100}
    bym = {}
    for d, v in pts:
        bym[d[:7]] = v
    d, v = pts[-1]
    ym, pm = d[:7], _months_back(d[:7], 1)
    prevRef = pm + '-01'
    if kind == 'level':
        if pm not in bym or bym[pm] <= 0:
            return None
        return {'ref': d, 'prevRef': prevRef, 'freq': 'monthly',
                'actual': v, 'previous': bym[pm]}
    if kind == 'diff':
        if pm not in bym:
            return None
        p2 = _months_back(ym, 2)
        return {'ref': d, 'prevRef': prevRef, 'freq': 'monthly',
                'actual': v - bym[pm],
                'previous': (bym[pm] - bym[p2]) if p2 in bym else None}
    if kind == 'yoy':
        b1 = _months_back(ym, 12)
        if b1 not in bym or bym[b1] <= 0:
            return None
        prev = None
        if pm in bym:
            b2 = _months_back(pm, 12)
            if b2 in bym and bym[b2] > 0:
                prev = (bym[pm] / bym[b2] - 1) * 100
        return {'ref': d, 'prevRef': prevRef, 'freq': 'monthly',
                'actual': (v / bym[b1] - 1) * 100, 'previous': prev}
    return None

# -- 发布日规则 (仅在 TE 没有该期发布日时兜底, 如 PCE/SuperCore; GDP 有 TE 日期) --
_ER_RULE_DAY = {'NFP': 'ff', 'UNRATE': 'ff', 'LPR': 'ff',
                'CPI': 12, 'Core': 12, 'PCE': 'lbd', 'SuperCore': 'lbd', 'GDP': 'lbd'}

def _release_on(tag, y, m):
    """某月内的发布日: 'ff'=第一个周五 / 'lbd'=最后一个工作日 / 整数=该日(超月末则取月末)"""
    rule = _ER_RULE_DAY.get(tag)
    if rule == 'ff':
        d = date(y, m, 1)
        d += timedelta(days=(4 - d.weekday()) % 7)
    elif rule == 'lbd':
        d = _month_end(y, m)
        while d.weekday() >= 5:
            d -= timedelta(days=1)
    else:
        last = _month_end(y, m).day
        d = date(y, m, min(int(rule or 15), last))
    return d

def _est_release_date(tag, ref_iso, today):
    """规则估算发布日, 保证落在参考期之后且不晚于今天 (否则回退到本月内最近一个可用日)。"""
    y, m = int(ref_iso[:4]), int(ref_iso[5:7])
    step = 3 if tag == 'GDP' else 1
    m += step
    while m > 12:
        m -= 12; y += 1
    d = _release_on(tag, y, m)
    guard = 0
    while d > today and guard < 4:
        m -= 1
        if m <= 0:
            m = 12; y -= 1
        d = _release_on(tag, y, m)
        guard += 1
    return d.isoformat()

def _te_ref_date(tag, release_iso):
    """TE 日历行的"参考期"可由发布日反推 (口径稳定, 不依赖 TE 的 ref 文本):
    月度: 发布月的上一个月; 季度: 发布月所在季的上一季。
    例: CPI 发布 2026-09-11 → 参考 2026-08; GDP 发布 2026-09-30 → 参考 2026Q2。"""
    y, m = int(release_iso[:4]), int(release_iso[5:7])
    if tag == 'GDP':
        q = (m - 1) // 3 + 1
        q -= 1
        if q == 0:
            q = 4; y -= 1
        return date(y, (q - 1) * 3 + 1, 1).isoformat()
    m -= 1
    if m == 0:
        m = 12; y -= 1
    return date(y, m, 1).isoformat()

def _te_rows_for_tag(tag, today_iso):
    """该 tag 的 TE 日历行, 拆成已发布/未发布两组:
      past   [{date, ref, row}]  已发布行 (date <= 今天), 用于取 actual/previous/consensus/releaseDate
      future [date, ...]         未发布行的日期, 用于取"下次公布"官方排期
    规则推算的发布日经常偏 (例: CPI 实际 10-14, 规则按"每月12日"推成 10-12 → 被顺延到 11-12),
    官方排期明显更准, 故一并带回。"""
    slug = _TE_PAGE_BY_TAG.get(tag)
    if not slug:
        return {'past': [], 'future': []}
    past, future = [], []
    for r in _te_consensus_rows(slug):
        d = r[0]
        if not d:
            continue
        if d > today_iso:
            if not (r[4] or '').strip():
                future.append(d)
        else:
            past.append({'date': d, 'ref': _te_ref_date(tag, d), 'row': r})
    return {'past': past, 'future': sorted(set(future))}

def _row_for_ref(rows, ref_iso, tag):
    """取参考期与本地一致、且 actual 非空的那行; 同参考期可能有多行
    (如 GDP 同属 Q2 的初值 08-26 与终值 09-30), 取日期最新的一行 = 最新一次发布。"""
    want = _ref_key(tag, ref_iso)
    cand = [x for x in rows if _ref_key(tag, x['ref']) == want and (x['row'][4] or '').strip()]
    return max(cand, key=lambda x: x['date']) if cand else None

def _fact_sentence(tag, unit, plabel, prev_label, act, prev, consensus, tol):
    """自动事实句 —— 纯数值陈述, 不含任何推测; 缺值一律写 '—' (绝不放裸 null/NaN)。"""
    is_k = (unit == 'K')
    def n(v):
        if v is None:
            return '—'
        if is_k:
            return ('+' if v >= 0 else '') + ('%.0f' % v)
        return '%.1f' % v
    u = 'K' if is_k else '%'
    s = '%s 公布 %s%s' % (plabel, n(act), u)
    if consensus is None:
        s += '(无一致预期)'
    else:
        d = (act - consensus) if act is not None else None
        if d is None or abs(d) <= tol:
            s += ', 符合市场预期 %s%s' % (n(consensus), u)
        else:
            dv = (('+' if d >= 0 else '') + ('%.0fK' % d)) if is_k else (('+' if d >= 0 else '') + ('%.1fpt' % d))
            s += ', %s市场预期 %s%s(%s)' % ('高于' if d > 0 else '低于', n(consensus), u, dv)
    if prev is not None:
        s += '; 前值 %s %s%s' % (prev_label, n(prev), u)
    return s + '。'

def update_market_consensus(series=None, today=None):
    """刷新 economic_releases.json: 官方数值取本地序列, 一致预期/发布日取 TE。
    返回刷新条数。失败返回 -1 (保留原文件)。"""
    path = SCRIPT_DIR / 'economic_releases.json'
    if series is None:
        try:
            series = json.load(open(SCRIPT_DIR / 'raw_series.json', encoding='utf-8'))
        except Exception as e:
            print(f'  [ER-refresh] raw_series.json 读取失败 ({e}) → 跳过刷新, 保留原值')
            return -1
    if today is None:
        today = datetime.now().date()
    today_iso = today.isoformat()
    try:
        old = json.load(open(path, encoding='utf-8'))
    except Exception:
        old = {'asOf': None, 'source': '', 'releases': []}
    old_releases = {r.get('tag'): r for r in old.get('releases', [])}

    updated, notes_dropped = 0, []
    for slug, tag, name, unit in _TE_CONSENSUS_PAGES + [('', 'SuperCore', '超级核心PCE 同比', '%')]:
        loc = _local_release(tag, series)
        if loc is None:
            print(f'  [ER-refresh] {tag} 本地序列缺失/点数不足 → 保留原值')
            continue
        existing = old_releases.get(tag, {})
        plabel = _period_label(tag, loc['ref'])
        prev_label = _period_label(tag, loc['prevRef'])

        # ---- TE: 一致预期 + 真实发布日 (只看参考期与本地一致、且已发布的行) ----
        _te = _te_rows_for_tag(tag, today_iso)
        rows = _te['past']
        nxt_release = _te['future'][0] if _te['future'] else None
        mine = _row_for_ref(rows, loc['ref'], tag)
        te_note = ''
        if rows and not mine:
            newest = max(rows, key=lambda x: x['date'])
            if _ref_key(tag, newest['ref']) != _ref_key(tag, loc['ref']):
                te_note = f"; TE 最新已发布行为 {newest['date']}(参考 {_period_label(tag, newest['ref'])}), " \
                          f"与本地 {plabel} 不一致 → 本次以本地为准"
        act, prev, src = loc['actual'], loc['previous'], 'local'
        tol = _ACT_LOCAL[tag][2]
        if mine is not None:
            te_act = _te_parse_num(mine['row'][4])
            if te_act is not None and abs(te_act - loc['actual']) <= tol:
                act = te_act
                te_prev = _te_parse_num(mine['row'][5])
                if te_prev is not None and (loc['previous'] is None
                                            or abs(te_prev - loc['previous']) <= tol):
                    prev = te_prev
                src = 'local×TE'
            elif te_act is not None:
                print(f'  [ER-refresh] !! {tag} TE actual={te_act} 与本地 {loc["actual"]:.2f} '
                      f'相差 {abs(te_act - loc["actual"]):.2f} > 容差 {tol} → 判定 TE 异常, 以本地为准')
                src = 'local(TE校验不通过)'
        consensus, csrc = None, ''
        if mine is not None:
            # 只认 TE 的 consensus 列。**不用 TEForecast 兜底** —— 那是 TE 自家模型预测,
            # 不是彭博/路透一致预期; 且对"已发布"的行毫无意义 (曾因此给劳动参与率编出
            # 一个 61.4% 的假一致预期, 而 TE 该栏本就为空 = 无人调查该项)。
            consensus = _te_parse_num(mine['row'][6])
            if consensus is not None:
                csrc = 'TE'
        elif existing.get('consensus') is not None and existing.get('consensusPeriod') == plabel:
            consensus, csrc = existing['consensus'], '策展(同期)'

        # ---- 发布日: TE 同期行优先, 否则规则估算 ----
        if mine is not None and mine['date']:
            rdate, est = mine['date'], False
        else:
            rdate, est = _est_release_date(tag, loc['ref'], today), True

        # ---- 解读: 自动事实句 + 策展解读(仅当策展期与当前期一致才保留) ----
        # 数值收敛到展示精度, 避免把浮点尾数写进 JSON (前端 %.1f/%.2f, 精度够用)
        _r = (lambda v: None if v is None else round(v, 1)) if unit == 'K' \
            else (lambda v: None if v is None else round(v, 2))
        act, prev, consensus = _r(act), _r(prev), _r(consensus)
        curated = existing.get('noteCurated')
        cperiod = existing.get('noteCuratedPeriod')
        if not curated:
            curated, cperiod = existing.get('note'), existing.get('periodLabel')
        fact = _fact_sentence(tag, unit, plabel, prev_label, act, prev, consensus,
                              float(existing.get('tolerance', 0.1)))
        rec = dict(existing)
        rec.update({
            'indicator': name, 'tag': tag,
            'periodLabel': plabel, 'releaseDate': rdate,
            'unit': unit, 'actual': act, 'consensus': consensus, 'previous': prev,
            'previousLabel': prev_label, 'consensusPeriod': plabel if consensus is not None else None,
            'nextRelease': nxt_release,          # 下次公布日 (TE 官方排期; 无则 None → 前端退回规则推算)
            'noteFact': fact,
            'noteCurated': curated, 'noteCuratedPeriod': cperiod,
            'note': (fact + ' ' + curated.strip()) if (curated and cperiod == plabel) else fact,
            'source': ('actual/previous: 本地官方序列(FRED/BEA)' + ('×TE校验一致' if src == 'local×TE' else '')
                       + ('; consensus: ' + csrc if consensus is not None else '; consensus: 无同期可信来源→置空')
                       + ('; releaseDate: 规则估算' if est else '; releaseDate: TE日历')
                       + te_note),
        })
        if curated and cperiod != plabel:
            notes_dropped.append(f'{tag}(策展写于 {cperiod})')
        old_releases[tag] = rec
        updated += 1
        print(f'  [ER-refresh] {tag:9s} {plabel:5s} actual={act} consensus={consensus} '
              f'prev={prev} release={rdate}{" (估算)" if est else ""} '
              f'下次={nxt_release or "规则推算"} [{rec["source"].split(";")[0]}]')
    if not old_releases:
        print('  [ER-refresh] 无任何条目可用 → 保留原文件')
        return -1

    merged = list(old_releases.values())
    _ord = {t: i for i, t in enumerate(_ER_DISPLAY_ORDER)}
    merged.sort(key=lambda x: (x.get('releaseDate', ''), -_ord.get(x.get('tag'), 99)), reverse=True)
    out = {
        'asOf': today_iso,
        'source': ('公布值/前值: 本地官方序列 (FRED/BEA, build_data.py 现算) × TE 日历交叉校验; '
                   '市场预期: Trading Economics (彭博/路透一致预期中值)'),
        'releases': merged,
    }
    with open(path, 'w', encoding='utf-8') as f:
        json.dump(out, f, ensure_ascii=False, indent=2)
    print(f'[ER-refresh] economic_releases.json 刷新 {updated} 条 (共 {len(merged)} 条)')
    if notes_dropped:
        print(f'  [ER-refresh] !! 以下条目的策展解读已过期, 已从面板撤下(保留在 noteCurated), 请人工刷新: '
              f'{", ".join(notes_dropped)}')
    return updated

# ============================================================
# AI 剪刀差 (AI Scissors): 「思考价格」成本曲线 vs BLS 官方价格指数
# ------------------------------------------------------------
# 动机: 供给侧达到固定能力水平的推理成本正以每季约 47% 崩塌 (Epoch AI, 2026),
#       但官方价格指数能看到的却是 AI 硬件(存储器件/电路板)制造端暴涨。
#       两侧真实数据并排, 用于回答"供给侧通缩为何没有传导到消费价格"。
#
# 口径警告 (务必保留): 成本侧是"达到某能力水平的最低每题花费"= 成本曲线/影子价格,
#       价格侧是成交价格指数。二者单位与构造完全不同, 只能看方向与量级, 绝不可相减。
#
# 数据源 (全部一手官方, 零估算):
#   - 成本侧: Epoch AI《The Plunging Price of Thought》配套数据 (CC-BY)
#             https://github.com/droodman/inference-cost  output/tables/record_timelines.html
#   - 价格侧: BLS PPI / CPI, 经 FRED fredgraph.csv 免 key 取数
# 输出: ai_scissors.json
# ============================================================

# 官方价格指数候选: (FRED series id, 展示名, 侧别, 完整官方标题)
_AI_SCISSOR_PRICE = [
    ('PCU334112334112',    'PPI 计算机存储器件制造', '硬件投入端',
     'Producer Price Index by Industry: Computer Storage Device Manufacturing (Dec 1980=100, NSA)'),
    ('PCU3344183344189',   'PPI 印刷电路组装制造',   '硬件投入端',
     'Producer Price Index by Industry: Printed Circuit Assembly (Electronic Assembly) Manufacturing'),
    ('CUUR0000SEEE01',     'CPI 个人电脑与外围设备', '消费者端',
     'CPI-U: Computers, Peripherals, and Smart Home Assistants, U.S. City Average (Dec 2007=100, NSA)'),
    ('PCU511210511210',    'PPI 软件出版商',         '软件端',
     'Producer Price Index by Industry: Software Publishers (Dec 1997=100, NSA)'),
    ('PCU518210518210',    'PPI 数据处理与托管',     '云服务端',
     'Producer Price Index by Industry: Data Processing, Hosting and Related Services (Dec 2000=100, NSA)'),
]


def fetch_epoch_record_timelines():
    """Epoch AI 成本记录表: 每个(基准, 准确率水平)上"以更低成本刷新该水平成本纪录"的模型。
    每行 = 一个真实的成本观测点 (发布日期, 最低每题成本, 模型, 该运行的准确率)。
    注意: 这是成本前沿的下台阶记录, 不是逐月连续序列。"""
    url = ('https://raw.githubusercontent.com/droodman/inference-cost/main/'
           'output/tables/record_timelines.html')
    try:
        html = http_get(url, timeout=30)
    except Exception as e:
        print(f'  [epoch] record_timelines FAIL {e}')
        return []
    out = []
    # 表格首列为 Benchmark 的是表头, 尾注行只有 1 个单元格, 均被 len==7 过滤掉
    for tr in re.findall(r'<tr[^>]*>(.*?)</tr>', html, re.S):
        cells = [unescape(re.sub(r'<[^>]+>', '', c)).strip()
                 for c in re.findall(r'<t[dh][^>]*>(.*?)</t[dh]>', tr, re.S)]
        if len(cells) != 7 or cells[0] == 'Benchmark':
            continue
        if len(cells[5]) != 10 or cells[5][4] != '-':   # 日期格式校验
            continue
        try:
            cost = float(cells[6].replace('$', '').replace(',', ''))
        except ValueError:
            continue
        if cost <= 0:
            continue
        out.append({'benchmark': cells[0], 'level': cells[1], 'model': cells[2],
                    'accuracy': cells[3], 'date': cells[5], 'cost': cost})
    out.sort(key=lambda x: x['date'])
    print(f'  [epoch] record_timelines: {len(out)} 个成本记录点, '
          f'{out[0]["date"] if out else "-"} → {out[-1]["date"] if out else "-"}')
    return out


def fetch_epoch_decline_rates():
    """Epoch AI 各基准的模型无关季度降价率 (staircase_check.csv)。"""
    url = ('https://raw.githubusercontent.com/droodman/inference-cost/main/'
           'output/tables/staircase_check.csv')
    try:
        text = http_get(url, timeout=25)
    except Exception as e:
        print(f'  [epoch] staircase_check FAIL {e}')
        return []
    rows = list(csv.reader(io.StringIO(text)))
    out = []
    for r in rows[1:]:
        if len(r) < 2:
            continue
        try:
            out.append({'benchmark': r[0].strip(),
                        'pctPerQtr': round(float(r[1]), 1),
                        'shareRecordsMoved': round(float(r[2]), 3)})
        except ValueError:
            continue
    print(f'  [epoch] staircase_check: {len(out)} 个基准降价率')
    return out


def build_ai_scissors():
    """整个模块自兜底: 任何未预期异常都不得中断主流水线 (与仓库既有"单点失败静默跳过"约定一致)。"""
    try:
        _build_ai_scissors_inner()
    except Exception as e:
        print(f'  [scissors] FAIL (已跳过, 主流水线继续) {e}')


def _build_ai_scissors_inner():
    path = SCRIPT_DIR / 'ai_scissors.json'
    try:
        prev = json.load(open(path, encoding='utf-8'))
    except Exception:
        prev = {}

    cost = fetch_epoch_record_timelines()
    decline = fetch_epoch_decline_rates()
    prices = {}
    for sid, label, tier, full in _AI_SCISSOR_PRICE:
        pts = fred(sid, days=1000)          # ~33 个月, 覆盖 2024-01 起
        if pts:
            prices[sid] = {'label': label, 'tier': tier, 'fullTitle': full,
                           'source': 'BLS via FRED', 'points': pts}
            print(f'  [scissors] {label:16s} {sid:18s} {len(pts):3d} 点  '
                  f'{pts[0][0]}={pts[0][1]} → {pts[-1][0]}={pts[-1][1]}')

    # 容错: 成本侧或全部价格侧抓取失败时保留上一版, 避免把空段写进 data.js
    if not cost:
        cost = prev.get('costRecords', [])
        if cost:
            print('  [scissors] 成本侧抓取失败 → 沿用上一版 costRecords')
    if not prices:
        prices = prev.get('priceSeries', {})
        if prices:
            print('  [scissors] 价格侧全部失败 → 沿用上一版 priceSeries')
    if not decline:
        decline = prev.get('declineRates', [])

    if not cost or not prices:
        print('  [scissors] 关键数据缺失且无历史可回退 → 跳过, 保留原文件')
        return

    out = {
        'asOf': datetime.now().strftime('%Y-%m-%d'),
        'costSource': {
            'title': 'The Plunging Price of Thought',
            'org': 'Epoch AI (Luke Emberson, David Roodman)',
            'page': 'https://epoch.ai/publications/the-plunging-price-of-thought',
            'data': 'https://github.com/droodman/inference-cost (CC-BY)',
            'unit': 'USD / task — 达到固定准确率水平的最低每题成本 (成本前沿记录)'
        },
        'priceSource': {
            'org': 'U.S. BLS (PPI / CPI), 经 FRED fredgraph.csv',
            'unit': '官方价格指数 (各序列基期不同, 前端统一归一为共同起点=100)'
        },
        'caveat': ('成本侧是"达到固定能力水平的最低每题花费"= 成本曲线/影子价格, '
                   '不是成交价格; 价格侧是官方成交价格指数。两者口径与单位不同, '
                   '只能比较方向与量级, 不可相减, 也不构成对官方指数的质量调整。'),
        'costRecords': cost,
        'declineRates': decline,
        'priceSeries': prices,
    }
    with open(path, 'w', encoding='utf-8') as f:
        json.dump(out, f, ensure_ascii=False, indent=2)
    print(f'  [scissors] ai_scissors.json 写入: 成本记录 {len(cost)} 点 / '
          f'价格序列 {len(prices)} 条')


build_ai_scissors()

update_market_consensus()
print('完成。下一步: 用 computed.json 重建 data.js')
