const fs = require('fs');
const crypto = require('crypto');
const path = require('path');

// 以脚本自身位置推项目根，本地与 CI（$GITHUB_WORKSPACE）都成立。
// 早先写死 ~/.workbuddy/paibian，在 runner 上路径不存在会直接崩。
const BASE = process.env.PB_ROOT || path.resolve(__dirname, '..');
const OUT = process.env.PB_OUT || path.join(BASE, 'site');
const SRC = process.env.PB_SRC || path.join(BASE, 'out', 'data_day.json');
const TPL = path.join(BASE, 'src', 'app.tpl.html');

/* 内容密钥：优先 env（CI 用 Secret），其次本地文件。密钥绝不进仓库。 */
const KFILE = process.env.PB_KEYFILE || path.join(BASE, 'cache', 'pb_k.txt');

/* 用户表：优先 env（CI 用 Secret），其次本地 cache/users.json。
   明文密码进公开仓库 = 加密失效，故本地文件必须被 .gitignore 排除。
   注意：一旦 cache/keyring.json 存在，构建直接复用它，用户表只在「首次生成」或「轮换密码」时才需要。 */
let USERS = null;
if (process.env.PB_USERS) {
  try { USERS = JSON.parse(process.env.PB_USERS); }
  catch (e) { console.error('PB_USERS 不是合法 JSON'); process.exit(1); }
} else {
  const UF = path.join(BASE, 'cache', 'users.json');
  if (fs.existsSync(UF)) USERS = JSON.parse(fs.readFileSync(UF, 'utf8'));
}
if (USERS && !Object.keys(USERS).length) { console.error('用户表为空'); process.exit(1); }

/* ---------- 清理白名单 ---------- */
const KEEP = new Set(['index.html', 'd', 'k']);
fs.mkdirSync(OUT, { recursive: true });
for (const f of fs.readdirSync(OUT)) {
  if (!KEEP.has(f)) { fs.rmSync(OUT + '/' + f, { recursive: true, force: true }); console.log('清理残留:', f); }
}

/* ---------- 读原始数据 ----------
   没有 data_day.json 时（例如只改了页面样式、不想重新抓数），
   跳过全部写盘工序，只重建 index.html；d/ 与 k/ 保持仓库里的原样。
   派生指标在空数组上会算出 NaN，但既然不写盘，就不会污染任何文件。 */
const HAS_DATA = fs.existsSync(SRC);
if (!HAS_DATA) console.log('未找到 ' + SRC + '：跳过数据工序，仅重建 index.html');
const RAW = HAS_DATA ? JSON.parse(fs.readFileSync(SRC, 'utf8')) : { day: { zt: [], zb: [] }, kl: { dates: [], series: {} } };
const day = RAW.day, kl = RAW.kl;

const MIN = s => { const [h, m] = (s || '00:00').split(':').map(Number); return h * 60 + m; };
const HM = m => String(Math.floor(m / 60)).padStart(2, '0') + ':' + String(Math.round(m % 60)).padStart(2, '0');

/* ---------- 派生指标 ---------- */
const zt = day.zt, zb = day.zb;
const zbr = +(zb.length / (zt.length + zb.length) * 100).toFixed(1);
const maxLb = Math.max(...zt.map(r => r.lbc));
const amt = +zt.reduce((s, r) => s + (r.amt || 0), 0).toFixed(1);
const avgSeal = HM(zt.reduce((s, r) => s + MIN(r.fbt), 0) / zt.length);
const avgSealDays = +(zt.reduce((s, r) => s + (r.ztdays || 1), 0) / zt.length).toFixed(1);

/* ---------- 异常标记 ---------- */
const alerts = [];
for (const r of zt) {
  if (r.lbc >= 3 && (r.zbc >= 3 || r.ratio < 0.2)) {
    alerts.push({ lv: 2, tag: '烂板', n: r.n, t: `${r.lbc} 板，但炸板 ${r.zbc} 次、封单占流通仅 ${r.ratio}%、余额 ${r.fund} 亿` });
  } else if (r.fbt >= '14:30' && r.lbc >= 2) {
    alerts.push({ lv: 1, tag: '尾盘', n: r.n, t: `${r.lbc} 板，${r.fbt} 才封板，封单 ${r.fund} 亿` });
  }
}
for (const r of zb.filter(x => x.fall <= -8)) {
  alerts.push({ lv: 2, tag: '炸板', n: r.n, t: `触板后回落，收 ${r.zdp}%，距涨停 ${r.fall}%，振幅 ${r.zf}%` });
}
// 断层：最高板与首板之间若有整层空缺，接力链条断裂
const levels = new Set(zt.map(r => r.lbc));
const gaps = [];
for (let i = maxLb - 1; i >= 2; i--) if (!levels.has(i)) gaps.push(i);
if (maxLb >= 4 && gaps.length) {
  alerts.push({ lv: 1, tag: '断层', n: '梯队', t: `最高 ${maxLb} 板，${gaps.map(i => i + ' 板').join('、')}空缺，中位接力断档` });
}
const firstN = zt.filter(r => r.lbc === 1).length;
if (firstN / zt.length > 0.9) alerts.push({ lv: 1, tag: '结构', n: '首板', t: `首板占 ${(firstN / zt.length * 100).toFixed(0)}%，连板稀少，缺乏高度` });
if (zb.length === 0) alerts.push({ lv: 0, tag: '一致', n: '炸板', t: '全天零炸板，封板意愿强' });
if (maxLb <= 2) alerts.push({ lv: 1, tag: '高度', n: '连板', t: `最高仅 ${maxLb} 板，市场缺乏龙头` });
alerts.sort((a, b) => b.lv - a.lv);

/* ---------- 组装 ---------- */
const sum = {
  date: day.date, weekday: day.weekday, ts: day.ts,
  zt, zb,
  ladder: day.ladder,
  hyzt: day.hyzt,
  alerts: alerts.slice(0, 8),
  amt, avgSeal,
  // 跌停：undefined/null 表示当日未采集，前端显示「—」而非 0
  dt: (typeof day.dt === 'number' ? day.dt : null)
};
const summary = {
  d: day.date, wd: day.weekday, zt: zt.length, zb: zb.length,
  zbr, max: maxLb, amt, avg: avgSealDays
};

/* ---------- 加密 ---------- */
function gcmEnc(key, buf) {
  const iv = crypto.randomBytes(12);
  const c = crypto.createCipheriv('aes-256-gcm', key, iv);
  const ct = Buffer.concat([c.update(buf), c.final()]);
  return { iv: iv.toString('base64'), ct: ct.toString('base64'), tag: c.getAuthTag().toString('base64') };
}
function writeEnc(path, obj, K) {
  fs.mkdirSync(require('path').dirname(path), { recursive: true });
  fs.writeFileSync(path, JSON.stringify(gcmEnc(K, Buffer.from(JSON.stringify(obj), 'utf8'))));
  console.log(path.replace(OUT, ''), (fs.statSync(path).size / 1024).toFixed(1) + 'KB');
}


/* K 线按票分片：k/s/<code>.json = {d:[日期...], r:[行...]}。
   以前是整包 k/klines.json（235 只 × 90 根 ≈ 1.15MB 密文），
   github.io 在国内约 90KB/s，首次点击要等 10–30 秒，页面又没有加载反馈，
   用户体感就是「点了没反应」。分片后单票约 6KB。 */
function writeKl(klx) {
  const dates = klx.dates || [], series = klx.series || {};
  const dir = OUT + '/k/s';
  fs.rmSync(dir, { recursive: true, force: true });
  fs.mkdirSync(dir, { recursive: true });
  let n = 0, bytes = 0;
  for (const [code, rows] of Object.entries(series)) {
    if (!rows || !rows.length) continue;
    const f = dir + '/' + code + '.json';
    fs.writeFileSync(f, JSON.stringify(gcmEnc(K, Buffer.from(JSON.stringify({ d: dates, r: rows }), 'utf8'))));
    bytes += fs.statSync(f).size; n++;
  }
  fs.rmSync(OUT + '/k/klines.json', { force: true });
  console.log('K线分片', n, '只 ×', dates.length, '根，单片均',
              n ? (bytes / n / 1024).toFixed(1) + 'KB' : '-', '（旧整包约 1.1MB）');
}

/* 内容密钥：一旦生成必须复用，否则旧档解不开 */
let K;
if (process.env.PB_KEY_B64) {
  K = Buffer.from(process.env.PB_KEY_B64.trim(), 'base64');
  console.log('使用环境变量内容密钥');
} else if (fs.existsSync(KFILE)) {
  K = Buffer.from(fs.readFileSync(KFILE, 'utf8').trim(), 'base64');
  console.log('复用内容密钥');
} else {
  K = crypto.randomBytes(32);
  fs.mkdirSync(path.dirname(KFILE), { recursive: true });
  fs.writeFileSync(KFILE, K.toString('base64'));
  console.log('新建内容密钥');
}
/* ---------- keyring ----------
   keyring 公开是安全的：它只是「用各人密码 PBKDF2 派生的 KEK 包住内容密钥」，
   没有密码解不开。落成 cache/keyring.json 入库有两个好处：
   1) 每日构建不再依赖 PB_USERS Secret，少一个失败点；
   2) salt 稳定，index.html 不会每天因随机 salt 而变动。
   轮换密码：改 cache/users.json → 删 cache/keyring.json → 跑一次构建 → 提交新 keyring。 */
const ITER = 600000;   // 必须与 app.tpl.html 的 deriveKek 一致
const KRING = process.env.PB_KEYRING || path.join(BASE, 'cache', 'keyring.json');
let keyring;
if (fs.existsSync(KRING)) {
  keyring = JSON.parse(fs.readFileSync(KRING, 'utf8'));
  console.log('复用 keyring（%d 个账号，salt 不重建）', Object.keys(keyring).length);
  if (USERS) {
    const miss = Object.keys(USERS).filter(u => !keyring[u]);
    if (miss.length) { console.error('keyring 缺少账号：' + miss.join(',') + '（删掉 keyring 可重建）'); process.exit(1); }
  }
} else {
  if (!USERS) { console.error('首次生成 keyring 需要用户表：设 PB_USERS 或提供 cache/users.json'); process.exit(1); }
  keyring = {};
  for (const [u, pw] of Object.entries(USERS)) {
    const salt = crypto.randomBytes(16);
    const kek = crypto.pbkdf2Sync(Buffer.from(pw, 'utf8'), salt, ITER, 32, 'sha256');
    const w = gcmEnc(kek, K);
    keyring[u] = { salt: salt.toString('base64'), iv: w.iv, ct: w.ct, tag: w.tag };
  }
  fs.mkdirSync(path.dirname(KRING), { recursive: true });
  fs.writeFileSync(KRING, JSON.stringify(keyring, null, 1));
  console.log('新建 keyring →', KRING, '（迭代', ITER, '）');
}

if (HAS_DATA) {
writeEnc(OUT + '/d/full/' + day.date + '.json', { sum }, K);
writeKl(kl);

/* 索引：追加/替换当日，保留历史交易日 */
fs.mkdirSync(OUT + '/d', { recursive: true });
const IDX = OUT + '/d/index.json';
let arr = [];
if (fs.existsSync(IDX)) {
  try { arr = JSON.parse(fs.readFileSync(IDX, 'utf8')); } catch (e) { arr = []; }
  if (!Array.isArray(arr)) arr = [];
}
const had = arr.some(x => x.d === summary.d);
arr = arr.filter(x => x.d !== summary.d);
arr.push(summary);
arr.sort((a, b) => a.d < b.d ? -1 : 1);
fs.writeFileSync(IDX, JSON.stringify(arr));
console.log('d/index.json', had ? '覆盖当日' : '新增当日', '共', arr.length, '个交易日:', arr.map(x => x.d).join(' '));
} else {
  /* 无当日数据，但存在 K 线投影（补抓产物）：只重写 k/s/ 分片，不动 d/ 与 index.json。
     场景：东财封禁期间用腾讯补了 K 线，盘面数据没变，只需把 K 线库重新加密发出。 */
  const KLONLY = path.join(BASE, 'out', 'kl_only.json');
  if (fs.existsSync(KLONLY)) {
    const kl2 = JSON.parse(fs.readFileSync(KLONLY, 'utf8'));
    writeKl(kl2);
    console.log('仅更新 K 线库：', Object.keys(kl2.series || {}).length, '只票，',
                (kl2.dates || []).length, '根，', (kl2.dates || []).slice(-1)[0]);
  }
}
/* ---- 数据工序结束 ---- */

const tpl = fs.readFileSync(TPL, 'utf8');
fs.writeFileSync(OUT + '/index.html', tpl.replace('"__KEYRING_JSON__"', JSON.stringify(keyring)));
console.log('index.html', (fs.statSync(OUT + '/index.html').size / 1024).toFixed(1) + 'KB');
console.log('账号:', Object.keys(keyring).join(' / '));
