/* ============================================================
 * render_smoke.cjs — 无头渲染冒烟测试
 * 在 Node vm 中用 DOM/Chart 桩加载 data.js + app.js，
 * 依次执行 7 个板块的渲染函数，捕获运行时错误并扫描
 * 输出 HTML 中的 NaN / undefined / null 残留。
 * 用法: node scripts/render_smoke.cjs   (退出码 0 = 通过)
 * ============================================================ */
'use strict';
const fs = require('fs');
const path = require('path');
const vm = require('vm');

const ROOT = path.resolve(__dirname, '..');

/* ---------- DOM 桩 ---------- */
let elCount = 0;

class ClassList {
  constructor() { this._set = new Set(); }
  add(...c) { c.forEach(x => this._set.add(x)); }
  remove(...c) { c.forEach(x => this._set.delete(x)); }
  toggle(c, force) {
    const want = force === undefined ? !this._set.has(c) : !!force;
    want ? this._set.add(c) : this._set.delete(c);
    return want;
  }
  contains(c) { return this._set.has(c); }
}

class El {
  constructor(tag) {
    this._id = ++elCount;
    this.tagName = (tag || 'div').toUpperCase();
    this.children = [];
    this.classList = new ClassList();
    this.style = {};
    this.dataset = {};
    this.attributes = {};
    this._innerHTML = '';
    this.textContent = '';
    this.className = '';
    this._parent = null;
    this._qsCache = {};
    this._listeners = {};
    this.value = '';
    this.checked = false;
  }
  get parentElement() {
    if (!this._parent) this._parent = new El('div'); // 自动虚化父节点(浏览器恒存在)
    return this._parent;
  }
  get innerHTML() { return this._innerHTML; }
  set innerHTML(v) {
    this._innerHTML = String(v);
    if (this.onInnerHTML) this.onInnerHTML(this._innerHTML);
  }
  appendChild(c) { this.children.push(c); c._parent = this; return c; }
  insertAdjacentHTML(_pos, html) { this._innerHTML += String(html); if (this.onInnerHTML) this.onInnerHTML(this._innerHTML); }
  setAttribute(k, v) { this.attributes[k] = String(v); }
  getAttribute(k) { return this.attributes[k]; }
  addEventListener(ev, fn) { (this._listeners[ev] = this._listeners[ev] || []).push(fn); }
  removeEventListener() {}
  querySelector(sel) {
    if (!this._qsCache[sel]) this._qsCache[sel] = new El('span');
    return this._qsCache[sel];
  }
  querySelectorAll() { return []; }
  closest() { return this.parentElement; }
  getContext() { return { canvas: this }; }
  getBoundingClientRect() { return { width: 800, height: 400, top: 0, left: 0 }; }
  focus() {} blur() {} click() {}
}

/* ---------- document / Chart 桩 ---------- */
/* 2026-12-07: 原独立板块 transmissionSignal 已并入 signal（矛盾信号）板块末尾的
 * 「观测层证据」区, 导航与渲染入口只保留 signal 一个。数据 key DATA.transmissionSignal
 * 仍由 gen_datajs 输出, 供 signalThesis 派生与下方数据守卫使用, 故不从此列表移除数据守卫。 */
const SECTIONS = ['focus', 'assets', 'rates', 'fed', 'liquidity', 'economy', 'credit', 'volatility', 'recession', 'risk',
                  'crypto', 'signal', 'ai', 'tradeRadar', 'allocationRadar', 'positioning'];
/* getElementById 拿到的元素全部登记在此。
 * 用途不只是"返回一个元素" —— 逐板块扫描时要靠它回收「二次填充」的容器内容,
 * 见下方 collectHtml() 的说明。 */
const idRegistry = {};
const navItems = SECTIONS.map(s => { const e = new El('a'); e.dataset.section = s; e.classList.add('nav-item'); return e; });
let domReadyCb = null;

const documentStub = {
  getElementById(id) {
    if (!idRegistry[id]) { idRegistry[id] = new El('div'); idRegistry[id].attributes.id = id; }
    return idRegistry[id];
  },
  createElement(tag) { return new El(tag); },
  querySelectorAll(sel) {
    if (sel === '.nav-item') return navItems;
    return [];
  },
  querySelector() { return new El('div'); },
  addEventListener(ev, fn) { if (ev === 'DOMContentLoaded') domReadyCb = fn; },
  body: new El('body'),
  documentElement: new El('html')
};

const chartInstances = [];
class ChartStub {
  constructor(canvas, config) {
    this.canvas = canvas; this.config = config; this.destroyed = false;
    chartInstances.push(this);
  }
  destroy() { this.destroyed = true; }
  update() {}
  resize() {}
}

/* ---------- vm 沙箱 ---------- */
const sandbox = {
  document: documentStub,
  Chart: ChartStub,
  window: {},
  console,
  setTimeout, clearTimeout, setInterval, clearInterval,
  Date, Math, JSON, Object, Array, Number, String, Boolean, RegExp, Error, Map, Set, Promise, Intl,
  isNaN, isFinite, parseFloat, parseInt
};
sandbox.window = sandbox;
sandbox.globalThis = sandbox;
vm.createContext(sandbox);

function load(file) {
  const code = fs.readFileSync(file, 'utf8');
  vm.runInContext(code, sandbox, { filename: file });
}

/* ---------- 执行 ---------- */
const results = [];
/* 非致命观察项。CI 行为变更（新增 fail-fast 判定）先在这里跑一轮观察,
 * 确认无误报后再提升为 failures —— 避免一个未经观察的新守卫直接卡住无人值守的每日任务。 */
const warns = [];
let failures = 0;

/* 产物冲突标记守卫
 * 背景: 2026-09-24 rebase origin/main 时 data.js / index.html 冲突, gen_datajs.py 只对
 *   index.html 做版本号正则替换、不重写整份文件, 于是冲突标记被原样留在产物里并提交。
 *   冲突标记不会让渲染报错, 只会让页面静默坏掉 —— 必须在这里 fail fast。 */
try {
  const dirty = [];
  for (const f of ['index.html', 'data.js', 'app.js', 'styles.css',
                   'scripts/ai_chain.json', 'scripts/ai_scissors.json']) {
    const p = path.join(ROOT, f);
    if (!fs.existsSync(p)) continue;
    const txt = fs.readFileSync(p, 'utf8');
    const hit = (txt.match(/^(<{7}|={7}|>{7})/gm) || []).length;
    if (hit) dirty.push(f + '(' + hit + ' 处)');
  }
  if (dirty.length) throw new Error('文件残留 git 冲突标记: ' + dirty.join(', '));
  results.push(['产物冲突标记扫描', 'OK']);
} catch (e) {
  results.push(['产物冲突标记扫描', 'FAIL: ' + e.message]);
  failures++;
}

/* 策展源文件预检: 从源头拦下裸的 null / undefined / NaN
 * 背景: 下面的 HTML 脏数据扫描 (BAD) 对 null/undefined 做裸词匹配, 而策展正文会原样进入
 *   渲染文本 —— 于是「正文里写了 code 字面量」会以正确的输出触发失败, 且报错只能给出
 *   「渲染结果第 N 个字符」, 定位得人肉翻 JSON。2026-09-24 与 2026-10-08 两次 CI 失败
 *   都是这一类 (共 7 处, 全部是 activeScenario 为空这一语义)。
 * 故在读源文件阶段先扫一遍, 直接报出 文件 → JSON 路径 → 上下文。
 * 描述「无激活情景」请写「未达成」(与前端 activeScenario 为空时的展示同词)。 */
const CURATED_FILES = ['macro_signal.json', 'ai_chain.json', 'ai_scissors.json',
                       'crypto_meta.json', 'positioning.json',
                       'economic_releases.json', 'events.json', 'trade_universe.json',
                       'transmission_channels.json'];
const CURATED_BAD = [/NaN/, /undefined/, /[^a-zA-Z]null[^a-zA-Z]/];
function scanCuratedSources() {
  const hits = [];
  for (const f of CURATED_FILES) {
    let json;
    try { json = JSON.parse(fs.readFileSync(path.join(ROOT, 'scripts', f), 'utf8')); }
    catch (e) { continue; }   // 缺失/未参与本次构建的文件跳过
    const walk = (o, p) => {
      if (typeof o === 'string') {
        for (const re of CURATED_BAD) {
          const g = new RegExp(re.source, 'g');
          const all = o.match(g);
          if (!all) continue;
          const i = o.search(re);
          hits.push(f + ' → ' + (p || '(root)') + ' 命中 "' + all[0].trim() + '" ×' + all.length +
                    ' · …' + o.slice(Math.max(0, i - 40), i + all[0].length + 40).replace(/\s+/g, ' ') + '…');
        }
      } else if (o && typeof o === 'object') {
        for (const k of Object.keys(o)) walk(o[k], p ? p + '.' + k : k);
      }
    };
    walk(json, '');
  }
  return hits;
}

try {
  const srcDirty = scanCuratedSources();
  if (srcDirty.length) {
    throw new Error('策展正文含裸 null/undefined/NaN (会原样进入渲染文本), 请改写为「未达成」等字面中文: '
                    + srcDirty.join(' | '));
  }
  results.push(['策展源文件预检', 'OK (' + CURATED_FILES.length + ' 个文件)']);
} catch (e) {
  results.push(['策展源文件预检', 'FAIL: ' + e.message]);
  failures++;
}

try {
  load(path.join(ROOT, 'data.js'));
  results.push(['加载 data.js', 'OK']);
} catch (e) {
  results.push(['加载 data.js', 'FAIL: ' + e.message]);
  report(1);
}
try {
  load(path.join(ROOT, 'app.js'));
  results.push(['加载 app.js', 'OK']);
} catch (e) {
  results.push(['加载 app.js', 'FAIL: ' + e.message]);
  report(1);
}

/* 扫描 HTML 输出中的脏数据 */
/* 注意: 这里对 null / undefined 做的是「裸词」匹配, 强度刻意保留 —— 目的是宁可误报,
 * 也不放过任何一个「未渲染值漏进 DOM」。代价是 **策展正文 (macro_signal.json 等) 里
 * 不得出现裸的 null / undefined / NaN 字样**, 否则会以正确的输出触发失败。
 * 描述「无激活情景」请写字面中文 (如「未达成」), 与前端 activeScenario 为空时的展示一致。
 * 2026-09-24: 曾因 scenarios[1].next 写「回落为 null(四条情景无一全命中)」误报过一次。 */
const BAD = [/>\s*NaN\s*</, /NaN\s*(bp|%|pt|\$)/, /undefined/, /[^a-zA-Z]null[^a-zA-Z]/, />\s*-\s*</];
function scanHtml(section, html) {
  const hits = [];
  for (const re of BAD) {
    // 必须用全局匹配计数: String.match(非全局) 只回首个匹配,
    // 曾因此让 6 处同类问题在日志里只显示成 1 处, 多花了一轮排查。
    const g = new RegExp(re.source, re.flags.indexOf('g') >= 0 ? re.flags : re.flags + 'g');
    const all = html.match(g);
    if (!all) continue;
    const i = html.search(re);
    const ctx = html.slice(Math.max(0, i - 50), i + all[0].length + 50).replace(/\s+/g, ' ');
    hits.push('"' + all[0].trim() + '" ×' + all.length + ' 处 · 位置 ' + i + ' · …' + ctx + '…');
  }
  return hits;
}

/* 触发 DOMContentLoaded(渲染 assets 首屏) */
const contentEl = documentStub.getElementById('content');
let currentHtml = '';
contentEl.onInnerHTML = (h) => { currentHtml = h; };

try {
  if (!domReadyCb) throw new Error('DOMContentLoaded 回调未注册');
  domReadyCb();
  results.push(['DOMContentLoaded 初始化', 'OK']);
} catch (e) {
  results.push(['DOMContentLoaded 初始化', 'FAIL: ' + (e.stack || e.message).split('\n').slice(0, 3).join(' | ')]);
  failures++;
}

/* 组装本板块的「完整页面 HTML」。
 * 背景 (2026-09-24): ai 板块是两段式渲染 —— switchSection('ai') 只把子导航外壳写进
 *   #content, 真正的卡片 (总览 / 各层 / 国产替代) 是写进 #aiTabBody 的。旧版只扫
 *   currentHtml, 于是 AI 全部卡片正文 (含新增的剪刀差卡片) 从来没有被脏数据扫描覆盖
 *   过 —— 日志一路 [PASS], 实际是假绿灯。这里把 content 之外所有被写入过的容器一并纳入。 */
function collectHtml() {
  let out = currentHtml;
  Object.keys(idRegistry).forEach(k => {
    if (k === 'content') return;              // currentHtml 已是它的内容
    const h = idRegistry[k]._innerHTML;
    if (h) out += '\n' + h;
  });
  return out;
}

/* 图表必须真的落在 HTML 里。
 * 桩的 getElementById 恒返回元素 (浏览器在"卡片未渲染"时返回 null), 于是
 * 「卡片没渲染、图表照样创建」这类静默失败在旧版冒烟里完全不可见。
 * 用 canvas id 是否出现在 HTML 中做交叉校验, 把这个盲区补上。
 * 现阶段仅记为 WARN (不阻断): 判定依赖"卡片是否条件渲染"与"图表守卫是否带数据判断"
 * 两者一致, 而各板块写法尚未逐一对齐, 先观察若干轮 CI 再决定是否提升为 FAIL。 */
function orphanCharts(from, html) {
  const miss = [];
  for (let i = from; i < chartInstances.length; i++) {
    const c = chartInstances[i];
    const cid = c.canvas && c.canvas.attributes && c.canvas.attributes.id;
    if (cid && html.indexOf('<canvas id="' + cid + '"') < 0) miss.push(cid);
  }
  return miss;
}

/* 逐板块渲染 */
for (const sec of SECTIONS) {
  // 清掉上一板块在各容器里留下的内容, 否则残留会被算进本板块的扫描结果
  Object.keys(idRegistry).forEach(k => { idRegistry[k]._innerHTML = ''; });
  const chartsBefore = chartInstances.length;
  try {
    sandbox.switchSection(sec);
    const html = collectHtml();
    const len = html.length;
    const dirty = scanHtml(sec, html);
    const nCharts = chartInstances.length - chartsBefore;
    const orphan = orphanCharts(chartsBefore, html);
    if (orphan.length) warns.push(sec + ': 图表已创建但 canvas 不在 HTML 中 → ' + orphan.join(', '));
    if (len < 500) throw new Error('内容过短 (' + len + ' 字符),疑似渲染不完整');
    if (dirty.length) throw new Error('HTML 含脏数据: ' + dirty.join(', '));
    results.push(['渲染 ' + sec, 'OK (' + len + ' 字符, ' + nCharts + ' 图表)']);
  } catch (e) {
    results.push(['渲染 ' + sec, 'FAIL: ' + (e.stack || e.message).split('\n').slice(0, 3).join(' | ')]);
    failures++;
  }
}

/* signal 板块六个子标签全覆盖: 默认只渲染「推导」，状态/尺度/关系/体检/数据需显式切换后扫描,
 * 否则新增子标签内容会成为脏数据扫描盲区 (同 2026-09-24 AI 板块两段式渲染的教训)。 */
for (const tab of ['state', 'scale', 'relation', 'audit', 'data', 'thesis']) {
  Object.keys(idRegistry).forEach(k => { idRegistry[k]._innerHTML = ''; });
  try {
    sandbox._renderSignalTab(tab);
    const html = collectHtml();
    const dirty = scanHtml('signal/' + tab, html);
    if (dirty.length) throw new Error('HTML 含脏数据: ' + dirty.join(', '));
    results.push(['渲染 signal/' + tab, 'OK (' + html.length + ' 字符)']);
  } catch (e) {
    results.push(['渲染 signal/' + tab, 'FAIL: ' + (e.stack || e.message).split('\n').slice(0, 3).join(' | ')]);
    failures++;
  }
}

/* 图表配置有效性:每个 Chart 都应有 type+data */
let badCharts = 0;
for (const c of chartInstances) {
  if (!c.config || !c.config.type || !c.config.data) badCharts++;
}
results.push(['图表配置完整性 (' + chartInstances.length + ' 个)', badCharts === 0 ? 'OK' : 'FAIL: ' + badCharts + ' 个配置不完整']);
if (badCharts) failures++;

/* 数值合理性: trendData 中 unit='%' 的变化幅度不得超过 ±300% (防止"点位差冒充百分比"类错误) */
const D = vm.runInContext('DATA', sandbox);
const crazy = [];
for (const sec of SECTIONS) {
  const td = (D[sec] || {}).trendData || [];
  for (const t of td) {
    if (t.unit !== '%') continue;
    for (const k of ['d', 'w', 'm', 'h6']) {
      const v = (t.changes || {})[k];
      if (typeof v === 'number' && Math.abs(v) > 300) crazy.push(sec + '.' + t.name + '.' + k + '=' + v + '%');
    }
  }
}
results.push(['数值合理性(%变化≤300)', crazy.length === 0 ? 'OK' : 'FAIL: ' + crazy.join(', ')]);
if (crazy.length) failures++;

/* 数据要点抽验(真实数据锚点) — const 声明不挂到全局对象,须在 vm 内取值 */
const anchors = [];
try {
  anchors.push(['meta.lastUpdated', D.meta.lastUpdated]);
  const tenY = (D.rates.metrics || []).find(m => /10年|10Y/i.test(m.name || ''));
  if (tenY) anchors.push(['10Y美债', tenY.value]);
  anchors.push(['板块数', Object.keys(D).filter(k => SECTIONS.includes(k)).length]);
  results.push(['数据锚点: ' + anchors.map(a => a[0] + '=' + a[1]).join(' | '), 'OK']);
} catch (e) {
  results.push(['数据锚点抽验', 'FAIL: ' + e.message]);
  failures++;
}

/* 三层雷达隔离守卫: 配置层只能给风险预算, 不能进短雷达候选当方向标签。 */
const illegalCross = [];
const crossKeys = ['stance', 'tone', 'verdict', 'crossLabel', 'crossTone', 'allocationStance'];
for (const c of ((D.tradeRadar || {}).candidates || [])) {
  for (const k of crossKeys) {
    if (Object.prototype.hasOwnProperty.call(c, k)) illegalCross.push((c.key || '?') + '.' + k);
  }
}
results.push(['配置层退出选股(短雷达无交叉标签)',
  illegalCross.length === 0 ? 'OK' : 'FAIL: ' + illegalCross.join(', ')]);
if (illegalCross.length) failures++;

const rb = (D.allocationRadar || {}).riskBudget || {};
const rbOK = rb.scope === 'risk-only' && typeof rb.cap === 'number'
  && isFinite(rb.cap) && rb.cap >= 0.35 && rb.cap <= 1;
results.push(['配置层风险预算(risk-only, cap 0.35~1)',
  rbOK ? 'OK: cap=' + rb.cap : 'FAIL: scope=' + rb.scope + ' cap=' + rb.cap]);
if (!rbOK) failures++;

/* 框架层守卫 (2026-12-07): 关系身份只能取预注册四值, rejected 不得 displayable;
 * 体检复现率无双算记录时必须为 null (不得用旧诊断数充当)。 */
const rl = D.relationLedger || {};
const validStatuses = ['verified', 'conditional', 'rejected', 'untested'];
const relRows = rl.relations || [];
const relOK = relRows.length >= 4
  && relRows.every(r => validStatuses.includes(r.status)
                     && typeof r.displayable === 'boolean'
                     && (r.displayable === (r.status === 'verified' || r.status === 'conditional'))
                     && r.hypothesis && r.evidence && r.decision);
results.push(['关系台账身份合法(rejected不进结论)',
  relOK ? 'OK: ' + relRows.length + ' 条 / ' + JSON.stringify(rl.byStatus || {}) : 'FAIL: 身份或 displayable 不一致']);
if (!relOK) failures++;
const fa = D.frameworkAudit || {};
const repro = (fa.metrics || []).find(m => m.id === 'reproduction');
const reproOK = repro && (repro.value === null || (typeof repro.value === 'number' && repro.value >= 0 && repro.value <= 100));
results.push(['体检复现率不臆造(无数据=null)',
  reproOK ? 'OK: value=' + repro.value + ' / ' + repro.detail : 'FAIL: 复现率字段异常']);
if (!reproOK) failures++;
const scm = D.scaleSignals || {};
const scaleOK = (scm.signals || []).length >= 5
  && (scm.signals || []).every(s => s.changes && ['d', 'w', 'm', 'h6'].every(h => s.changes[h])
                              && typeof s.conflict === 'boolean');
results.push(['尺度矩阵四窗口完整',
  scaleOK ? 'OK: ' + (scm.signals || []).length + ' 信号 / ' + (scm.conflicts || []).length + ' 冲突' : 'FAIL: 尺度字段缺失']);
if (!scaleOK) failures++;
/* 统一状态向量守卫: 只描述状态, 不得含 direction 字段; 跨源一致只统计 >=2 板块维度。 */
const sv = D.stateVector || {};
const svDims = sv.dimensions || [];
const svOK = svDims.length >= 6
  && svDims.every(r => r.id && r.name && !('direction' in r)
                    && typeof r.crossSourceAgree === (r.boardCount >= 2 ? 'boolean' : 'object')
                    && (r.boardCount >= 2 || r.crossSourceAgree === null))
  && (sv.crossSourceTotal === svDims.filter(r => r.boardCount >= 2).length)
  && sv.modelAssumption === true;
results.push(['状态向量无方向且跨源口径正确',
  svOK ? 'OK: ' + svDims.length + ' 维 / 跨源 ' + sv.crossSourceAgree + '/' + sv.crossSourceTotal : 'FAIL: 状态向量字段异常']);
if (!svOK) failures++;
const reproReal = repro && repro.value !== null && /归因可复现/.test(repro.detail || '');
results.push(['复现率双算落地(不再是无数据)',
  reproReal ? 'OK: ' + repro.value + '% / ' + repro.detail : 'INFO: 仍无双算数据']);

/* 数据健康守卫: 计数自洽 + 问题清单无脏值 + 年度序列按发布日口径标注。
 * 频率分级 SLA 是数据新鲜度判据, 不得被当成信号有效性结论。 */
const dh = D.dataHealth || {};
const dhS = dh.summary || {};
const dhIssues = dh.issues || [];
const dhSumOK = Number.isFinite(dhS.total)
  && dhS.total === (dhS.ok || 0) + (dhS.stale || 0) + (dhS.noData || 0)
                 + (dhS.insufficient || 0) + (dhS.retired || 0)
  && Number.isFinite(dhS.insufficient)
  && dh.byFrequency && typeof dh.byFrequency === 'object' && !Array.isArray(dh.byFrequency)
  && dhIssues.every(r => r && r.key && !(String(r.age).includes('NaN'))
                      && !(String(r.slaDays).includes('NaN'))
                      && !(String(r.sampleSize).includes('NaN')));
results.push(['数据健康计数自洽且无脏值',
  dhSumOK ? 'OK: ' + dhS.total + ' 条 / 需关注 ' + dhIssues.length
          : 'FAIL: dataHealth 计数或字段异常']);
if (!dhSumOK) failures++;
const dhSpecial = (dh.specialNotes || []).find(x => x && x.key === 'deficit_gdp');
const dhAnnualOK = !dhSpecial || (dhSpecial.releasedAt && dhSpecial.nextRelease);
results.push(['年度财政序列按发布日口径标注',
  dhAnnualOK ? 'OK: ' + (dhSpecial ? dhSpecial.releasedAt + ' → ' + dhSpecial.nextRelease : '无需标注')
             : 'FAIL: 年度序列缺发布日/下次发布']);
if (!dhAnnualOK) failures++;
/* 透明度守卫: SLA 阈值必须来自配置而非文案; 分位双窗口并列且 deep 窗口实况可核对;
 * 少点序列必须降级为 INSUFFICIENT, 不得伪装成 OK。 */
const dhSla = dh.slaTable || [];
const dhDep = dh.depthAudit || [];
const dhSlaOK = dhSla.length >= 5
  && dhSla.every(r => r && r.label && Number.isFinite(r.maxAge) && Number.isFinite(r.releaseLag));
results.push(['SLA 阈值来自配置且逐档可见',
  dhSlaOK ? 'OK: ' + dhSla.length + ' 档 / ' + dhSla.map(r => r.label + ' ' + r.maxAge + 'd').join(' · ')
          : 'FAIL: slaTable 缺失或字段异常']);
if (!dhSlaOK) failures++;
const dhDepOK = dhDep.length >= 3
  && dhDep.every(r => r && r.key && Number.isFinite(r.points) && Number.isFinite(r.pct252)
                    && Number.isFinite(r.pct1000) && Number.isFinite(r.win252Actual)
                    && Number.isFinite(r.win1000Actual) && r.win1000Actual <= r.win252Actual * 4 + 1
                    && typeof r.full1000 === 'boolean');
results.push(['分位双窗口与深度差可见',
  dhDepOK ? 'OK: ' + dhDep.length + ' 序列 / ' + dhDep.filter(r => r.full1000).length + ' 条满 1000 点'
          : 'FAIL: depthAudit 字段异常']);
if (!dhDepOK) failures++;
const dhInsOK = (dhS.insufficient || 0) >= 1
  && dhIssues.some(r => r && r.status === 'INSUFFICIENT'
                     && Number.isFinite(r.sampleSize) && Number.isFinite(r.minSample)
                     && r.sampleSize < r.minSample);
results.push(['少点序列降级为样本不足',
  dhInsOK ? 'OK: ' + dhS.insufficient + ' 条 / 样本量低于下限且未伪装成正常'
          : 'FAIL: 无样本不足记录或字段异常']);
if (!dhInsOK) failures++;

/* 验证证据档案守卫: 证据链字段完整、CI 无脏值、新鲜度绑定存在;
 * 形式检验与证伪结论必须并置, 否则「统计显著 ≠ 机制成立」的张力会丢失。 */
const vd = D.validationDossier || {};
const vdG = vd.gapShrinkResult || {};
const vdF = vd.falsification || {};
const vdFr = vd.freshness || {};
const vdHasNaN = function (o) {
  if (typeof o === 'number') return !Number.isFinite(o);
  if (Array.isArray(o)) return o.some(vdHasNaN);
  if (o && typeof o === 'object') return Object.keys(o).some(function (k) { return vdHasNaN(o[k]); });
  return String(o).indexOf('NaN') >= 0;
};
const vdSumOK = vd.status && vd.hypothesis && vd.target
  && Array.isArray(vd.passCriteria) && vd.passCriteria.length >= 2
  && Array.isArray(vd.horizons) && vd.horizons.length >= 1
  && vdG.breakAvg && vdG.baseAvg && vdG.stateAvg && vdG.tensionAvg
  && vdG.bootstrapVsBase && vdF.breakDownDelta && vdF.trueBreakOnly
  && !vdHasNaN(vdG) && !vdHasNaN(vdF);
results.push(['验证档案证据链完整且无脏值',
  vdSumOK ? 'OK: ' + vd.status + ' / ' + vd.horizons.join('/') + ' 日 / ' + vd.passCriteria.length + ' 条判据'
          : 'FAIL: validationDossier 字段缺失或含 NaN']);
if (!vdSumOK) failures++;
const vdFreshOK = typeof vdFr.stale === 'boolean' && vd.frozenAt && vd.sampleWindow
  && vd.evidenceDate && Array.isArray(vdFr.changedParams);
results.push(['证据新鲜度绑定完整',
  vdFreshOK ? 'OK: 冻结于 ' + vd.frozenAt + ' / ' + (vdFr.stale ? '参数已变更' : '参数一致')
            : 'FAIL: freshness 字段缺失']);
if (!vdFreshOK) failures++;
const vdTensionOK = vdG.formalCriteriaPass === true && !!vdF.conclusion && !!vd.decision;
results.push(['形式检验与证伪结论并置',
  vdTensionOK ? 'OK: 形式判据通过但证伪结论保留（统计显著 ≠ 机制成立）'
              : 'FAIL: 形式检验或证伪结论缺失，张力不可见']);
if (!vdTensionOK) failures++;

/* 事实型耦合守卫: 血缘/状态一致/条件触发三种边一律 direction=null 且不可进结论;
 * 血缘消费方不得混入 meta/globalRegime; 条件判定不得把需人工判读的行标成 true/false。 */
const ce = D.couplingEdges || {};
const edges = ce.edges || [];
const covOK = ce.total === edges.length
  && ce.directionFree === true
  && edges.length > 0
  && edges.every(e => ['structural','observed','conditional'].includes(e.evidenceType)
                   && e.direction === null && e.displayable === false);
results.push(['事实型耦合方向自由', covOK ? 'OK: ' + edges.length + ' 条 / ' + JSON.stringify(ce.byType || {}) : 'FAIL: 方向字段或身份异常']);
if (!covOK) failures++;
const lin = ce.lineage || {};
const badSec = Object.keys(lin.sectionKeys || {}).filter(s => ['meta','globalRegime','couplingEdges'].includes(s));
const linOK = (lin.sharedSeries || []).length > 0 && badSec.length === 0;
results.push(['血缘消费方为观测板块', linOK ? 'OK: ' + Object.keys(lin.sectionKeys || {}).length + ' 板块 / ' + (lin.sharedSeries || []).length + ' 共享序列' : 'FAIL: 混入汇总层 ' + badSec.join(',')]);
if (!linOK) failures++;
const atx = ce.activeTransmission || {};
const atxOK = (atx.edges || []).length > 0
  && (atx.edges || []).every(a => (a.matched === true || a.matched === false || a.matched === null)
                                && typeof a.basis === 'string' && a.basis.length > 0);
results.push(['条件传导不臆造判读', atxOK ? 'OK: 触发 ' + atx.triggered + ' / 人工判读 ' + atx.manualRead : 'FAIL: 条件判读字段异常']);
if (!atxOK) failures++;

/* 观测层数据守卫（已并入 signal 板块）: 影子期只输出观测层, 不得出现方向结论卡或裸脏值。
 * 虽不再有独立导航入口, 数据 key 仍保留, 守卫继续覆盖合并后的证据区。 */
const ts = D.transmissionSignal || {};
const tsChannels = ts.channels || [];
const tsOK = ts.enabled === true
  && ts.shadow && ts.shadow.conclusionEnabled === false
  && !Object.prototype.hasOwnProperty.call(ts, 'conclusion')
  && tsChannels.length >= 6
  && tsChannels.every(ch => typeof ch.score === 'number' && isFinite(ch.score)
                          && ch.score >= 0 && ch.score <= 100
                          && typeof ch.spread === 'number' && isFinite(ch.spread)
                          && ch.spread >= 0 && ch.spread <= 100);
results.push(['传导板块观测层(影子期无结论卡)',
  tsOK ? 'OK: ' + tsChannels.length + ' 通道 / ' + (ts.breaks || []).length + ' 断点'
       : 'FAIL: enabled=' + ts.enabled + ' conclusionEnabled=' + ((ts.shadow || {}).conclusionEnabled)]);
if (!tsOK) failures++;

const tsDirKeys = ['stance', 'tone', 'verdict', 'action', 'recommendation', 'signal'];
const tsDirHits = [];
for (const ch of tsChannels) {
  for (const k of tsDirKeys) {
    if (Object.prototype.hasOwnProperty.call(ch, k)) tsDirHits.push(ch.id + '.' + k);
  }
}
for (const t of (ts.tensions || [])) {
  for (const k of tsDirKeys) {
    if (Object.prototype.hasOwnProperty.call(t, k)) tsDirHits.push((t.id || '?') + '.' + k);
  }
}
results.push(['传导板块无方向建议字段',
  tsDirHits.length === 0 ? 'OK' : 'FAIL: ' + tsDirHits.join(', ')]);
if (tsDirHits.length) failures++;

/* 传导机制卡片守卫: current 必须动态回填且期次与 ER 最新公布一致。
 * 2026-12 前此处硬编码 7 月数据, 修复后禁止回归; CPI 用本地现算期次, 不强制匹配 ER。
 * recession 叙事同源旧数值一并守卫, 避免板块间自相矛盾。 */
const tmInd = (((D.economy || {}).transmissionMap || {}).indicators) || [];
const tmRel = {};
for (const r of ((D.economy || {}).releases || [])) tmRel[r.tag] = r;
const tmBad = [];
if (tmInd.length !== 5) tmBad.push('indicators总数=' + tmInd.length);
for (const x of tmInd) {
  const c = x && x.current;
  if (!c || typeof c !== 'string' || /null|undefined|NaN/.test(c)) {
    tmBad.push((x && x.tag || '?') + ':current缺失'); continue;
  }
  if (/7月 CPI 3\.4%|7月 -23K|Q2 实际 1\.5%|7月 核心 PCE|7月 4\.1%/.test(c))
    tmBad.push(x.tag + ':旧硬编码');
  const er = tmRel[x.tag];
  if (er && er.periodLabel && x.tag !== 'CPI' && c.indexOf(er.periodLabel) < 0)
    tmBad.push(x.tag + ':期次≠' + er.periodLabel);
}
if (/初请 199K|非农 -23K/.test(((D.recession || {}).analystView) || ''))
  tmBad.push('recession叙事旧数值');
results.push(['传导卡片期次与最新公布一致',
  tmBad.length === 0 ? 'OK: ' + tmInd.length + ' 张卡'
                     : 'FAIL: ' + tmBad.join(', ')]);
if (tmBad.length) failures++;

/* 统一张力池守卫: 自动发现不得带方向字段/裸值; 端点唯一; 历史快照全字段且日期单调 */
const tp = D.tensionPool || {};
const tpItems = tp.items || [];
const tpBad = [];
const tpKinds = ['corr_break', 'extreme_opposition', 'cross_source', 'scale_conflict', 'data_vs_price'];
if (!tpItems.length) tpBad.push('张力池为空');
const tpIds = {}, tpLabels = {};
for (const x of tpItems) {
  if (!x || !x.id || !x.kind || !x.kindLabel || tpKinds.indexOf(x.kind) < 0) {
    tpBad.push('身份字段缺失'); continue;
  }
  if (tpIds[x.id]) tpBad.push('id重复:' + x.id);
  tpIds[x.id] = 1;
  for (const k of ['direction', 'signal', 'action', 'recommendation', 'stance']) {
    if (x[k] !== undefined) tpBad.push(x.id + ':方向字段' + k);
  }
  for (const k of ['interpretation', 'falsify', 'a', 'b', 'kindLabel', 'trend']) {
    if (typeof x[k] === 'string' && /null|undefined|NaN/.test(x[k])) tpBad.push(x.id + ':裸值' + k);
  }
  for (const k of ['gap', 'aPctl', 'bPctl', 'rarity', 'delta5', 'delta20', 'severity', 'durationDays']) {
    if (x[k] !== null && x[k] !== undefined && !Number.isFinite(x[k])) tpBad.push(x.id + ':脏值' + k);
  }
  if (typeof x.falsify !== 'string' || x.falsify.length < 10) tpBad.push(x.id + ':缺证伪线');
  if (x.kind === 'corr_break' || x.kind === 'extreme_opposition') {
    for (const k of [x.a, x.b]) {
      if (tpLabels[k]) tpBad.push('端点重复:' + k);
      tpLabels[k] = 1;
    }
  }
}
const tpP = tp.params || {};
for (const k of ['window', 'minHistory', 'gapMin', 'corrMin', 'zMin', 'noveltyMin', 'displayQuota']) {
  if (tpP[k] === undefined || tpP[k] === null) tpBad.push('参数缺失:' + k);
}
const tpH = tp.history || {};
const tpSnaps = tpH.snapshots || [];
if (!tpSnaps.length) tpBad.push('历史快照为空');
const tpLast = tpSnaps[tpSnaps.length - 1] || {};
if (tpLast.date !== tp.asOf) tpBad.push('快照日期≠数据日');
if (!Array.isArray(tpLast.items) || tpLast.items.length !== tpItems.length) tpBad.push('快照条数≠当前池');
if ((tpLast.items || []).some(r => !r || !('aPctl' in r) || !('rarity' in r) || !('delta20' in r) || !('kind' in r)))
  tpBad.push('快照字段不全');
for (let i = 1; i < tpSnaps.length; i++) {
  if (tpSnaps[i].date <= tpSnaps[i - 1].date) tpBad.push('快照日期非单调');
}
results.push(['张力池自动发现守卫',
  tpBad.length === 0 ? 'OK: ' + tpItems.length + ' 条 / ' + tpSnaps.length + ' 快照 / '
      + Object.keys(tp.byKind || {}).length + ' 类'
                     : 'FAIL: ' + tpBad.join(', ')]);
if (tpBad.length) failures++;

/* 今日焦点 + 统一风险预算守卫: 单一入口只做导航与同屏对齐, 不得变成新的方向层 */
const fo = D.focus || {}, rbv = D.riskBudget || {};
const frBad = [];
if (!(fo.items || []).length) frBad.push('焦点列表为空');
const focusTargets = ['signal', 'economy', 'assets', 'risk', 'allocationRadar', 'tradeRadar'];
for (const it of (fo.items || [])) {
  for (const k of ['kind', 'badge', 'title', 'detail', 'asOf', 'target']) {
    if (typeof it[k] !== 'string' || !it[k]) frBad.push('字段缺失:' + k);
  }
  if (focusTargets.indexOf(it.target) < 0) frBad.push('跳转目标非法:' + it.target);
  for (const k of ['direction', 'signal', 'action', 'recommendation', 'stance']) {
    if (it[k] !== undefined) frBad.push('方向字段:' + k);
  }
  for (const k of ['kind', 'badge', 'title', 'detail', 'asOf']) {
    if (/null|undefined|NaN/.test(String(it[k]))) frBad.push('裸值:' + k);
  }
  if (it.kind !== '状态说明' && it.kind !== '数据健康' && it.kind !== '体系分歧'
      && !Number.isFinite(it.weight)) frBad.push('权重非数值:' + it.title);
}
const rLayers = rbv.layers || {};
for (const k of ['allocation', 'trading', 'tension']) if (!rLayers[k]) frBad.push('风险预算缺层:' + k);
if (!Array.isArray(rbv.axisAlignment) || rbv.axisAlignment.length !== 4) frBad.push('轴对照数≠4');
if (!Array.isArray(rbv.divergences)) frBad.push('分歧列表非数组');
if (!rbv.purpose || /direction|recommendation|action/.test(rbv.purpose)) frBad.push('风险预算含方向字段');
results.push(['今日焦点与风险预算守卫',
  frBad.length === 0 ? 'OK: 焦点 ' + (fo.items || []).length + ' 条 / 轴对照 '
      + (rbv.axisAlignment || []).length + ' / 分歧 ' + (rbv.divergences || []).length
                     : 'FAIL: ' + frBad.join(', ')]);
if (frBad.length) failures++;

/* 交易雷达非对称评分 v2: 必须落在 1-5 且带可审计方法；downside=0 不得误判为最差
   方法白名单: 单边候选=20日波动归一+有界压缩; 相对价值(pairbreak)=规则固定中性 */
const asymBad = [];
const ASYM_METHODS = ['有界压缩', '规则固定中性'];
for (const cd of ((D.tradeRadar || {}).candidates || [])) {
  const a = cd.asymmetry || {};
  if (!Number.isFinite(a.score) || a.score < 1 || a.score > 5) asymBad.push(cd.id + ':分数越界');
  if (typeof a.method !== 'string' || !ASYM_METHODS.some(k => a.method.indexOf(k) >= 0)) asymBad.push(cd.id + ':缺合法方法');
  if (cd.downsidePct === 0 && a.score === 1) asymBad.push(cd.id + ':downside=0误给1分');
}
results.push(['非对称评分 v2 守卫',
  asymBad.length === 0 ? 'OK: ' + ((D.tradeRadar || {}).candidates || []).length + ' 笔候选'
                       : 'FAIL: ' + asymBad.slice(0, 8).join(', ')]);
if (asymBad.length) failures++;

report();

function report(forceExit) {
  console.log('\n================ 渲染冒烟测试 ================');
  for (const [name, res] of results) console.log((res.startsWith('OK') ? '  [PASS] ' : '  [FAIL] ') + name + (res === 'OK' ? '' : ' — ' + res.replace(/^OK ?/, '')));
  if (warns.length) {
    console.log('  ---- 观察项 (不阻断) ----');
    for (const w of warns) console.log('  [WARN] ' + w);
  }
  console.log('============================================');
  console.log(failures === 0 ? '结果: 全部通过' : '结果: ' + failures + ' 项失败');
  process.exit(forceExit !== undefined ? forceExit : (failures === 0 ? 0 : 1));
}
