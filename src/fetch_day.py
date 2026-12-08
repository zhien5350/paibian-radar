# -*- coding: utf-8 -*-
"""抓取指定交易日的涨停/炸板池 + 近90日K线，输出 build_pb.js 所需的 data_day.json

数据源（2026-12-08 起默认走同花顺，东财退为兜底）：
  同花顺：涨停池、跌停池、连板梯队、K线   —— 免费、无需 cookie、支持历史日期
  东财  ：炸板池（同花顺无此接口，已穷举确认）、行业标签与总市值（push2 域，未封）
          K线（push2his 域，历史上多次按 IP 封禁，仅在 PB_KLINE=em 时启用）

开关：
  PB_SRC=ths|em        榜单源，默认 ths
  PB_KLINE=ths|em      K线源，默认 ths
"""
import json, urllib.request, time, sys, os, shutil, random, re
from collections import Counter
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import date as _date

DATE = sys.argv[1] if len(sys.argv) > 1 else '2026-12-03'
D = DATE.replace('-', '')
UT = '7eea3edcaed734bea9cbfc24409ed989'
UA = 'Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36'
WD = ['周一', '周二', '周三', '周四', '周五', '周六', '周日']

SRC = os.environ.get('PB_SRC', 'ths').lower()          # ths=同花顺主源 / em=东财旧路径
KLSRC = os.environ.get('PB_KLINE', 'ths').lower()      # ths / em
# 北京时间的「今天」——runner 的 TZ 是 UTC，不能用 time.localtime
TODAY = time.strftime('%Y-%m-%d', time.gmtime(time.time() + 8 * 3600))


def get(url, tries=3, timeout=20, ref='https://quote.eastmoney.com/'):
    for i in range(tries):
        try:
            req = urllib.request.Request(url, headers={'User-Agent': UA, 'Referer': ref})
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return json.loads(r.read().decode('utf-8'))
        except Exception:
            if i == tries - 1:
                raise
            time.sleep(0.8 * (i + 1))


# ============================ 东财（兜底 / 炸板 / 行业标签） ============================

def pool(name, sort='fbt:asc', tries=3):
    url = (f'https://push2ex.eastmoney.com/{name}?ut={UT}&dpt=wz.ztzt'
           f'&Pageindex=0&pagesize=400&sort={sort}&date={D}')
    j = get(url, tries=tries)
    d = j.get('data') or {}
    return d.get('pool') or [], d.get('tc', 0), d.get('qdate')


def secid(c):
    if c[0] in '48' or c[:2] == '92':
        return '0.' + c          # 北交所
    return ('1.' if c[0] == '6' else '0.') + c


def em_hy_map():
    """行业标签。东财 push2ex 的涨停池带 hybk 字段，和炸板池同一台机器——
    既然炸板已经要请求这个域，顺手把行业一起取回来，不额外引入 push2 的依赖。
    （push2 的 ulist 批量接口实测会被 IP 掐断，RemoteDisconnected，不能用。）"""
    try:
        rows, _, _ = pool('getTopicZTPool', tries=2)
        return {r['c']: (r.get('hybk') or '') for r in rows}
    except Exception as e:
        print('!! 行业标签取不到（东财 push2ex），行业列将留空:', e)
        return {}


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


def conv_zt_em(r):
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


# ============================ 同花顺（主源） ============================

THS_API = 'https://data.10jqka.com.cn/dataapi/limit_up/'
THS_REF = 'https://data.10jqka.com.cn/datacenterph/limitup/limtupInfo.html'
# 字段 id 是接口约定的位图，缺一项就少一项返回，不要随意删
THS_FIELD = '199112,10,19,9001,330323,330324,330325,9002,330329,133971,133970,1968584,3475914,9003,9004'
THS_FILTER = 'HS,GEM2STAR'      # 沪深主板 + 创业板 + 科创板；同花顺不含北交所


def ths(path, params, tries=3):
    q = '&'.join('%s=%s' % (k, v) for k, v in params.items())
    j = get(THS_API + path + '?' + q, tries=tries, timeout=15, ref=THS_REF)
    if j.get('status_code') != 0:
        raise RuntimeError('同花顺 %s 返回 %s：%s' % (path, j.get('status_code'), j.get('status_msg')))
    return j.get('data')


def ths_pool(path, date, limit=200):
    """翻页取全量。返回 (records, total, data)"""
    out, page, total, data = [], 1, None, None
    while True:
        # 不要带 order_field/order_type：带上之后 limit_up_count（涨停/曾涨停/炸板/封板率
        # 的聚合值）会整块返回 0。排序在本地做，不需要服务端排。
        data = ths(path, {'page': page, 'limit': limit, 'field': THS_FIELD,
                          'filter': THS_FILTER, 'date': date})
        info = data.get('info') or []
        total = (data.get('page') or {}).get('total', 0)
        out += info
        if not info or len(out) >= total or page >= 10:
            break
        page += 1
    return out, total, data


def ths_ladder(date):
    """连板梯队：同花顺的 high_days_value 是「N天M板」的 M，不等于连续板数，
    不能直接当 lbc 用。连续板数以这个接口为准（与东财 lbc 实测逐层一致）。"""
    try:
        d = ths('continuous_limit_up', {'filter': THS_FILTER, 'date': date})
    except Exception as e:
        print('!! 连板梯队获取失败，lbc 全部按 1 板处理:', e)
        return {}
    m = {}
    for lv in d or []:
        for c in lv.get('code_list') or []:
            m[c['code']] = int(c.get('continue_num') or lv.get('height') or 1)
    return m


def ths_ts(v):
    """unix 秒 -> 北京 HH:MM"""
    return time.strftime('%H:%M', time.gmtime(int(v) + 8 * 3600))


def conv_zt_ths(r, lbc, hy):
    fund = (r.get('order_amount') or 0) / 1e8
    ltsz = (r.get('currency_value') or 0) / 1e8
    ratio = round(fund / ltsz * 100, 2) if ltsz else 0
    fbt = ths_ts(r['first_limit_up_time']) if r.get('first_limit_up_time') else '--:--'
    lbt = ths_ts(r['last_limit_up_time']) if r.get('last_limit_up_time') else '--:--'
    hv = int(r.get('high_days_value') or 0)
    return {
        'c': r['code'], 'n': r['name'], 'lbc': lbc,
        'zdp': round(r.get('change_rate') or 0, 2), 'p': round(r.get('latest') or 0, 2),
        'fbt': fbt, 'fseg': seg(fbt), 'lbt': lbt,
        'zbc': int(r.get('open_num') or 0), 'fund': round(fund, 2), 'ratio': ratio,
        'hs': round(r.get('turnover_rate') or 0, 2), 'amt': round((r.get('turnover') or 0) / 1e8, 2),
        'ltsz': round(ltsz, 1), 'tshare': None,
        'hy': hy or '',
        # high_days_value：高 16 位 = 板数，低 16 位 = 天数（65537 = 0x10001 = 1天1板）
        'ztdays': hv & 0xFFFF, 'ztct': hv >> 16,
        'grade': grade(fbt, int(r.get('open_num') or 0), ratio),
        # 同花顺独有，东财没有：涨停原因、封板成功率、板型
        'why': r.get('reason_type') or '',
        'suc': round((r.get('limit_up_suc_rate') or 0) * 100, 1),
        'ptype': r.get('limit_up_type') or '',
    }


# ============================ 抓池 ============================

print('=== 抓池 %s（榜单源 %s / K线源 %s）===' % (DATE, SRC, KLSRC))

if SRC == 'ths':
    zt_raw, zt_total, zt_data = ths_pool('limit_up_pool', D)
    cnt = (zt_data or {}).get('limit_up_count') or {}
    c_today = cnt.get('today') or {}
    print('涨停 total=%d 拿到=%d | 曾涨停=%s 炸板=%s 封板率=%s' % (
        zt_total, len(zt_raw), c_today.get('history_num'), c_today.get('open_num'),
        ('%.1f%%' % (c_today.get('rate', 0) * 100)) if c_today.get('rate') is not None else '--'))
    if zt_total == 0:
        print('!! 涨停池为空：非交易日或当日数据未出，本轮跳过')
        sys.exit(0)
    if len(zt_raw) != zt_total:
        print('!! 涨停数量与 total 不一致（%d vs %d），中止' % (len(zt_raw), zt_total))
        sys.exit(1)

    dt_raw, dt_total, _ = ths_pool('lower_limit_pool', D)
    print('跌停 total=%d 拿到=%d' % (dt_total, len(dt_raw)))
    if len(dt_raw) != dt_total:
        print('!! 跌停数量与 total 不一致（%d vs %d），跌停数标记为未采集' % (len(dt_raw), dt_total))
        dt_raw = None
else:
    zt_raw, zt_tc, qd1 = pool('getTopicZTPool')
    time.sleep(0.3)
    dt_raw, dt_tc, qd3 = pool('getTopicDTPool', sort='fund:asc')
    print('涨停 tc=%d 拿到=%d | 跌停 tc=%d 拿到=%d | qdate=%s' % (
        zt_tc, len(zt_raw), dt_tc, len(dt_raw), qd1))
    if len(dt_raw) != dt_tc:
        print('!! 跌停数量与 tc 不一致（%d vs %d），跌停数将标记为未采集' % (len(dt_raw), dt_tc))
        dt_raw = None
    if str(qd1) != D:
        print('!! 返回日期 %s 与请求 %s 不符：非交易日或数据未出，本轮跳过' % (qd1, D))
        sys.exit(0)
    if not zt_raw:
        print('!! 涨停池为空，本轮跳过（不生成残缺页面）')
        sys.exit(0)
    if len(zt_raw) != zt_tc:
        print('!! 涨停数量与 tc 不一致，中止'); sys.exit(1)

# 炸板池：同花顺没有公开接口（limit_up/open_limit_up/zhaban_pool 等 13 个路径全 404，
# 前端脚本里也只有 limit_up_pool / lower_limit_pool / continuous_limit_up / block_top）。
# 故仍走东财 push2ex——它和按 IP 封禁的 push2his 不是同一组机器，历史上没被封过。
# 取不到就整轮不发布：炸板率是核心指标，发个假的 0 比晚一天更糟，交给 16:40 安全网重试。
try:
    zb_raw, zb_tc, qd2 = pool('getTopicZBPool', tries=3)
except Exception as e:
    print('!! 炸板池取不到（东财 push2ex）:', e)
    print('!! 本轮不发布，等 16:40 安全网重试')
    sys.exit(1)
print('炸板 tc=%d 拿到=%d | qdate=%s' % (zb_tc, len(zb_raw), qd2))
if SRC == 'ths' and c_today.get('open_num') is not None and len(zb_raw) != c_today['open_num']:
    print('   注意：炸板家数与同花顺口径差 %d（东财 %d / 同花顺 %d），以东财明细为准' % (
        len(zb_raw) - c_today['open_num'], len(zb_raw), c_today['open_num']))

# 组装
if SRC == 'ths':
    ladder_map = ths_ladder(D)
    hy_map = em_hy_map()
    zt = [conv_zt_ths(r, ladder_map.get(r['code'], 1), hy_map.get(r['code'], '')) for r in zt_raw]
else:
    zt = [conv_zt_em(r) for r in zt_raw]
zb = [conv_zb(r) for r in zb_raw]
zt.sort(key=lambda x: (x['fbt'], x['c']))
zb.sort(key=lambda x: (x['fbt'], x['c']))

# 派生
lc = Counter(r['lbc'] for r in zt)
ladder = sorted(lc.items(), key=lambda x: -x[0])
hyz = Counter(r['hy'] for r in zt if r['hy']).most_common(10)
hyb = Counter(r['hy'] for r in zb if r['hy']).most_common(8)
top_fund = max(zt, key=lambda r: r['fund'])
top_lb = sorted(zt, key=lambda r: (-r['lbc'], -r['fund']))[0]

day = {
    'date': DATE,
    'weekday': WD[_date(int(DATE[:4]), int(DATE[5:7]), int(DATE[8:10])).weekday()],
    'ts': time.strftime('%H:%M'),
    'src': SRC,
    'zt': zt, 'zb': zb,
    'ladder': [[k, v] for k, v in ladder],
    'hyzt': [[k, v] for k, v in hyz],
    'hyzb': [[k, v] for k, v in hyb],
    'topFund': top_fund, 'topLb': top_lb,
    'dt': (len(dt_raw) if dt_raw is not None else None),
    'dtList': ([{'c': r['code'], 'n': r['name'],
                 'zdp': round(r.get('change_rate') or 0, 2)} for r in dt_raw]
               if dt_raw is not None else None),
}
print('连板梯队', day['ladder'])
print('涨停行业', day['hyzt'][:5])
print('强弱', Counter(r['grade'] for r in zt))
if SRC == 'ths':
    print('板型', Counter(r['ptype'] for r in zt).most_common(4))
    print('封板率中位 %.1f%% | 有涨停原因的 %d/%d' % (
        sorted(r['suc'] for r in zt)[len(zt) // 2], sum(1 for r in zt if r['why']), len(zt)))

# ---- K 线（增量：入库只抓一次，之后每天只补最后一根）----
# 以脚本自身位置推项目根，本地与 CI（$GITHUB_WORKSPACE）都成立。
BASE = os.environ.get('PB_ROOT') or os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CACHE = os.environ.get('PB_CACHE') or os.path.join(BASE, 'cache', 'klcache.json')
PENDING = os.path.join(BASE, 'cache', 'pending.json')
FORCE = os.environ.get('PB_FORCE') == '1'
BACKFILL_MAX = int(os.environ.get('PB_BACKFILL', '60'))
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


# ---------- K线：同花顺（主） ----------
# last.js = 截至上一交易日的前复权日线（默认 140 根），today.js = 当日单根。
# 两者拼起来就是完整序列；不带 cookie 即可访问（带假 hexin-v 反而 403）。
# 与东财前复权逐日比对过 6 只票 90 个交易日：价格、换手率完全一致，成交量差 100 倍（股 vs 手）。
THS_KL = 'https://d.10jqka.com.cn/v6/line/%s/%s/%s.js'


def _ths_mkt(c):
    return ('bj' if (c[0] in '48' or c[:2] == '92') else 'hs') + '_' + c


def _ths_raw(c, kind):
    url = THS_KL % (_ths_mkt(c), '01', kind)
    req = urllib.request.Request(url, headers={'User-Agent': UA,
                                              'Referer': 'https://stockpage.10jqka.com.cn/'})
    with urllib.request.urlopen(req, timeout=12) as r:
        return r.read().decode('utf-8', 'ignore')


def _ths_json(txt):
    m = re.search(r'\((.*)\)\s*$', txt, re.S)
    if not m:
        raise ValueError('返回不是 jsonp')
    return json.loads(m.group(1))


def kline_ths(c):
    """返回 [[date, open, close, high, low, volume(手), pct, turnover], ...] 升序"""
    j = _ths_json(_ths_raw(c, 'last'))
    rows = []
    for line in (j.get('data') or '').split(';'):
        p = line.split(',')
        if len(p) < 8:
            continue
        d = p[0]
        rows.append([f'{d[:4]}-{d[4:6]}-{d[6:8]}',
                     float(p[1]), float(p[4]), float(p[2]), float(p[3]),
                     int(float(p[5]) / 100), 0.0, float(p[7])])
    if DATE == TODAY:
        try:
            t = _ths_json(_ths_raw(c, 'today'))
            t = t.get(_ths_mkt(c)) or (list(t.values())[0] if isinstance(t, dict) and t else None)
            if t and t.get('1') == D:
                rows.append([DATE, float(t['7']), float(t['11']), float(t['8']), float(t['9']),
                             int(float(t['13']) / 100), 0.0, float(t.get('1968584') or 0)])
        except Exception as e:
            print('   today.js 失败 %s: %s' % (c, e))
    # 涨跌幅由相邻收盘价反推（接口不直接给），首根留 0
    for i in range(1, len(rows)):
        prev = rows[i - 1][2]
        if prev:
            rows[i][6] = round((rows[i][2] / prev - 1) * 100, 2)
    return rows


# ---------- K线：东财（兜底） ----------
KLINE_BASE = os.environ.get('PB_KLINE_BASE', 'https://push2his.eastmoney.com/api/qt/stock/kline/get')


def kline_em(c, lmt):
    url = (f'{KLINE_BASE}'
           f'?secid={secid(c)}&fields1=f1,f2,f3,f4,f5,f6'
           f'&fields2=f51,f52,f53,f54,f55,f56,f57,f59,f61&klt=101&fqt=1&lmt={lmt}&end=20500101')
    for i in range(2):
        try:
            d = get(url, tries=1, timeout=8)
            dd = d.get('data')
            if not dd or not dd.get('klines'):
                return None
            out = []
            for line in dd['klines']:
                p = line.split(',')
                out.append([p[0], float(p[1]), float(p[2]), float(p[3]), float(p[4]),
                            int(float(p[5])), float(p[7]), float(p[8])])
            return out
        except Exception:
            if i == 1:
                return None
            time.sleep(0.6)


def kline(c, lmt):
    if KLSRC == 'ths':
        try:
            v = kline_ths(c)
            return v[-90:] if v else None
        except Exception as e:
            print('   THS K线失败 %s: %s' % (c, e))
            return None
    return kline_em(c, lmt)


# 分派：缓存有且已含今日 → 跳过；缓存有但缺今日 → 按缺口天数取（最少 2 根）；
# 缓存没有 → 取 90 根。断更多日后仍用固定 2 根会在 K 线图上留洞，故按自然日差补足。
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
    if not kline(zt[0]['c'], 2):
        print('!! K线接口探测失败（限流或故障），本次跳过全部 K 线抓取，沿用缓存')
        jobs = []
    else:
        print('K线接口探测正常')


def task(job):
    c, lmt = job
    # 同花顺每次都是全量 140 根，负载固定，间隔只要不密集即可；
    # 东财首次入库（90 根）是重请求、也是触发封禁的元凶，间隔拉到 1.2–2.0s。
    if KLSRC == 'ths':
        time.sleep(random.uniform(0.25, 0.55))
    else:
        time.sleep(random.uniform(1.20, 2.00) if lmt >= 60 else random.uniform(0.20, 0.40))
    return c, kline(c, lmt), lmt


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

# 复权检测（仅东财需要）：同花顺每次给的是全量前复权序列，直接整段替换，不存在新旧基准混用
need_full = []
if KLSRC == 'em':
    for c, (arr, lmt) in res.items():
        old = cache['k'].get(c)
        if not old or lmt == 90: continue
        oldmap = {r[0]: r[2] for r in old}
        for r in arr:
            if r[0] in oldmap and oldmap[r[0]]:
                if abs(oldmap[r[0]] - r[2]) > max(0.02, r[2] * 0.005):
                    need_full.append(c); break

if need_full:
    print('!! 检测到复权调整（与缓存重叠日价格不符），全量重抓 %d 只: %s' % (len(need_full), need_full[:8]))
    def task_full(c):
        time.sleep(0.15)
        return c, kline_em(c, 90)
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

# 合并进缓存：同花顺整段替换（全量前复权，不存在基准漂移）；东财按日合并
for c, (arr, _) in res.items():
    if KLSRC == 'ths':
        cache['k'][c] = arr[-90:]
    else:
        m = {r[0]: r for r in (cache['k'].get(c) or [])}
        for r in arr: m[r[0]] = r
        cache['k'][c] = [m[k] for k in sorted(m)][-90:]
    cache['seen'][c] = DATE

# 清理：只保留最近 KEEP_RUNS 个抓取日内上榜过的票。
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
