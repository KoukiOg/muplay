// パーティテスト JS 側: HTML L296–478 の FGOCalc をそのまま読み、
// ランダム生成した入力 S で計算し、比較対象値を tools/js_out.json に書き出す。
//
// 実行:
//   node tools/parity_calc.js
//
// 出力はファイルに書く（サンドボックスでは他プロセスの stdout をパイプで捕捉できないことがある）。
// 末尾に統計を stdout へ JSON で出す。JS 側は一切修正しない（HTML が真源）。
'use strict';
const fs = require('fs');
const path = require('path');

const ROOT = path.resolve(__dirname, '..');
const HTML = path.join(ROOT, 'fgo-calc-src', 'FGO スクショ火力計算.html');
const DATA = path.join(ROOT, 'src', 'muplay', 'fgo', 'data', 'fgo-data.json');
const OUT = path.join(__dirname, 'js_out.json');

// 元 HTML はローカルだけに保存する。CI は保存済みの JS 計算結果を使う。
const raw = fs.readFileSync(HTML, 'utf8');
const start = raw.indexOf('const FGOCalc = (() => {');
const end = raw.indexOf("if (typeof module !== 'undefined') module.exports = FGOCalc;", start);
if (start < 0 || end < 0 || raw.indexOf('const FGOCalc = (() => {', start + 1) !== -1) {
  throw new Error('FGOCalc の範囲を一意に特定できません');
}
const FGOCalc = eval(raw.slice(start, end) + '\nFGOCalc;');
for (const fn of ['gv', 'svtAtk', 'collect', 'sum', 'compute', 'enemyTraits', 'killProb']) {
  if (typeof FGOCalc[fn] !== 'function') throw new Error('FGOCalc.' + fn + ' が無い');
}

// ---------- 入力スキーマ（HTML L481–507 の fresh() と同一） ----------
const D = JSON.parse(fs.readFileSync(DATA, 'utf8'));
const byId = {};
D.svt.forEach((s) => (byId[s.i] = s));
const idOf = (n) => (D.svt.find((s) => s.n === n) || {}).i || null;
const fresh = () => ({
  slots: [
    { id: idOf('マーリン'), ver: [0, 1, 0], used: [false, false, false], lv: [10, 10, 10] },
    { id: idOf('光のコヤンスカヤ'), ver: [0, 0, 0], used: [false, false, false], lv: [10, 10, 10] },
    { id: idOf('U-オルガマリー'), ver: [0, 0, 0], used: [false, false, false], lv: [10, 10, 10] },
  ],
  atkSlot: 2,
  att: { lv: 120, fou: 1000, ce: 0, npv: 0, nplv: 1, oc: 1, append: false, cs: true, gs: false, hp: 100, se: null, seN: 0, atkOv: 0 },
  mc: { id: 1, lv: 10, used: [false, false, false] },
  enemy: { cls: '', attr: -1, aff: 'auto', spdef: 0, hp: 0, n: 1 },
  extra: { ev: 0, atk: 0, def: 0, b: 0, a: 0, q: 0, np: 0, pow: 0, crit: 0, flat: 0, spd: 0 },
  ov: {},
  chain: { cards: ['NP', 'B', 'B'], crit: [false, false, false], ex: true },
});

// ---------- 乱数（seed 固定で再現可能） ----------
function mulberry32(seed) {
  let a = seed >>> 0;
  return () => {
    a = (a + 0x6d2b79f5) >>> 0;
    let t = a;
    t = Math.imul(t ^ (t >>> 15), t | 1);
    t ^= t + Math.imul(t ^ (t >>> 7), t | 61);
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}
class Rng {
  constructor(seed) { this.f = mulberry32(seed); }
  bool(p = 0.5) { return this.f() < p; }
  int(lo, hi) { return lo + Math.floor(this.f() * (hi - lo + 1)); } // 両端含む
  pick(arr) { return arr[Math.floor(this.f() * arr.length)]; }
  chance(p) { return this.f() < p; }
}

const SUPPORT = ['マーリン', '光のコヤンスカヤ', 'U-オルガマリー', '諸葛孔明〔エルメロイII世〕', 'アルトリア・ペンドラゴン', 'オベロン', 'ギルガメッシュ', 'ネロ・クラウディウス', 'ジル・ド・レェ'];
// 宝具・効果の分岐を意図的に踏ませるアタッカー（データに無い名前は除外される）
const ARCHETYPES = [
  { n: 'オベロン', why: 'boost(宝具バフ重複上限)' },
  { n: '宮本武蔵', why: 'count 型宝具 co/v2/tl' },
  { n: 'ロムルス=クィリヌス', why: 'count 型 + mx 上限' },
  { n: 'アン・ボニー&メアリー・リード', why: 'HpratioLow' },
  { n: 'アーラシュ', why: 'dmg 複数ブロック + flat 倍' },
  { n: 'ネロ・クラウディウス', why: 'npPost 効果' },
  { n: 'マシュ・キリエライト', why: 'np[] 複数（npv クランプ）' },
  { n: 'アルトリア・ペンドラゴン', why: '条件付き q/oi 効果' },
  { n: 'ギルガメッシュ', why: 'flat(神性)' },
  { n: '諸葛孔明〔エルメロイII世〕', why: 'oc 加算' },
  { n: 'エレシュキガル', why: 'toggle 型 tl' },
  { n: 'ジークフリート', why: 'co のみ（v2 無し）' },
  { n: 'ウィリアム・テル', why: 'co=0 → count 不使用' },
  { n: 'マーリン', why: '宝具に dmg 無し' },
];
const CHAINS = [
  { cards: ['NP', 'B', 'B'], crit: [false, false, false], ex: true },
  { cards: ['B', 'B', 'B'], crit: [true, false, false], ex: true },
  { cards: ['A', 'A', 'A'], crit: [true, false, false], ex: true },
  { cards: ['B', 'A', 'Q'], crit: [false, true, false], ex: true },
  { cards: ['NP', 'A', 'Q'], crit: [false, false, false], ex: false },
  { cards: ['Q', 'Q', 'B'], crit: [false, false, true], ex: true },
  { cards: ['NP', 'NP', 'B'], crit: [false, false, false], ex: true },
  { cards: ['B', 'B', 'A'], crit: [false, true, true], ex: false },
  { cards: ['A', 'NP', 'B'], crit: [true, false, true], ex: true },
  { cards: ['Q', 'B', 'A'], crit: [true, true, true], ex: true },
  { cards: ['NP', 'A', 'A'], crit: [false, true, false], ex: true },
  { cards: ['B', 'Q', 'Q'], crit: [false, false, false], ex: true },
];
const CLS = Object.keys(D.cls);
const MC_IDS = D.mc.map((m) => m.i);

function randSlot(rng, id) {
  const ver = [], used = [], lv = [];
  const svt = byId[id];
  for (let k = 0; k < 3; k++) {
    const vers = svt && svt.sk[k] ? svt.sk[k].length : 1;
    let v;
    if (rng.chance(0.12)) v = rng.int(0, 6); // バージョン超限（Math.min でクランプ）
    else if (rng.chance(0.08)) v = -1; // 負 index → JS では undefined（スキルごとスキップ）
    else v = rng.int(0, Math.max(0, vers - 1));
    ver.push(v);
    used.push(rng.bool(0.8));
    lv.push(rng.chance(0.1) ? 0 : rng.int(1, 10));
  }
  return { id, ver, used, lv };
}

function buildCase(idx, rng, forcedAttacker, forcedNull) {
  const S = fresh();
  // 0.1.0 の固定シードに使った母集団を保つ。
  const pool = D.svt.filter((s) => s.no <= 487 && D.cur[s.g]);
  const atkId = forcedAttacker != null ? forcedAttacker : rng.pick(pool).i;
  const mates0 = [];
  if (rng.chance(0.4)) {
    for (const n of SUPPORT) { const i = idOf(n); if (i && i !== atkId) mates0.push(i); }
  }
  const cand = mates0.length ? mates0 : pool.map((s) => s.i);
  const mates = [];
  while (mates.length < 2) {
    const c = rng.pick(cand);
    if (c !== atkId && !mates.includes(c)) mates.push(c);
  }
  const atkSlot = rng.int(0, 2);
  const slots = [null, null, null];
  slots[atkSlot] = randSlot(rng, atkId);
  let mi = 0;
  for (let i = 0; i < 3; i++) if (i !== atkSlot) slots[i] = randSlot(rng, mates[mi++]);
  S.slots = slots;
  S.atkSlot = atkSlot;
  if (forcedNull) slots[atkSlot].id = 999999; // byId に無い id → compute は null を返す

  const atkSvt = byId[atkId];
  const npLen = atkSvt && atkSvt.np ? atkSvt.np.length : 1;
  const att = S.att;
  att.lv = rng.chance(0.5) ? rng.pick([120, 100, 80, 1, 200]) : 0; // 0 → svt.lm にフォールバック
  att.fou = rng.chance(0.6) ? 1000 : rng.pick([0, 2000, 500]);
  att.ce = rng.chance(0.7) ? 0 : rng.int(100, 600);
  att.npv = rng.chance(0.75) ? rng.int(0, npLen - 1) : rng.pick([0, 9, -1]);
  att.nplv = rng.chance(0.5) ? 10 : rng.int(1, 10);
  att.oc = rng.chance(0.55) ? rng.int(1, 5) : rng.pick([0, 1, 20]);
  att.append = rng.bool(0.4);
  att.cs = rng.bool(0.8);
  att.gs = rng.bool(0.3);
  att.hp = rng.chance(0.5) ? 100 : rng.pick([0, 25, 50, 150, -10]);
  att.se = rng.chance(0.4) ? null : rng.bool();
  if (rng.chance(0.1)) delete att.se; // キー自体を消す（``=== undefined`` の経路）
  att.seN = rng.chance(0.5) ? rng.int(0, 30) : rng.pick([0, 99]);
  att.atkOv = rng.chance(0.15) ? rng.int(5000, 30000) : 0;

  S.mc.id = rng.chance(0.95) ? rng.pick(MC_IDS) : 99999;
  S.mc.lv = rng.int(1, 10);
  S.mc.used = [rng.bool(0.7), rng.bool(0.6), rng.bool(0.5)];

  const en = S.enemy;
  en.cls = rng.chance(0.6) ? rng.pick(CLS) : '';
  en.attr = rng.chance(0.5) ? rng.int(0, 4) : -1;
  const mode = rng.int(0, 3);
  en.aff = mode === 0 ? 'auto' : mode === 1 ? String(rng.pick([0.5, 1, 1.5, 2])) : mode === 2 ? rng.pick([0.5, 1, 2]) : 'auto';
  en.spdef = rng.chance(0.6) ? 0 : rng.pick([10, 50, 100, 120]);
  en.hp = rng.chance(0.75) ? rng.int(2000, 400000) : 0;
  en.n = rng.chance(0.6) ? 1 : rng.pick([2, 3, 6, 9]);

  const X = S.extra;
  const on = rng.chance(0.4);
  const neg = rng.chance(0.25); // 負数 → Math.max クランプ経路
  const sgn = () => (neg && rng.chance(0.5) ? -1 : 1);
  X.atk = on && rng.chance(0.4) ? sgn() * rng.int(10, 120) : 0;
  X.def = on && rng.chance(0.3) ? sgn() * rng.int(10, 120) : 0;
  X.b = on && rng.chance(0.4) ? sgn() * rng.int(20, 100) : 0;
  X.a = on && rng.chance(0.3) ? sgn() * rng.int(20, 100) : 0;
  X.q = on && rng.chance(0.3) ? sgn() * rng.int(20, 100) : 0;
  X.np = on && rng.chance(0.4) ? sgn() * rng.int(10, 100) : 0;
  X.pow = on && rng.chance(0.4) ? sgn() * rng.int(10, 150) : 0;
  X.crit = on && rng.chance(0.3) ? sgn() * rng.int(10, 50) : 0;
  X.flat = on && rng.chance(0.3) ? sgn() * rng.int(100, 1000) : 0;
  X.spd = on && rng.chance(0.25) ? sgn() * rng.int(10, 100) : 0; // 特攻（データ側に spd/spdef 効果は無い）
  X.ev = on && rng.chance(0.5) ? sgn() * rng.int(10, 50) : 0;
  if (rng.chance(0.1)) delete X.ev; // ``X.ev || 0`` の経路

  const c = rng.chance(0.7) ? CHAINS[idx % CHAINS.length] : rng.pick(CHAINS);
  S.chain = { cards: c.cards.slice(), crit: c.crit.slice(), ex: rng.chance(0.8) ? c.ex : !c.ex };
  if (rng.chance(0.15)) S.chain.crit = [rng.bool(), rng.bool(), rng.bool()];

  const items = FGOCalc.collect(D, S, byId, 1);
  if (items.length && rng.chance(0.6)) {
    const n = rng.int(1, Math.min(6, items.length));
    for (let k = 0; k < n; k++) S.ov[rng.pick(items).key] = rng.bool();
  }
  return S;
}

function payload(R) {
  if (!R) return null;
  return {
    kill: R.kill ? { np: R.kill.np === undefined ? null : R.kill.np, chain: R.kill.chain === undefined ? null : R.kill.chain } : null,
    npMulti: R.npMulti ? { n: R.npMulti.n, min: R.npMulti.min, avg: R.npMulti.avg, max: R.npMulti.max } : null,
    np: R.np ? { min: R.np.min, avg: R.np.avg, max: R.np.max, base: R.np.base, card: R.np.card, oc: R.np.oc, parts: R.np.parts } : null,
    rows: R.rows.map((r) => ({
      label: r.label,
      card: r.card === undefined ? null : r.card,
      crit: r.crit === undefined ? null : r.crit,
      b: r.b === undefined ? null : r.b,
      flat: r.flat === undefined ? null : r.flat,
      min: r.min, avg: r.avg, max: r.max,
    })),
    total: R.total,
    flags: { mighty: R.flags.mighty, bChain: R.flags.bChain, same: R.flags.same, firstB: R.flags.firstB },
    atk: R.atk, autoAtk: R.autoAtk, oc: R.oc, classAtk: R.classAtk, aff: R.aff, autoAff: R.autoAff, attr: R.attr, lv: R.lv,
    Tbase: R.Tbase, Tnp: R.Tnp,
    items: R.items.map((i) => ({
      key: i.key, grp: i.grp,
      val: i.val === undefined ? null : i.val,
      used: i.used, applicable: i.applicable,
      enabled: i.enabled === undefined ? null : i.enabled,
      on: i.on,
    })),
  };
}

const N_CASES = 72;
const cases = [];
const namedFound = [];
for (let i = 0; i < N_CASES; i++) {
  const rng = new Rng(0xc0ffee + i * 2654435761);
  let forced = null;
  if (i < ARCHETYPES.length) {
    const a = ARCHETYPES[i];
    const id = idOf(a.n);
    if (id) { forced = id; namedFound.push(a.n + ' — ' + a.why); }
  }
  const nullAtk = !forced && i % 12 === 11;
  const S = buildCase(i, rng, forced, nullAtk);
  const R = FGOCalc.compute(D, S, byId);
  cases.push({ i, label: forced ? byId[forced].n + ' [archetype]' : (nullAtk ? 'null-attacker' : 'random'), S, out: payload(R) });
}

// ---------- 決定論的な境界ケース（乱数では希な経路を確実に踏ませる） ----------
function edgeState(over) {
  const S = fresh();
  Object.assign(S, over.S || {});
  Object.assign(S.att, over.att || {});
  Object.assign(S.mc, over.mc || {});
  Object.assign(S.enemy, over.enemy || {});
  Object.assign(S.extra, over.extra || {});
  Object.assign(S.chain, over.chain || {});
  Object.assign(S.ov, over.ov || {});
  if (over.slots) S.slots = over.slots;
  return S;
}
const NULL_SLOT = () => ({ id: 0, ver: [0, 0, 0], used: [false, false, false], lv: [1, 1, 1] });
const soloSlots = (id) => [NULL_SLOT(), NULL_SLOT(), { id, ver: [-1, -1, -1], used: [false, false, false], lv: [10, 10, 10] }];

const EDGES = [
  {
    // b は非整数、flat は負数 → Math.floor（床）と int()（切り捨て）の差が出る
    label: 'edge: neg flat → Math.floor(床)',
    st: () =>
      edgeState({
        slots: soloSlots(idOf('マシュ・キリエライト')),
        atkSlot: 2,
        att: { lv: 1, fou: 0, ce: 0, npv: -1, nplv: 1, oc: 1, append: false, cs: false, gs: false, hp: 100, se: null, seN: 0, atkOv: 0 },
        mc: { id: 0, lv: 1, used: [false, false, false] },
        enemy: { cls: '', attr: -1, aff: 'auto', spdef: 50, hp: 4000, n: 1 },
        extra: { ev: 0, atk: 0, def: 0, b: 0, a: 0, q: 0, np: 0, pow: 0, crit: 0, flat: -500, spd: 0 },
        chain: { cards: ['A', 'B', 'Q'], crit: [false, false, false], ex: true },
      }),
  },
  {
    // 1 + T.pow < 0.001 と 1 + T.atk + T.def < 0 の両方（宝具＋通常＋Extra）
    label: 'edge: neg pow/atk → Math.max(0.001,…) / Math.max(0,…)',
    st: () =>
      edgeState({
        att: { lv: 1, fou: 0, ce: 0, npv: 0, nplv: 1, oc: 1, append: false, cs: false, gs: false, hp: 100, se: null, seN: 0, atkOv: 0 },
        mc: { id: 0, lv: 1, used: [false, false, false] },
        enemy: { cls: '', attr: -1, aff: '1.5', spdef: 0, hp: 5000, n: 2 },
        extra: { ev: -30, atk: -150, def: -20, b: -40, a: -40, q: -40, np: -100, pow: -150, crit: -50, flat: -777, spd: -100 },
        chain: { cards: ['NP', 'B', 'B'], crit: [false, false, false], ex: true },
      }),
  },
  {
    // lv=200（曲線長 120 でクランプ）, spdef=120（防御係数 0）, n=9（→6）, oc=20（→5）, npv=9（→末尾）, hp=150（→100）
    label: 'edge: clamps lv/spdef/n/oc/npv/hp',
    st: () =>
      edgeState({
        att: { lv: 200, fou: 2000, ce: 600, npv: 9, nplv: 10, oc: 20, append: true, cs: true, gs: true, hp: 150, se: true, seN: 99, atkOv: 0 },
        mc: { id: 1, lv: 10, used: [true, true, true] },
        enemy: { cls: '3', attr: 4, aff: 'auto', spdef: 120, hp: 120000, n: 9 },
        extra: { ev: 0, atk: 30, def: 0, b: 0, a: 0, q: 0, np: 20, pow: 10, crit: 0, flat: 300, spd: 20 },
        chain: { cards: ['NP', 'A', 'A'], crit: [true, true, false], ex: true },
      }),
  },
  {
    // エレシュキガルの未強化版（特攻なし）
    label: 'edge: 未強化版の宝具（特攻なし）',
    st: () =>
      edgeState({
        slots: soloSlots(idOf('エレシュキガル')),
        atkSlot: 2,
        att: { lv: 120, fou: 1000, ce: 0, npv: 0, nplv: 10, oc: 5, append: true, cs: true, gs: false, hp: 100, se: null, seN: 0, atkOv: 0 },
        mc: { id: 1, lv: 10, used: [true, true, false] },
        enemy: { cls: '', attr: 2, aff: 'auto', spdef: 0, hp: 200000, n: 1 },
        chain: { cards: ['NP', 'A', 'B'], crit: [false, false, false], ex: false },
      }),
  },
  {
    // 未強化版で npPre を OFF にする
    label: 'edge: 未強化版の宝具 + ov 上書き',
    st: () =>
      edgeState({
        slots: soloSlots(idOf('エレシュキガル')),
        atkSlot: 2,
        att: { lv: 120, fou: 1000, ce: 0, npv: 0, nplv: 10, oc: 5, append: false, cs: true, gs: false, hp: 100, se: true, seN: 0, atkOv: 25000 },
        mc: { id: 1, lv: 10, used: [false, true, false] },
        enemy: { cls: '1', attr: 0, aff: '2', spdef: 0, hp: 200000, n: 1 },
        chain: { cards: ['NP', 'B', 'B'], crit: [false, false, false], ex: true },
        ov: {},
      }),
  },
  {
    // count 型（mx=10）で seN=30 → mx クランプ
    label: 'edge: count NP seN=30 vs mx=10',
    st: () =>
      edgeState({
        slots: soloSlots(idOf('ロムルス=クィリヌス')),
        atkSlot: 2,
        att: { lv: 120, fou: 1000, ce: 0, npv: 0, nplv: 10, oc: 5, append: false, cs: true, gs: false, hp: 100, se: null, seN: 30, atkOv: 0 },
        mc: { id: 1, lv: 10, used: [false, true, false] },
        enemy: { cls: '7', attr: 1, aff: 'auto', spdef: 0, hp: 150000, n: 3 },
        chain: { cards: ['B', 'B', 'B'], crit: [true, false, false], ex: true },
      }),
  },
  {
    // 単独 boost と HP 依存宝具
    label: 'edge: boost + HpratioLow',
    st: () =>
      edgeState({
        slots: [
          { id: idOf('諸葛孔明〔エルメロイII世〕'), ver: [0, 0, 2], used: [true, true, true], lv: [10, 10, 10] },
          { id: idOf('オベロン'), ver: [2, 0, 1], used: [true, true, true], lv: [10, 10, 10] },
          { id: idOf('アン・ボニー&メアリー・リード'), ver: [0, 0, 0], used: [true, true, false], lv: [10, 10, 10] },
        ],
        atkSlot: 2,
        att: { lv: 120, fou: 1000, ce: 0, npv: 1, nplv: 10, oc: 3, append: true, cs: true, gs: true, hp: 40, se: null, seN: 0, atkOv: 0 },
        mc: { id: 1, lv: 10, used: [true, true, true] },
        enemy: { cls: '38', attr: 3, aff: 'auto', spdef: 30, hp: 250000, n: 2 },
        chain: { cards: ['NP', 'Q', 'Q'], crit: [false, true, false], ex: true },
      }),
  },
];
for (let j = 0; j < EDGES.length; j++) {
  const S = EDGES[j].st();
  // ov は collect の key を見てから入れる（上のケースで 1 件 OFF にする）
  const items = FGOCalc.collect(D, S, byId, 1);
  if (EDGES[j].label.includes('ov 上書き') && items.length) {
    const tgt = items.find((it) => it.grp === 'npPre' && it.on);
    if (tgt) S.ov[tgt.key] = false;
  }
  const R = FGOCalc.compute(D, S, byId);
  cases.push({ i: N_CASES + j, label: EDGES[j].label, S, out: payload(R) });
}
function checkCase(source, label, setup, predicate) {
  const S = JSON.parse(JSON.stringify(cases[source].S));
  setup(S);
  const R = FGOCalc.compute(D, S, byId);
  if (!predicate(R)) throw new Error('想定した分岐に到達できません: ' + label);
  cases.push({ i: cases.length, label, S, out: payload(R) });
}
for (const n of [-1, 0, 10, 11]) {
  checkCase(77, 'count lower/upper limit ' + n, (S) => {
    S.att.seN = n;
    S.enemy.hp = 90000;
    S.chain.cards[0] = 'NP';
  }, (R) => R.np.parts[0].seKind === 'count' && R.np.parts[0].se === (n < 1 ? 1 : 3));
}
checkCase(77, 'no mx, negative count', (S) => {
  S.slots[2].id = 3300200;
  S.att.seN = -1;
}, (R) => R.np.parts[0].seKind === 'count' && R.np.parts[0].max === 0 && R.np.parts[0].se === 1);
checkCase(75, 'automatic trait', (S) => {
  S.att.npv = 1;
}, (R) => R.np.parts[0].seAuto && R.np.parts[0].se === 1.5);
checkCase(76, 'manual trait + override', (S) => {
  S.att.npv = 1;
  S.ov = { 'n303200.1.0': false };
}, (R) => !R.np.parts[0].seAuto && R.np.parts[0].se === 1.5 &&
  R.items.some((i) => i.key === 'n303200.1.0' && !i.on));
checkCase(78, 'OC 1 to 3', (S) => {
  S.slots[0].ver[0] = 1;
  S.att.oc = 1;
}, (R) => R.Tbase.oc === 2 && R.oc === 3);
checkCase(78, 'two boosts', (S) => {
  S.slots[0] = JSON.parse(JSON.stringify(S.slots[1]));
  S.slots[0].lv[2] = 1;
}, (R) => R.items.filter((i) => i.on && i.e.k === 'boost').length === 2 && R.Tbase.boost === 1);

// 新規実装分は分岐を明示し、元の HTML から期待値を生成する。
function santaCase(id, label, setup, predicate) {
  const S = fresh();
  S.slots.forEach((slot, i) => {
    slot.id = i === 0 ? id : null;
    slot.ver = [0, 0, 0];
  });
  S.atkSlot = 0;
  Object.assign(S.att, { lv: byId[id].lm, fou: 0, cs: false });
  Object.assign(S.enemy, { cls: 2, attr: 0, hp: 35000 });
  S.chain.cards = ['NP', 'A', 'B'];
  setup(S);
  const R = FGOCalc.compute(D, S, byId);
  if (!R || !predicate(R)) throw new Error('想定した分岐に到達できません: ' + label);
  cases.push({ i: cases.length, label, S, out: payload(R) });
}
for (const se of [false, true]) {
  santaCase(306500, '488 混沌特攻 ' + se, (S) => {
    S.att.se = se;
    S.enemy.n = 3;
  }, (R) => R.np.parts[0].se === (se ? 1.5 : 1) && R.npMulti.min === 3 * R.np.min);
}
santaCase(306500, '488 全スキルと OC 加算', (S) => {
  S.slots[0].used = [true, true, true];
}, (R) => R.oc === 2 && R.items.some((i) => i.grp === 'npPre' && i.val === 150));
santaCase(306500, '488 OC 上限とアペンド', (S) => {
  Object.assign(S.att, { oc: 5, nplv: 5, append: true });
  S.enemy.cls = 11;
  S.slots[0].used[2] = true;
}, (R) => R.oc === 5 && R.np.parts[0].mult === 7.5 && R.items.some((i) => i.key === 'a306500.1' && i.on));
for (const oc of [1, 5]) {
  santaCase(506100, '489 非攻撃宝具と追撃 OC' + oc, (S) => {
    S.att.oc = oc;
    S.chain.crit[2] = true;
    S.slots[0].used = [true, true, true];
  }, (R) => !R.np && R.rows[0].min === 0 && R.rows[2].min > 0 &&
    R.items.some((i) => i.key === 'n506100.0.0' && i.val === (oc === 1 ? 300 : 500)));
}
santaCase(506100, '489 宝具 Lv4 の 3 種類の特攻', (S) => {
  S.att.nplv = 4;
  S.ov = { 'n506100.0.1': true, 'n506100.0.2': true, 'n506100.0.3': true };
}, (R) => R.items.filter((i) => i.on && i.e.k === 'pow' && i.val === 288).length === 3);
santaCase(306500, '488 に 489 の全体 Arts 支援', (S) => {
  S.slots[1].id = 506100;
  S.slots[1].used[0] = true;
}, (R) => R.Tbase.card[1] === 0.2 && R.Tbase.card[2] === 0.2);

const result = JSON.stringify({ n: cases.length, cases }, (key, value) => {
  if (typeof value === 'number' && !Number.isFinite(value)) throw new Error('Non-finite: ' + key);
  return value;
}, 1);
fs.writeFileSync(OUT, result + '\n', 'utf8');

const missing = ARCHETYPES.filter((a) => !idOf(a.n)).map((a) => a.n);
const negRows = (c) => c.out && [...c.out.rows.map((r) => r.min), c.out.total.min].some((v) => v < 0);
const zeroB = (c) => c.out && c.out.rows.some((r) => r.b === 0);
const powClamp = (c) => c.out && c.out.Tbase && 1 + c.out.Tbase.pow < 0.001;
const atkClamp = (c) => c.out && c.out.Tbase && 1 + c.out.Tbase.atk + c.out.Tbase.def <= 0;
const stats = {
  cases: cases.length,
  nullResults: cases.filter((c) => !c.out).length,
  withNp: cases.filter((c) => c.out && c.out.np).length,
  npNoDmg: cases.filter((c) => c.out && c.out.rows.some((r) => r.label === '宝具(攻撃なし)')).length,
  mighty: cases.filter((c) => c.out && c.out.flags.mighty).length,
  bChain: cases.filter((c) => c.out && c.out.flags.bChain).length,
  same: cases.filter((c) => c.out && c.out.flags.same).length,
  critRows: cases.filter((c) => c.out && c.out.rows.some((r) => r.crit === true)).length,
  extraAttack: cases.filter((c) => c.out && c.out.rows.some((r) => r.label === 'Extra')).length,
  npMulti: cases.filter((c) => c.out && c.out.npMulti).length,
  killCases: cases.filter((c) => c.out && c.out.kill).length,
  ovCases: cases.filter((c) => Object.keys(c.S.ov).length > 0).length,
  atkOvCases: cases.filter((c) => c.S.att.atkOv > 0).length,
  negativeFloor: cases.filter(negRows).length,
  zeroB: cases.filter(zeroB).length,
  powClamp: cases.filter(powClamp).length,
  atkClamp: cases.filter(atkClamp).length,
  numericAff: cases.filter((c) => c.S.enemy.aff !== 'auto').length,
  attrCases: cases.filter((c) => c.S.enemy.attr >= 0).length,
  boostCases: cases.filter((c) => c.out && c.out.Tnp && c.out.Tnp.boost > 0).length,
  ocBump: cases.filter((c) => c.out && c.out.oc > (c.S.att.oc || 1)).length,
  seKindHp: cases.filter((c) => c.out && c.out.np && c.out.np.parts.some((p) => p.seKind === 'hp')).length,
  seKindCount: cases.filter((c) => c.out && c.out.np && c.out.np.parts.some((p) => p.seKind === 'count')).length,
  seKindToggle: cases.filter((c) => c.out && c.out.np && c.out.np.parts.some((p) => p.seKind === 'toggle')).length,
  multiDmgBlock: cases.filter((c) => c.out && c.out.np && c.out.np.parts.length > 1).length,
  npPost: cases.filter((c) => c.out && c.out.items.some((i) => i.grp === 'npPost')).length,
  archetypesUsed: namedFound,
  archetypesMissing: missing,
  outFile: OUT,
};
console.log(JSON.stringify(stats));
