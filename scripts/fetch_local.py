#!/usr/bin/env python3
"""本機用の取得（2026-12-25〜）：常駐ブラウザ dy-bops-web 経由で BOPS を読み、結果を手元にためる。

BOPS は二次認証必須になり GitHub Actions からはログインできない。denya の Mac で
dy-ppt-quality-monitor/scripts/run_monitor.sh の最後に run_local.sh から呼ばれる。

  python3 scripts/fetch_local.py [--since 2026-10-20] [--minutes 25]

- ためる場所: ~/.local/share/bops-ppt-dashboard/cache.json（顧客情報を含むので公開リポジトリには入れない）
- 読み直すのは、新しいチャット・updatedAt が変わったもの・直近 3 日に作られたもの・直近 14 日の PPT チャット。
  （15 日以上前の会話の続きで PPT を作った場合だけは拾えない）
- 判定ロジック（納品・失敗・確認待ち・社内）は bops-ppt-weekly-stats の fetch_chat_ppt.py をそのまま使う
  ＝ 毎晩の Lark 日報・週報と同じ口径になる。
- 終了コード: 0 完了 / 2 時間切れ（続きは次回） / 1 失敗
"""
import argparse
import datetime as dt
import json
import os
import sys
import time

HOME = os.path.expanduser('~')
sys.path.insert(0, HOME + '/.claude/skills/dy-bops-query/scripts')
sys.path.insert(0, HOME + '/.claude/skills/bops-ppt-weekly-stats/scripts')
import bops  # noqa: E402
import fetch_chat_ppt as F  # noqa: E402

CACHE = os.environ.get('BOPS_DASH_CACHE', HOME + '/.local/share/bops-ppt-dashboard/cache.json')
KEEP = ('outputs', '.ppt-work', 'slides-meta')


_call = bops.call


def call(path, body=None):
    """画面の読み込みに失敗したら（途中で再ログインに回された等）、つなぎ直して 3 回まで試す。"""
    for n in range(3):
        try:
            return _call(path, body)
        except Exception as e:
            if n == 2 or type(e).__name__ in ('NotLoggedIn', 'DaemonDown'):
                raise
            print(f'  [retry] {path[:50]}: {str(e)[:80]}', file=sys.stderr, flush=True)
            if bops._WEB:
                bops._WEB.close()
            time.sleep(5 * (n + 1))


bops.call = call     # fetch_chat_ppt.py も bops.call 経由で呼ぶ


def load():
    try:
        with open(CACHE, encoding='utf-8') as f:
            return json.load(f)
    except FileNotFoundError:
        return {'chats': {}, 'old': {}, 'fetchedAt': None}


def save(c):
    os.makedirs(os.path.dirname(CACHE), mode=0o700, exist_ok=True)
    tmp = CACHE + '.tmp'
    with open(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), 'w', encoding='utf-8') as f:
        json.dump(c, f, ensure_ascii=False)
    os.replace(tmp, CACHE)


def fetch_chat(c):
    files = F.cache_files(c['id'])
    if files is None:
        raise RuntimeError('聊天生产物の取得に失敗')
    files = [{k: f.get(k) for k in ('filePath', 'fileName', 'fileType', 'updatedAt')} for f in files
             if f['filePath'].startswith(KEEP) or f['fileType'] == 'pptx']
    ppt = c.get('type') == 'PPT_AGENT' or any(
        f['filePath'].startswith(('.ppt-work', 'slides-meta')) or
        (f['filePath'].startswith('outputs') and f['fileType'] == 'pptx') for f in files)
    msgs = []
    if ppt:
        for m in F.chat_messages(c['id']):
            m['at'] = str(m['at']) if m['at'] else None
            m.pop('question', None)
            m['errs'] = [{'kind': e['kind'], 'code': e['code']} for e in m['errs']]
            msgs.append(m)
    return {'ppt': ppt, 'files': files if ppt else [], 'msgs': msgs}


def fetch_old_list(cache, since):
    """旧方式（PPT 管理）。10/20 以降もまれに記録が付くので、所要時間の計算まで行う。"""
    for page in range(1, 50):
        d = bops.call('/business/ppt/pageQuery', {'currentPage': page, 'pageSize': 80})
        lst = d.get('pptList') or []
        for p in lst:
            t = F.to_jst(p.get('createdAt'))
            if t.date() < since:
                continue
            k = str(p['id'])
            if k in cache['old'] and cache['old'][k]['updatedAt'] == p.get('updatedAt') and \
                    (dt.datetime.now() - t).days >= 2:
                continue
            ppt = (bops.call('/business/ppt/get', {'bizId': p['bizId']}) or {}).get('ppt') or {}
            cache['old'][k] = {**{x: p.get(x) for x in ('id', 'topic', 'username', 'companyName', 'themePresetId',
                                                        'strategyName', 'status', 'slideCount', 'createdAt', 'updatedAt')},
                               'actual': len(ppt.get('contents') or []) or p.get('slideCount') or 0,
                               'logs': [{'createdAt': x['createdAt']} for x in ppt.get('logs') or []]}
        if not lst or min(F.to_jst(p['createdAt']).date() for p in lst) < since:
            return


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--since', help='この日以降に作られたチャットを一覧から読む。省略時は前月 1 日の 14 日前')
    ap.add_argument('--minutes', type=float, default=25)
    a = ap.parse_args()
    limit = time.time() + a.minutes * 60
    today = dt.datetime.now().date()
    prev1 = (today.replace(day=1) - dt.timedelta(days=1)).replace(day=1)
    cache = load()
    if a.since:
        since = dt.date.fromisoformat(a.since)
    elif cache['fetchedAt'] and cache.get('complete'):
        # 毎晩の実行：古いチャットの続きが動くこともあるので 14 日分さかのぼる
        since = min(today, dt.date.fromisoformat(cache['fetchedAt'][:10])) - dt.timedelta(days=14)
    else:
        since = prev1 - dt.timedelta(days=14)
    since = max(since, F.CUTOVER)
    started = dt.datetime.now().strftime('%Y-%m-%d %H:%M:%S')

    fetch_old_list(cache, since)
    save(cache)
    chats = F.list_chats(since, today)
    todo = []
    for c in chats:
        old = cache['chats'].get(c['id'])
        # updatedAt は会話の続きがあっても変わらないことがある（2026-12-25 確認）。そのため
        # 直近 3 日に作られたチャットと、直近 14 日の PPT チャットは毎回読み直す
        age = (dt.datetime.now() - c['_jst']).days
        if old is None or old['updatedAt'] != c['updatedAt'] or age < 3 or (old['ppt'] and age < 14):
            todo.append(c)
    print(f'[fetch_local] 一覧 {len(chats)} 件（{since}〜）、読み直し {len(todo)} 件', flush=True)
    failed, done = 0, 0
    for c in todo:
        if time.time() > limit:
            break
        now_utc = str(dt.datetime.utcnow())[:19]
        try:
            r = fetch_chat(c)
        except Exception as e:
            failed += 1
            print(f'  [warn] chat={c["id"]}: {str(e)[:120]}', file=sys.stderr, flush=True)
            if failed >= 10 and failed > done:
                save(cache)
                sys.exit('[fetch_local] 失敗が続くため中止')
            continue
        cache['chats'][c['id']] = {**{k: c.get(k) for k in ('companyName', 'ownerName', 'type', 'title',
                                                            'createdAt', 'updatedAt')}, 'readAt': now_utc, **r}
        done += 1
        if done % 50 == 0:
            save(cache)
            print(f'  {done}/{len(todo)}', flush=True)
    left = len(todo) - done
    cache['fetchedAt'], cache['complete'], cache['left'] = started, left == failed, left
    if cache['complete']:
        cache['since'] = min(cache.get('since', '9999'), str(since))
    save(cache)
    print(f'[fetch_local] 完了 {done} 件 / 失敗 {failed} 件 / 残り {left} 件')
    # 個別に読めないチャットが少しあるだけなら続行（次回また読みに行く）
    sys.exit(0 if left == 0 or (left == failed and failed <= max(3, len(todo) * 0.05)) else 2)


if __name__ == '__main__':
    main()
