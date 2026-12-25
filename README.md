# BOPS PPT Dashboard

## 現在の運用（2026-12-25〜）★ここを先に読む

BOPS は 2026-12 から二次認証が必須になり、GitHub Actions からはログインできない（12/1〜12/5 は毎回失敗し、
ページは 11/30 で止まっていた）。**いまは denya の Mac で更新する。** Actions のワークフローは停止のまま。

- 実行: launchd `com.denya.ppt-dashboard`（毎日 22:05 / 23:50 / 08:30）→ `scripts/run_local.sh`
  - 専用 clone `~/.local/share/bops-ppt-dashboard/repo` で動く。ログは `~/.local/share/bops-ppt-dashboard/logs/`
  - 昼 12 時より前の実行は**前日**を基準日にする
  - 失敗したら「GBase AIPPT 品质每日监控（新）」群に 1 日 1 回だけ通知。ページにも 36 時間以上止まったら赤い警告が出る
- 流れ: `fetch_local.py`（常駐ブラウザ dy-bops-web で読む。結果は手元の `cache.json`、公開しない）
  → `build_local.py`（集計して `docs/data/` に出力）→ push
- 手動: `scripts/run_local.sh`、試すだけなら `DRY=1`、基準日指定は `DATE=2026-12-24`、
  過去月の作り直しは `MONTHS=2026-10,2026-11`
- キャッシュを失ったとき: `python3 scripts/fetch_local.py --since 2026-10-20 --minutes 90`

### 集計の口径

| | 2026-10-20 以降 | 2026-10-19 以前 |
|---|---|---|
| 1 件の単位 | PPT タスク 1 件（期間内に動きがあったチャット） | PPT 1 本 |
| 完成 | 期間内に `outputs/` へ pptx が出た | 従来の `classify()` |
| 件数・完成率に入れない | 「ユーザー確認待ち」「PPT 制作に入らず」 | なし |

- 毎晩の Lark 日報・週報（`fetch_chat_ppt.py`）と同じ判定を使う。
- 表示は「顧客のみ」が既定。「社内・テスト込み」に切り替えられる。区分は `bops-ppt-weekly-stats/config.json`。
- 日をまたいで続いたタスクは両方の日に 1 件ずつ入るので、日別の合計は月の件数より少し多くなることがある。
- ページ数は QA 画像から読む。確認できないものは「—」とし、秒/頁の平均には入れない。
- 2026-01〜05 は明細が無く、会社別の月次件数だけ（`trend_org_monthly.csv`）。`trend_*.csv` は以後更新しない。
- PPT のダウンロード列は未開通（`PPT_FILE_KEY` 未設定。本機方式では pptx 本体を取得していない）。

以下は GitHub Actions で動かしていた頃（〜2026-11-30）の説明。

---

BOPS の PPT 生成記録を**毎晩 20:00 JST に自動集計**し、GitHub Pages で公開する
ダッシュボード。当日/当週/当月の KPI・推移トレンド・使用意欲シグナル＋**明細ページ**を
ブラウザで直接閲覧でき、毎晩 Lark に図表カード（クリック可能な Pages リンク付き）を通知する。

公開 URL（Pages 有効化後）: **https://tina0529.github.io/bops-ppt-dashboard/**

---

## ⚠️ データ公開に関する重要な注意

- GitHub Pages は**公開ホスティング**で、アクセス制御（パスワード）は掛けられない。
- このダッシュボード／明細ページには **実顧客名（アビーム等）・PPT タイトル・利用量**が含まれる。
- **URL を知っている人は誰でも公開ネット上で閲覧可能**になる。`noindex` + `robots.txt` で
  検索エンジンのインデックスは防ぐが、URL 漏洩には対抗できない。
- これは Sparticle の顧客データの公開であり、**公開する判断と責任は運用者にある**。
  懸念がある場合は顧客名を伏せる（匿名化）か、公開を取りやめること。

---

## デプロイ手順（運用者が実施）

### 1. 再利用スクリプトをコピー

本リポジトリには「新規作成したコード」のみ含まれる。データ処理の共通スクリプトは
姉妹プロジェクト `sparticle-toolkit` の `bops-ppt-monitor` からコピーする:

```bash
SRC=/path/to/sparticle-toolkit/personal-plugins/denya/skills/bops-ppt-monitor/scripts
cp "$SRC"/{auth.py,fetch_bops.py,generate_xlsx.py,preview_html.py,update_trend.py,backfill_trend.py,make_summary.py,lark_card.py} ./scripts/
```

> `lark_card.py` は `DASHBOARD_URL` 環境変数に対応済み（footer にクリック可能リンクを出す）。

### 2. リポジトリを作成して push

```bash
gh repo create Tina0529/bops-ppt-dashboard --public
git init && git add . && git commit -m "init: BOPS PPT Dashboard"
git branch -M main && git remote add origin git@github.com:Tina0529/bops-ppt-dashboard.git
git push -u origin main
```

### 3. Secrets を登録

Settings → Secrets and variables → Actions:

| Secret | 用途 |
|---|---|
| `BOPS_USERNAME` | BOPS ログイン ID（自動ログイン） |
| `BOPS_PASSWORD` | BOPS ログインパスワード |
| `LARK_WEBHOOK_GBASE_PPT_DAILY_MONITOR` | Lark 通知先 webhook |
| `PPT_FILE_KEY` | 明細ページの PPT ダウンロード用の暗号化口令（16 文字以上。未設定ならダウンロード列は出ない） |

### 4. Pages を有効化

Settings → Pages → Source = **Deploy from a branch** → Branch = **main** / **/docs**

### 5. Actions の書き込み権限

Settings → Actions → General → Workflow permissions = **Read and write**

### 6. 初回実行（トレンド初期化込み）

Actions → "BOPS PPT Dashboard Daily" → Run workflow → `backfill_days = 70` で実行。
完了後 https://tina0529.github.io/bops-ppt-dashboard/ を開いて確認。
以後は毎晩 20:00 JST に自動更新される。

---

## 構成

```
bops-ppt-dashboard/
├── docs/                      ← GitHub Pages 公開対象
│   ├── index.html             Dashboard（KPI/トレンド/会社別/シグナル、期間切替、明暗テーマ）
│   ├── detail.html            明細ページ（当日/当週/当月、Excel 列準拠、ソート/検索）
│   ├── robots.txt             検索エンジン除外
│   ├── .nojekyll
│   └── data/                  CI が生成（dashboard.json / detail.json / trend_*.csv）
│                              trend_org_monthly.csv = 組織別 月次推移（long 形式）
├── scripts/
│   ├── generate_site.py       TSV → dashboard.json + detail.json（本リポジトリ固有）
│   ├── org_trend.py           組織別 月次集計の共通ロジック（本リポジトリ固有）
│   ├── update_org_trend.py    当月 TSV → trend_org_monthly.csv へ upsert（本リポジトリ固有）
│   ├── backfill_org_trend.py  archive/*.json から組織別トレンドを再構築（本リポジトリ固有）
│   ├── run_site.sh            オーケストレータ（本リポジトリ固有）
│   └── （上記 1. でコピーする 8 ファイル）
└── .github/workflows/daily.yml  毎晩 20:00 JST cron
```

## 組織別 月次推移（生成本数）

Dashboard 下部の「組織別 月次推移」パネル。会社ごとの月次生成本数を折れ線／積み上げ棒で
切り替えて表示し、下に**全社のマトリクス表**（会社 × 月 + 合計 + 前月比）を出す。

- データ源: `docs/data/trend_org_monthly.csv`（`month,company,total,generated,completion,avg_per_slide`）
- 集計口径は `generate_xlsx.aggregate` と同一（`status=failed` / `logsCount<=1` は未生成扱い）。
  月次合計は `trend_monthly.csv` の `total` / `generated` と一致する。
- グラフは**上位6社を個別表示**、それ以外は「その他 N社」に集約。凡例クリックで表示/非表示を切替でき、
  件数の多い社を隠すと小規模社の推移が読める。表は全社を掲載。
- **集計途中の月には `※進行中` を表示**する。締まった月との単純比較・前月比は過小に出るため注意。
- 会社名が空のレコードは `(未設定)` に寄せる。

### 過去分の再構築（backfill）

`docs/data/archive/*.json` があればオフラインで作り直せる（BOPS 接続不要）:

```bash
python3 scripts/backfill_org_trend.py
# 既定: docs/data/archive → docs/data/trend_org_monthly.csv
```

> アーカイブが無い月（例: 2026-05）は組織別内訳を復元できない。月次合計のみ `trend_monthly.csv` に残る。

### さらに過去へ遡る（BOPS から一括再取得）

アーカイブが存在しない期間まで遡りたい場合は、Actions の手動実行で `backfill_days` を指定する。
`backfill_trend.py` が BOPS から一括 fetch し、`trend_daily/weekly/monthly.csv` に加えて
**`trend_org_monthly.csv` も同じ口径で作り直す**。

```
Actions → "BOPS PPT Dashboard Daily" → Run workflow → backfill_days = 230
（2026-01-01 まで遡る場合の目安。230 日 ≒ 2026-01 〜 現在）
```

⚠️ 注意:
- `trend_*.csv` は**上書き**される（指定期間の外にあった古い点は消える）。
- PPT 1 件ごとに詳細 API を叩くため、件数に比例して時間がかかる（1,000 件で 10 分前後）。
  ジョブの `timeout-minutes` は 60 に設定済み。
- BOPS 側にその期間のデータが残っているかは実行してみないと分からない。
  残っていなければ、取得できた最古の月からになる。

## 明細ページ（detail.html）の列（Excel 準拠）

ID / トピック / DL / ユーザー / 会社 / 戦略 / 状態 / スライド数(一覧) / 実際 / 統計用 /
作成日時 / 開始 / 終了 / 所要(秒) / mm:ss / ログ件数 / 平均秒/頁 / 未做成原因 /
中断回数 / 最大中断(秒)

- 灰色行 = 統計上の未生成（status 空/created かつ logsCount≤1）
- 黄色セル = 中断（log 間隔 ≥ 1 時間）あり
- 列ヘッダクリックでソート、検索ボックスで絞り込み

### PPT ダウンロード（DL 列・一括ダウンロード）

Pages は公開ホスティングなので、顧客の PPT は**暗号化して**置き、ブラウザ内で復号する。

- CI の `fetch_bops.py` が会話内生成 PPTX を一時置き場（`$WORK/files`、終了時に削除）に置き、
  `scripts/encrypt_files.py` が `PPT_FILE_KEY` で暗号化して `docs/files/<YYYY-MM>/<明細 id>.enc` に出す。
  方式は PBKDF2-SHA256（310,000 回）→ AES-256-GCM。平文はリポジトリに入らない。
- ページで DL / 一括ダウンロードを押すと口令を 1 回聞かれる（ページを閉じるまで保持、送信・保存しない）。
  一括ダウンロードは表示中（タブ＋絞り込み）の行を JSZip で ZIP にまとめる。
- 保存期間は当月＋前月。それより古い月は毎晩削除。旧方式（テンプレート選択、〜2026-10-19）の PPT は
  BOPS にファイルが無いので「—」。
- 前月分を後から揃えるとき: Actions → Run workflow → `files_month` に `2026-10` などを入れて実行。
- 口令を変えたら、次の実行で既存ファイルを全部消して作り直す（前月分は `files_month` で補完）。
  口令は社内のメンバーにだけ別経路（Lark の社内 DM 等）で伝える。
