#!/usr/bin/env python3
"""手元のキャッシュ（fetch_local.py）＋過去アーカイブから docs/data/ の JSON を作る。BOPS には接続しない。

  python3 scripts/build_local.py --date 2026-12-25 [--months 2026-10,2026-11,2026-12]

集計の単位と口径（2026-12-25 見直し。毎晩の Lark 日報・週報と同じ）:
  - 2026-10-20 以降（会話内生成）: 1 行 = PPT タスク 1 件（1 チャット）。期間内に動きがあったチャットを数え、
    期間内のメッセージと期間内に更新された納品ファイルで結果を判定する。以前は「できあがった pptx の数」を
    数えていたため、失敗したタスクが 1 件も載らず、完成率が常に 100% になっていた。
  - 件数・完成率の対象は「PPT の制作に入ったタスク」。確認待ち・制作に入らずは対象外（明細には灰色で載せる）。
  - 2026-10-19 以前と旧方式（PPT 管理）: 従来どおり 1 行 = PPT 1 件。
  - 顧客／社内・テストの区分は週報と同じ設定（bops-ppt-weekly-stats/config.json）。
"""
import argparse
import csv
import datetime as dt
import hashlib
import json
import os
import sys
from collections import Counter

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import fetch_local as L  # noqa: E402
sys.path.insert(0, HERE)   # 週報 skill 側にも同名の generate_xlsx.py があるので、こちらを優先
from fetch_bops import compute_durations  # noqa: E402
from generate_xlsx import classify, fmt_minsec, fmt_mmss  # noqa: E402
from preview_html import delta_html, sig_label  # noqa: E402

F = L.F
CUT = str(F.CUTOVER)
DATA = os.path.join(os.path.dirname(HERE), 'docs', 'data')
SEGS = ('customer', 'all')
NEW = '新Skill（会話内生成）'
OUT_OF_SCOPE = (F.ST_NOPPT, F.ST_WAIT)   # 件数・完成率の対象外


def jload(p, default=None):
    try:
        with open(p, encoding='utf-8') as f:
            return json.load(f)
    except FileNotFoundError:
        return default


def jdump(p, o):
    with open(p, 'w', encoding='utf-8') as f:
        json.dump(o, f, ensure_ascii=False, separators=(',', ':'))


def seg_of(company, user):
    return '社内' if F.is_internal(company, user) else '顧客'


# ---------- 行 ----------

def slide_index():
    """2026-10〜11 に CI が pptx を開いて数えたページ数（行 id = chat|path|name の hash）。QA 画像が無い分を補う。"""
    p = os.path.join(DATA, 'slides_by_id.json')
    return jload(p, {})


def archive_rows():
    """切替日より前の行（アーカイブに固定済み）。"""
    out = []
    d = os.path.join(DATA, 'archive')
    for fn in sorted(os.listdir(d)):
        if fn == 'index.json' or fn[:7] > CUT[:7]:
            continue
        for r in jload(os.path.join(d, fn))['detail']:
            if r['createdAt'][:10] < CUT:
                r = dict(r)
                r['segment'] = seg_of(r['company'], r['username'])
                r['scope'] = True
                r['ok'] = not r['excluded']
                out.append(r)
    return out


def old_rows(cache):
    """旧方式（PPT 管理）の切替日以降の行。"""
    out = []
    for p in cache['old'].values():
        t = str(F.to_jst(p['createdAt']))
        d = compute_durations(p['logs'])
        jst = lambda s: str(F.to_jst(s)) if s else t  # noqa: E731
        ok, reason = classify(p['status'], len(p['logs']))
        n = int(p['actual'] or 0)
        out.append(row(p['id'], p['topic'], p['username'], p['companyName'], p['strategyName'], p['status'] or '—',
                       bool(ok), True, reason, t, jst(d['startTime']), jst(d['endTime']), d['durationSec'],
                       len(p['logs']), n, p['slideCount'] or 0, d['breakCount'], d['maxGapSec']))
    return out


def row(id_, topic, user, company, strategy, status, ok, scope, reason, created, start, end, dur, steps, pages,
        listed=None, breaks=0, gap=0, files=None):
    return {
        'id': id_, 'topic': ' '.join((topic or '').split()), 'username': user or '', 'company': company or '',
        'segment': seg_of(company, user), 'strategy': strategy or '', 'status': status, 'ok': ok, 'scope': scope,
        'files': files, 'slideCount': pages if listed is None else listed, 'actualSlides': pages,
        'statSlides': pages if ok else 0, 'createdAt': created, 'startTime': start, 'endTime': end,
        'durationSec': dur, 'mmss': fmt_mmss(dur), 'logsCount': steps,
        'avgPerSlide': round(dur / pages, 1) if pages else 0, 'reason': reason, 'breakCount': breaks,
        'maxGapSec': gap, 'excluded': not ok,
    }


_msgs = {}


def task_rows(cache, slides, start, end):
    """期間内に動きがあった会話内生成の PPT タスク。判定は fetch_chat_ppt.py と同じ関数を使う。"""
    out = []
    for cid, c in cache['chats'].items():
        if not c['ppt']:
            continue
        if cid not in _msgs:
            _msgs[cid] = [{**m, 'at': dt.datetime.fromisoformat(m['at']) if m['at'] else None} for m in c['msgs']]
        msgs = [m for m in _msgs[cid] if F.in_window(m['at'], start, end)]
        if not msgs:
            continue
        fs = F.summarize_files(c['files'], start, end)
        if c['type'] != 'PPT_AGENT' and not (fs['hasOutput'] or fs['hasWork']):
            continue
        st = F.decide_status(fs, msgs)
        ok, scope = st == F.DELIVERED, st not in OUT_OF_SCOPE
        pages = fs['pages'] or 0
        if ok and not pages:
            for f in sorted(c['files'], key=lambda f: f['updatedAt'] or '', reverse=True):
                k = hashlib.sha1(f"{cid}|{f['filePath']}|{f['fileName']}".encode()).hexdigest()[:12]
                if str(int(k, 16)) in slides:
                    pages = slides[str(int(k, 16))]
                    break
        kinds = Counter(e['kind'] for m in msgs for e in m['errs'])
        why = '' if ok else st
        if kinds:
            why = (why + ' / ' if why else '') + '、'.join(f'{k}×{v}' for k, v in kinds.items())
        # メッセージの時刻は処理の完了時刻。開始 = 最初のメッセージの完了 − その処理時間
        first, last = min(msgs, key=lambda m: m['at']), max(m['at'] for m in msgs)
        begin = first['at'] - dt.timedelta(milliseconds=first['ms'] or 0)
        topic = (c['title'] or '').strip() + (f"｜{fs['latestFile']}" if fs['latestFile'] else '')
        out.append(row(cid, topic, c['ownerName'], c['companyName'], NEW, st, ok, scope, why,
                       str(first['at'])[:19], str(begin)[:19], str(last)[:19],
                       round(sum(m['ms'] or 0 for m in msgs) / 1000), len(msgs), pages, files=fs['deliveredCount']))
    return out


class Source:
    def __init__(self, cache):
        self.cache, self.slides = cache, slide_index()
        self.fixed = list({str(r['id']): r for r in archive_rows() + old_rows(cache)}.values())

    def rows(self, start, end):
        s, e = str(start), str(end)
        out = [r for r in self.fixed if s <= r['createdAt'][:10] <= e]
        if e >= CUT:
            out += task_rows(self.cache, self.slides, max(start, F.CUTOVER), end)
        return sorted(out, key=lambda r: r['createdAt'], reverse=True)


# ---------- 集計 ----------

def pick(rows, seg):
    return [r for r in rows if r['scope'] and (seg == 'all' or r['segment'] == '顧客')]


def agg(rows):
    gen = [r for r in rows if r['ok']]
    paged = [r for r in gen if r['actualSlides']]     # ページ数が分かるものだけで秒/頁を出す
    pages = sum(r['actualSlides'] for r in paged)
    return {'total': len(rows), 'generated': len(gen), 'completion': len(gen) / len(rows) if rows else None,
            'avg_duration': sum(r['durationSec'] for r in gen) // len(gen) if gen else None,
            'avg_per_slide': sum(r['durationSec'] for r in paged) / pages if pages else None,
            'pages': pages, 'paged': len(paged), 'companies': Counter(r['company'] for r in rows)}


def period(key, label, rows, prev, trend, seg):
    scoped = pick(rows, seg)
    a, pa = agg(scoped), agg(pick(prev, seg)) if prev is not None else None
    outside = sum(1 for r in rows if not r['scope'] and (seg == 'all' or r['segment'] == '顧客'))
    gen = [r for r in scoped if r['ok']]

    def diff(k, **kw):
        if not pa or a[k] is None or pa[k] is None:
            return ''
        f = round if k == 'avg_per_slide' else (lambda v: v)
        return delta_html(f(a[k]), f(pa[k]), **kw)

    kpis = [
        {'label': 'PPT 作成件数', 'value': str(a['total']), 'unit': '本', 'delta': diff('total')},
        {'label': '完成率', 'value': '—' if a['completion'] is None else f"{a['completion'] * 100:.1f}",
         'unit': '' if a['completion'] is None else '%',
         'delta': diff('completion', pt=True) + f" <small>納品 {a['generated']}/{a['total']}</small>"},
        {'label': '1件あたり平均純所要', 'value': '—' if a['avg_duration'] is None else fmt_minsec(a['avg_duration']),
         'unit': '', 'delta': diff('avg_duration', unit='s')},
        {'label': '1ページあたり平均', 'value': '—' if a['avg_per_slide'] is None else f"{a['avg_per_slide']:.0f}",
         'unit': '' if a['avg_per_slide'] is None else '秒',
         'delta': diff('avg_per_slide', unit='s')
         + f" <small>{a['pages']}頁（頁数が分かる {a['paged']}/{a['generated']} 本）</small>"},
    ]
    cur_c, prev_c = a['companies'], pa['companies'] if pa else Counter()
    comps = sorted(set(cur_c) | set(prev_c), key=lambda c: (-cur_c[c], -prev_c[c], c))
    signals = []
    if pa:
        for c in sorted(comps, key=lambda c: -abs(cur_c[c] - prev_c[c]))[:8]:
            lab, cls = sig_label(cur_c[c], prev_c[c], cur_c[c] - prev_c[c])
            signals.append({'comp': c, 'cur': cur_c[c], 'prev': prev_c[c], 'diff': cur_c[c] - prev_c[c],
                            'lab': lab, 'cls': cls})
    days = Counter(r['createdAt'][:10] for r in scoped)
    bins = [(0, 60, '〜1分'), (60, 300, '1〜5分'), (300, 600, '5〜10分'), (600, 1200, '10〜20分'),
            (1200, 1800, '20〜30分'), (1800, 3600, '30〜60分'), (3600, 10 ** 9, '60分〜')]
    pct = '—' if not pa or pa['completion'] is None else f"{pa['completion'] * 100:.1f}%"
    top = comps[:12]
    return {
        'key': key, 'label': label, 'has_prev': bool(pa),
        'pp': f"前期比あり（前期 {pa['total']} 件 / 完成率 {pct}）" if pa else '前期比なし',
        'kpis': kpis, 'signals': signals, 'excluded': a['total'] - a['generated'], 'outside': outside,
        'breaks': sum(1 for r in scoped if r['breakCount'] > 0), 'gen_n': a['generated'], 'trend': trend,
        'charts': {
            'daily': {'labels': sorted(days), 'data': [days[d] for d in sorted(days)]},
            'bins': {'labels': [b[2] for b in bins],
                     'data': [sum(1 for r in gen if lo <= r['durationSec'] < hi) for lo, hi, _ in bins]},
            'comp': {'labels': top, 'cur': [cur_c[c] for c in top], 'prev': [prev_c[c] for c in top]},
        },
    }


def trend_of(points):
    """[(label, metrics)] → 折れ線用。0 件の期間の完成率は 0% ではなく空（線をつなぐ）。"""
    return {'labels': [p[0] for p in points], 'total': [p[1]['total'] for p in points],
            'completion': [None if p[1]['completion'] is None else round(p[1]['completion'] * 100, 1) for p in points],
            'avgslide': [None if p[1]['avg_per_slide'] is None else round(p[1]['avg_per_slide']) for p in points]}


def mstart(d):
    return d.replace(day=1)


def mend(d):
    return (d.replace(day=28) + dt.timedelta(days=4)).replace(day=1) - dt.timedelta(days=1)


def early_months():
    """2026-01〜05 は明細が無く、会社別の月次 CSV だけが残っている。"""
    out = {}
    with open(os.path.join(DATA, 'trend_org_monthly.csv'), encoding='utf-8') as f:
        for r in csv.DictReader(f):
            if r['month'] < '2026-06':
                out.setdefault(r['month'], []).append(r)
    with open(os.path.join(DATA, 'trend_monthly.csv'), encoding='utf-8') as f:
        avg = {r['label']: float(r['avg_per_slide']) for r in csv.DictReader(f)}
    return out, avg


def month_metrics(src, months, seg):
    early, avg = early_months()
    out = []
    for m in months:
        if m in early:
            rs = [r for r in early[m] if seg == 'all' or not F.is_internal(r['company'], '')]
            t, g = sum(int(r['total']) for r in rs), sum(int(r['generated']) for r in rs)
            out.append((m, {'total': t, 'generated': g, 'completion': g / t if t else None,
                            'avg_per_slide': avg.get(m) if seg == 'all' else None,
                            'by': {r['company']: (int(r['total']), int(r['generated'])) for r in rs}}))
            continue
        s = dt.date.fromisoformat(m + '-01')
        rs = pick(src.month(m, s, mend(s)), seg)
        a = agg(rs)
        a['by'] = {c: (n, sum(1 for r in rs if r['ok'] and r['company'] == c)) for c, n in a['companies'].items()}
        out.append((m, a))
    return out


def org_table(mm):
    n = len(mm)
    comp = {}
    for i, (_, a) in enumerate(mm):
        for c, (t, g) in a['by'].items():
            e = comp.setdefault(c or '(未設定)', {'name': c or '(未設定)', 'total': 0, 'data': [0] * n,
                                               'gen': [0] * n, 'comp': [None] * n})
            e['data'][i], e['gen'][i] = t, g
            e['comp'][i] = round(g / t * 100, 1) if t else None
            e['total'] += t
    cs = sorted(comp.values(), key=lambda e: (-e['total'], e['name']))
    return {'months': [m for m, _ in mm], 'companies': cs, 'totals': [sum(e['data'][i] for e in cs) for i in range(n)]}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--date', required=True, help='基準日 YYYY-MM-DD')
    ap.add_argument('--months', default='', help='アーカイブを作り直す月（既定: 当月と前月）')
    a = ap.parse_args()
    day = dt.date.fromisoformat(a.date)
    cache = L.load()
    if not cache['fetchedAt']:
        sys.exit('[build_local] キャッシュがありません。先に fetch_local.py を実行してください')
    if cache.get('since', '9999') > CUT:
        sys.exit(f"[build_local] キャッシュが {CUT} 以降をカバーしていません。fetch_local.py --since {CUT} --minutes 90 で取り直してください")
    src = Source(cache)
    # キャッシュが持っている範囲より前の確定月は、アーカイブの明細をそのまま使う
    prev1 = mstart(mstart(day) - dt.timedelta(days=1))
    rebuild = [m for m in a.months.split(',') if m] or [str(prev1)[:7], a.date[:7]]
    arch = os.path.join(DATA, 'archive')

    def month(m, s, e):
        if m not in rebuild and m >= CUT[:7]:
            return jload(os.path.join(arch, m + '.json'))['detail']
        return src.rows(s, min(e, day))
    src.month = month

    one = dt.timedelta(days=1)
    wk = day - dt.timedelta(days=day.weekday())
    mo = mstart(day)
    prev_last = mo - one
    P = {
        'daily': (src.rows(day, day), src.rows(day - one, day - one), f'{day}（当日）'),
        'weekly': (src.rows(wk, day), src.rows(wk - 7 * one, day - 7 * one), f'{wk}〜{day}（当週）'),
        'monthly': (src.rows(mo, day), src.rows(mstart(prev_last), prev_last.replace(day=min(day.day, prev_last.day))),
                    f'{str(day)[:7]}（当月）'),
    }
    months = []
    m = dt.date(2026, 1, 1)
    while m <= day:
        months.append(str(m)[:7])
        m = mend(m) + one
    days = [day - i * one for i in range(25, -1, -1)]
    weeks = [w for w in (wk - i * 7 * one for i in range(25, -1, -1)) if w >= dt.date(2026, 6, 1)]
    day_rows = [src.rows(d, d) for d in days]
    week_rows = [src.rows(w, min(w + 6 * one, day)) for w in weeks]

    fetched = cache['fetchedAt'][:16]
    dash = {'date': a.date, 'updatedAt': fetched, 'segs': {}}
    mm = {}
    for seg in SEGS:
        mm[seg] = month_metrics(src, months, seg)
        tr = {'daily': trend_of([(str(d)[5:], agg(pick(r, seg))) for d, r in zip(days, day_rows)]),
              'weekly': trend_of([(str(w)[5:] + '週', agg(pick(r, seg))) for w, r in zip(weeks, week_rows)]),
              'monthly': trend_of(mm[seg][-26:])}
        dash['segs'][seg] = {k: period(k, lab, rs, pv, tr[k], seg) for k, (rs, pv, lab) in P.items()}
        dash['segs'][seg]['org_monthly'] = org_table(mm[seg])
    jdump(os.path.join(DATA, 'dashboard.json'), dash)
    jdump(os.path.join(DATA, 'detail.json'), {'date': a.date, 'updatedAt': fetched, **{k: v[0] for k, v in P.items()}})

    # 月次アーカイブ: 当月と前月を毎回作り直す（前月は月末日の分まで入れて締める）
    for m in rebuild:
        s = dt.date.fromisoformat(m + '-01')
        e = min(mend(s), day)
        pl = s - one
        rs = src.rows(s, e)
        pv = src.rows(mstart(pl), pl) if e == mend(s) else P['monthly'][1]
        pv = pv if m > '2026-06' else None      # 2026-05 以前は明細が無い
        jdump(os.path.join(arch, m + '.json'), {
            'month': m, 'date': str(e), 'detail': rs,
            'dashboard': {seg: period('monthly', m, rs, pv, trend_of([x for x in mm[seg] if x[0] <= m]), seg)
                          for seg in SEGS}})
    idx = sorted(fn[:-5] for fn in os.listdir(arch) if fn != 'index.json' and fn.endswith('.json'))
    jdump(os.path.join(arch, 'index.json'), {'months': idx})
    for k, (rs, _, _) in P.items():
        c = agg(pick(rs, 'customer'))
        t = agg(pick(rs, 'all'))
        print(f"[build_local] {k}: 顧客 {c['generated']}/{c['total']}、全体 {t['generated']}/{t['total']}、明細 {len(rs)} 行")


if __name__ == '__main__':
    main()
