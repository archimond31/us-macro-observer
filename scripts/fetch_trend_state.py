#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""抓取 regime-dashboard 的 48 品种趋势状态，输出 scripts/trend_state.json。

设计约束：
  - monitor_state.json 只含 15 个加密品种，不能当全量源；总览表 table.sum 是唯一稳定入口。
  - 按 cross_universe.json.trendAssets 的 label 精确识别品种，不靠位置或模糊包含。
  - asOfCommon 取面板自己声明的「跨资产比较基准日」，不用抓取时间，避免未来状态混入。
  - 纯标准库；--input 支持离线文件，便于 CI 之外复现与回归测试。

用法：
  python scripts/fetch_trend_state.py                       # 线上抓取，写 scripts/trend_state.json
  python scripts/fetch_trend_state.py --input page.html      # 离线解析
  python scripts/fetch_trend_state.py --check                # 只校验，不写文件
"""
import argparse
import json
import re
import sys
import urllib.request
from datetime import datetime
from html.parser import HTMLParser
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
CU = json.load(open(SCRIPT_DIR / 'cross_universe.json', encoding='utf-8'))
STATE_CN = {'上升': 'UP', '震荡': 'RANGE', '下降': 'DOWN', '数据不足': 'N/A'}
FIELDS = ['label', 'daily', 'weekly', 'close', 'rsi', 'ma60', 'ma120',
          'triggerDate', 'trigger', 'blood', 'days']


class TableParser(HTMLParser):
    """只取 table.sum 的行，按 td/th 拆成 11 列文本。"""

    def __init__(self):
        super().__init__()
        self.rows = []
        self.row = None
        self.cell = None
        self.depth = 0
        self.in_sum = False

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == 'table':
            self.depth += 1
            if 'sum' in (attrs.get('class') or ''):
                self.in_sum = True
        elif tag == 'tr' and self.in_sum:
            self.row = []
        elif tag in ('td', 'th') and self.row is not None:
            self.cell = []

    def handle_data(self, data):
        if self.cell is not None:
            self.cell.append(data)

    def handle_endtag(self, tag):
        if tag in ('td', 'th') and self.cell is not None:
            self.row.append(re.sub(r'\s+', ' ', ''.join(self.cell)).strip())
            self.cell = None
        elif tag == 'tr' and self.row is not None:
            if len(self.row) == 11:
                self.rows.append(self.row)
            self.row = None
        elif tag == 'table':
            if self.in_sum:
                self.in_sum = False
            self.depth = max(0, self.depth - 1)


def norm_state(text):
    text = re.sub(r'⚠?反向', '', text or '').strip()
    return STATE_CN.get(text, text)


def num(text):
    try:
        return float(str(text).replace(',', ''))
    except (TypeError, ValueError):
        return None


def parse_page(html_text):
    p = TableParser()
    # 总览表在页面前部；完整 HTML 有 1.8MB（大量内联 SVG），只需前面一段。
    p.feed(html_text[:120000])

    gen = re.search(r'生成时间：\s*([\d-]+\s+[\d:]+)', html_text[:120000])
    base = re.search(r'跨资产比较基准日\s*(?:<[^>]+>\s*)*([\d-]+)', html_text[:120000])
    monitor = re.search(r'监控\s*(\d+)\s*个品种', html_text[:120000])

    labels = CU.get('trendAssets') or {}
    # 长 label 优先匹配，避免 "BTC 比特币" 被更短的别名抢走。
    ordered = sorted(labels.items(), key=lambda kv: -len(kv[1]))
    assets, unmatched = {}, []
    for row in p.rows:
        cell = row[0]
        hit = None
        for key, label in ordered:
            if cell.startswith(label) or cell == label:
                hit = (key, label)
                break
        if hit is None:
            if cell and cell != '品种':
                unmatched.append(cell)
            continue
        key, label = hit
        assets[key] = {
            'label': label,
            'daily': norm_state(row[1]),
            'weekly': norm_state(row[2]),
            'close': num(row[3]),
            'rsi': num(row[4]),
            'ma60': num(row[5]),
            'ma120': num(row[6]),
            'triggerDate': row[7] or None,
            'trigger': row[8] or None,
            'blood': row[9] or None,
            'days': int(row[10]) if str(row[10]).isdigit() else None,
        }

    out = {
        'version': 1,
        'source': CU.get('trendSource') or {},
        'generatedAt': gen.group(1) if gen else None,
        'asOfCommon': base.group(1) if base else None,
        'fetchedAt': datetime.now().strftime('%Y-%m-%dT%H:%M:%S'),
        'declaredCount': int(monitor.group(1)) if monitor else None,
        'count': len(assets),
        'unmatched': unmatched,
        'assets': assets,
    }
    problems = []
    if not assets:
        problems.append('未解析到任何品种')
    if out['declaredCount'] is not None and len(assets) != out['declaredCount']:
        problems.append('品种数 %d != 面板声明 %d' % (len(assets), out['declaredCount']))
    if not out['asOfCommon']:
        problems.append('未找到跨资产比较基准日')
    if unmatched:
        problems.append('未识别品种: ' + ', '.join(unmatched[:5]))
    return out, problems


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--input', help='离线 HTML 文件路径；不传则线上抓取')
    ap.add_argument('--output', default=str(SCRIPT_DIR / 'trend_state.json'))
    ap.add_argument('--check', action='store_true', help='只校验并打印摘要，不写文件')
    args = ap.parse_args()

    if args.input:
        text = Path(args.input).read_text(encoding='utf-8', errors='replace')
    else:
        url = (CU.get('trendSource') or {}).get('rawPage')
        if not url:
            print('[trend] 缺少 trendSource.rawPage', file=sys.stderr)
            return 2
        req = urllib.request.Request(url, headers={'User-Agent': 'us-macro-observer/1.0'})
        with urllib.request.urlopen(req, timeout=60) as r:
            text = r.read().decode('utf-8', 'replace')

    state, problems = parse_page(text)
    print('[trend] asOf=%s generated=%s count=%d/%s'
          % (state['asOfCommon'], state['generatedAt'], state['count'], state['declaredCount']))
    for p in problems:
        print('[trend] WARN ' + p, file=sys.stderr)
    if problems:
        return 1
    if not args.check:
        Path(args.output).write_text(
            json.dumps(state, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
        print('[trend] written', args.output)
    return 0


if __name__ == '__main__':
    sys.exit(main())
