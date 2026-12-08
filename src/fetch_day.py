# -*- coding: utf-8 -*-
"""抓取指定交易日的涨停/炸板池 + 近90日K线，输出 build_pb.js 所需的 data_day.json"""
import json, urllib.request, time, sys, os, shutil, random
from collections import Counter
from concurrent.futures import ThreadPoolExecutor, as_completed

DATE = sys.argv[1] if len(sys.argv) > 1 else '2026-12-03'
D = DATE.replace('-', '')
UT = '7eea3edcaed734bea9cbfc24409ed989'
UA = 'Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36'
WD = ['周一', '周二', '周三', '周四', '周五', '周六', '周日']

def get(url, tries=3, timeout=20):
    for i in range(tries):
        try:
            req = urllib.request.Request(url, headers={'User-Agent': UA, 'Referer': 'https://quote.eastmoney.com/'})
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return json.loads(r.read().decode('utf-8'))
        except Exception as e:
            if i == tries - 1:
                raise
            time.sleep(0.8 * (i + 1))

def pool(name, sort='fbt:asc'):
    url = (f'https://push2ex.eastmoney.com/{name}?ut={UT}&dpt=wz.ztzt'
           f'&Pageindex=0&pagesize=400&sort={sort}&date={D}')
    j = get(url)
    d = j.get('data') or {}
    return d.get('pool') or [], d.get('tc', 0), d.get('qdate')

def hm(v):
    """92500 -> 09:25, 140533 -> 14:05"""
    v = int(v or 0)
    h, rem = divmod(v, 10000)
    m = rem // 100
    return '%02d:%02d' % (h, m)

def seg(fbt):
    if fbt <= '10:30':
        return '早盘'
    if fbt <= '14:00':
        return '午间'
    return '尾盘'

def grade(fbt, zbc, ratio):
    if zbc >= 3 or ratio < 0.2:
        return '弱'
    if fbt <= '09:35' and zbc == 0 and ratio >= 1:
        return '强'
    return '中'

def conv_zt(r):
    p = r['p'] / 1000.0
    fund = r['fund'] / 1e8
    ltsz = r['ltsz'] / 1e8
    ratio = round(fund / ltsz * 100, 2) if ltsz else 0
    fbt = hm(r.get('fbt')); lbt = hm(r.get('lbt'))
    tj = r.get('zttj') or {}
    return {
        'c': r['c'], 'n': r['n'], 'lbc': r.get('lbc', 1),
        'zdp': round(r['zdp'], 2), 'p': round(p, 2),
        'fbt': fbt, 'fseg': seg(fbt), 'lbt': lbt,
        'zbc': r.get('zbc', 0), 'fund': round(fund, 2), 'ratio': ratio,
        'hs': round(r.get('hs', 0), 2), 'amt': round(r['amount'] / 1e8, 2),
        'ltsz': round(ltsz, 1), 'tshare': round(r['tshare'] / 1e8, 1),
        'hy': r.get('hybk', ''), 'ztdays': tj.get('days', 0), 'ztct': tj.get('ct', 0),
        'grade': grade(fbt, r.get('zbc', 0), ratio),
    }

def conv_zb(r):
    p = r['p'] / 1000.0
    ztp = (r.get('ztp') or 0) / 1000.0
    fall = round((p / ztp - 1) * 100, 2) if ztp else 0
    fbt = hm(r.get('fbt'))
    tj = r.get('zttj') or {}
    return {
        'c': r['c'], 'n': r['n'], 'zdp': round(r['zdp'], 2), 'p': round(p, 2),
        'ztp': round(ztp, 2), 'fall': fall, 'fbt': fbt, 'fseg': seg(fbt),
        'zbc': r.get('zbc', 0), 'hs': round(r.get('hs', 0), 2),
        'zf': round(r.get('zf', 0), 2), 'amt': round(r['amount'] / 1e8, 2),
        'ltsz': round(r['ltsz'] / 1e8, 1), 'hy': r.get('hybk', ''),
        'ztdays': tj.get('days', 0), 'ztct': tj.get('ct', 0),
    }

print('=== 抓池', DATE, '===')
zt_raw, zt_tc, qd1 = pool('getTopicZTPool')
time.sleep(0.3)
zb_raw, zb_tc, qd2 = pool('getTopicZBPool')
time.sleep(0.3)
# 跌停池：必须用 fund:asc，fbt:asc 对跌停股无效（无首封时间字段），会返回空数组
dt_raw, dt_tc, qd3 = pool('getTopicDTPool', sort='fund:asc')
print('涨停 tc=%d 拿到=%d | 炸板 tc=%d 拿到=%d | 跌停 tc=%d 拿到=%d | qdate=%s/%s/%s' % (
    zt_tc, len(zt_raw), zb_tc, len(zb_raw), dt_tc, len(dt_raw), qd1, qd2, qd3))
if len(dt_raw) != dt_tc:
    print('!! 跌停数量与 tc 不一致（%d vs %d），跌停数将标记为未采集' % (len(dt_raw), dt_tc))
    dt_raw = None
if str(qd1) != D:
    # 非交易日（周末/节假日）或当日数据尚未生成：接口回的是上一交易日的日期。
    # 这种情况不是错误，跳过本轮即可——否则定时任务每个假期都报红一次。
    print('!! 返回日期 %s 与请求 %s 不符：非交易日或数据未出，本轮跳过' % (qd1, D))
    sys.exit(0)
if not zt_raw:
    print('!! 涨停池为空，本轮跳过（不生成残缺页面）')
    sys.exit(0)
if len(zt_raw) != zt_tc:
    print('!! 涨停数量与 tc 不一致，中止'); sys.exit(1)

zt = [conv_zt(r) for r in zt_raw]
zb = [conv_zb(r) for r in zb_raw]
zt.sort(key=lambda x: (x['fbt'], x['c']))
zb.sort(key=lambda x: (x['fbt'], x['c']))

# 派生
lc = Counter(r['lbc'] for r in zt)
ladder = sorted(lc.items(), key=lambda x: -x[0])
hyz = Counter(r['hy'] for r in zt).most_common(10)
hyb = Counter(r['hy'] for r in zb).most_common(8)
top_fund = max(zt, key=lambda r: r['fund'])
top_lb = sorted(zt, key=lambda r: (-r['lbc'], -r['fund']))[0]

day = {
    'date': DATE,
    'weekday': WD[__import__('datetime').date(int(DATE[:4]), int(DATE[5:7]), int(DATE[8:10])).weekday()],
    'ts': time.strftime('%H:%M'),
    'zt': zt, 'zb': zb,
    'ladder': [[k, v] for k, v in ladder],
    'hyzt': [[k, v] for k, v in hyz],
    'hyzb': [[k, v] for k, v in hyb],
    'topFund': top_fund, 'topLb': top_lb,
    'dt': (len(dt_raw) if dt_raw is not None else None),
    'dtList': ([{'c': r['c'], 'n': r['n'], 'zdp': round(r['zdp'], 2)} for r in dt_raw]
               if dt_raw is not None else None),
}
print('连板梯队', day['ladder'])
print('涨停行业', day['hyzt'][:5])
print('强弱', Counter(r['grade'] for r in zt))

# ---- K 线（增量：入库只抓一次，之后每天只补最后一根）----
# 以脚本自身位置推项目根，本地与 CI（$GITHUB_WORKSPACE）都成立。
# 早先写死 ~/.workbuddy/paibian，在 runner 上路径不存在会直接崩。
BASE = os.environ.get('PB_ROOT') or os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CACHE = os.environ.get('PB_CACHE') or os.path.join(BASE, 'cache', 'klcache.json')
PENDING = os.path.join(BASE, 'cache', 'pending.json')
FORCE = os.environ.get('PB_FORCE') == '1'
# 单轮补抓上限：断更后大量首入库会触发限流，故失败票入队、每天只补一小批，
# 分几天摊平，避免「一次抓 120 只 lmt=90」这种必然被封的重请求。
BACKFILL_MAX = int(os.environ.get('PB_BACKFILL', '20'))
WORKERS = int(os.environ.get('PB_WORKERS', '1'))
PENDING_TRIES = 3

codes = list(dict.fromkeys([r['c'] for r in zt + zb]))

pending = {}
if os.path.exists(PENDING):
    try:
        pending = {k: int(v) for k, v in json.load(open(PENDING)).items()}
    except Exception as e:
        print('!! 待补队列读取失败，按空处理:', e)
        pending = {}

_extra = [c for c in pending if c not in codes][:BACKFILL_MAX]
if _extra:
    codes = codes + _extra
    print('待补队列：本轮补 %d 只（队列共 %d 只，上限 %d/轮）' % (len(_extra), len(pending), BACKFILL_MAX))

cache = {'k': {}, 'seen': {}}
if os.path.exists(CACHE):
    try:
        cache = json.load(open(CACHE))
        cache.setdefault('k', {}); cache.setdefault('seen', {})
    except Exception as e:
        print('!! 缓存读取失败，按空缓存处理:', e)
        cache = {'k': {}, 'seen': {}}

def secid(c):
    return ('1.' if c[0] == '6' else '0.') + c

KLINE_BASE = os.environ.get('PB_KLINE_BASE', 'https://push2his.eastmoney.com/api/qt/stock/kline/get')

def kline(c, lmt):
    url = (f'{KLINE_BASE}'
           f'?secid={secid(c)}&fields1=f1,f2,f3,f4,f5,f6'
           f'&fields2=f51,f52,f53,f54,f55,f56,f57,f59,f61&klt=101&fqt=1&lmt={lmt}&end=20500101')
    for i in range(2):
        try:
            d = get(url, tries=1, timeout=8)
            dd = d.get('data')
            if not dd or not dd.get('klines'):
                return c, None
            out = []
            for line in dd['klines']:
                p = line.split(',')
                out.append([p[0], float(p[1]), float(p[2]), float(p[3]), float(p[4]),
                            int(float(p[5])), float(p[7]), float(p[8])])
            return c, out
        except Exception:
            if i == 1:
                return c, None
            time.sleep(0.6)

# 分派：缓存有且已含今日 → 跳过；缓存有但缺今日 → 按缺口天数取（最少 2 根）；
# 缓存没有 → 取 90 根。断更多日后仍用固定 2 根会在 K 线图上留洞，故按自然日差补足。
from datetime import date as _date
def gap_lmt(last):
    try:
        d0 = _date.fromisoformat(last); d1 = _date.fromisoformat(DATE)
    except Exception:
        return 90
    return max(2, min(90, (d1 - d0).days + 2))

jobs = []
for c in codes:
    old = cache['k'].get(c)
    if old and old[-1][0] == DATE and not FORCE:
        continue
    jobs.append((c, gap_lmt(old[-1][0]) if old else 90))
n_new = sum(1 for _, l in jobs if l == 90)
print('=== 抓K线：榜单 %d 只 | 需请求 %d 只（首次入库 %d / 补当日 %d）| 缓存累计 %d 只 ===' % (
    len(codes), len(jobs), n_new, len(jobs) - n_new, len(cache['k'])))

# 前置探测：用当天涨停的第一只票试一次。不通就整段跳过，
# 避免 100+ 只票各等 8 秒超时、把自动任务拖死。
if jobs:
    _pc, _pv = kline(zt[0]['c'], 2)
    if not _pv:
        print('!! K线接口探测失败（限流或故障），本次跳过全部 K 线抓取，沿用缓存')
        jobs = []
    else:
        print('K线接口探测正常')

def task(job):
    c, lmt = job
    # 首次入库（90 根）是重请求，也是触发封禁的元凶；间隔拉到 1.2–2.0s，
    # 配合并发 1，整体约 0.7 req/s。日常增量（2 根）仍走快节奏，不受影响。
    time.sleep(random.uniform(1.20, 2.00) if lmt >= 60 else random.uniform(0.20, 0.40))
    return c, kline(c, lmt)[1], lmt

res, fail = {}, []
with ThreadPoolExecutor(max_workers=WORKERS) as ex:
    futs = {ex.submit(task, j): j for j in jobs}
    for f in as_completed(futs):
        c, v, lmt = f.result()
        if v: res[c] = (v, lmt)
        else: fail.append(c)
        # 前 8 只全失败 → 判定接口被限流/故障，立刻停手改用缓存，避免长时间空转
        if len(fail) >= 8 and not res:
            for x in futs: x.cancel()
            print('!! 连续 %d 只失败，判定K线接口不可用，停止抓取、改用缓存' % len(fail))
            break

# 复权检测：前复权价在除权日会整体下移，若与缓存重叠日价格不一致，必须全量重抓
need_full = []
for c, (arr, lmt) in res.items():
    old = cache['k'].get(c)
    if not old or lmt == 90: continue   # 全量重抓无需比对；仅增量才校验复权基准
    oldmap = {r[0]: r[2] for r in old}
    for r in arr:
        if r[0] in oldmap and oldmap[r[0]]:
            if abs(oldmap[r[0]] - r[2]) > max(0.02, r[2] * 0.005):
                need_full.append(c); break

if need_full:
    print('!! 检测到复权调整（与缓存重叠日价格不符），全量重抓 %d 只: %s' % (len(need_full), need_full[:8]))
    def task_full(c):
        time.sleep(0.15)
        return c, kline(c, 90)[1]
    with ThreadPoolExecutor(max_workers=WORKERS) as ex:
        for c, v in ex.map(task_full, need_full):
            if v: res[c] = (v, 90)
            else: fail.append(c)

if fail:
    print('!! K线抓取失败 %d 只: %s' % (len(fail), fail[:12]))

# 待补队列：失败入队累加次数，成功出队；连续失败达上限的移出（多半退市或长期停牌）
for c in fail:
    pending[c] = pending.get(c, 0) + 1
for c in res:
    pending.pop(c, None)
_expired = [c for c, n in pending.items() if n >= PENDING_TRIES]
for c in _expired:
    pending.pop(c, None)
os.makedirs(os.path.dirname(PENDING), exist_ok=True)
json.dump(pending, open(PENDING, 'w'), ensure_ascii=False, separators=(',', ':'))
print('待补队列：剩 %d 只%s' % (
    len(pending),
    ('（本轮放弃 %d 只，已连续失败 %d 次）' % (len(_expired), PENDING_TRIES)) if _expired else ''))

# 合并进缓存
for c, (arr, _) in res.items():
    m = {r[0]: r for r in (cache['k'].get(c) or [])}
    for r in arr: m[r[0]] = r
    cache['k'][c] = [m[k] for k in sorted(m)][-90:]
    cache['seen'][c] = DATE

# 清理：只保留最近 KEEP_RUNS 个抓取日内上榜过的票。
# 按抓取日而非自然日计，库的大小才可预期（每轮约新增 25-35 只）。
KEEP_RUNS = 10
runs = cache.get('runs') or []
if DATE not in runs: runs.append(DATE)
runs = sorted(set(runs))[-KEEP_RUNS:]
cache['runs'] = runs
keepd = set(runs)
cut = [c for c in list(cache['k']) if cache['seen'].get(c) not in keepd]
for c in cut:
    del cache['k'][c]; cache['seen'].pop(c, None)
if cut: print('清理 %d 只超期票（保留最近 %d 个抓取日），缓存剩 %d 只' % (len(cut), len(runs), len(cache['k'])))

os.makedirs(os.path.dirname(CACHE), exist_ok=True)
json.dump(cache, open(CACHE, 'w'), ensure_ascii=False, separators=(',', ':'))
print('缓存已写 %s（%.0f KB，%d 只）' % (CACHE, os.path.getsize(CACHE) / 1024, len(cache['k'])))

# 对齐：以「末日等于目标日期」的最长票为基准轴
ser = cache['k']
cand = [v for v in ser.values() if v and v[-1][0] == DATE]
if cand:
    base = max(cand, key=len)
elif ser:
    base = max([v for v in ser.values() if v], key=len)
    print('!! 无任何票的末根为 %s，基准末根为 %s，继续构建（当日K线将缺失）' % (DATE, base[-1][0]))
else:
    print('!! K线缓存为空，中止'); sys.exit(1)

dates = [r[0] for r in base]
print('基准区间', dates[0], '→', dates[-1], '共', len(dates), '（末日应为', DATE, '）')

idx = {d: i for i, d in enumerate(dates)}
series = {}
for c, v in ser.items():
    if not v:
        series[c] = None; continue
    arr = [None] * len(dates)
    for row in v:
        i = idx.get(row[0])
        if i is not None:
            arr[i] = row[1:]
    series[c] = arr
miss = sum(1 for c, v in series.items() if c in codes and v and v[-1] is None)
print('K线库 %d 只（当日榜单覆盖 %d/%d），末根缺失 %d 只' % (
    len(series), sum(1 for c in codes if c in series), len(codes), miss))

# ---- 写盘 ----
OUT = os.environ.get('PB_DATA') or os.path.join(BASE, 'out', 'data_day.json')
os.makedirs(os.path.dirname(OUT), exist_ok=True)
if os.path.exists(OUT):
    shutil.copy(OUT, os.path.join(os.path.dirname(OUT), 'data_day_prev.json'))
json.dump({'day': day, 'kl': {'dates': dates, 'series': series}},
          open(OUT, 'w'), ensure_ascii=False)
sz = os.path.getsize(OUT)
print('写出 %s %.1f KB | 涨停 %d 炸板 %d 跌停 %s | 炸板率 %.1f%%' % (
    OUT, sz / 1024, len(zt), len(zb), ('未采集' if dt_raw is None else len(dt_raw)),
    len(zb) / (len(zt) + len(zb)) * 100))
