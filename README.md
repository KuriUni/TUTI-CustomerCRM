> このリポジトリは、KuriUni/API から分離した TUTI CRM（管理者向けコンソール）の専用リポジトリです。接続先の管理 API・SSO は KuriUni/API 側にあります。

# TUTI CRM（管理者向け）

TUTI の管理者コンソールです。**管理者SSOで1回ログイン**すると、管理APIから全テナントの契約先・ライセンス・請求書を読み取ります。テナントAPIキーの登録はありません。

利用者は TUTI の管理者・運用担当者です。契約者（テナント）向けの画面ではありません。

## 画面

- **全体検索（Ctrl/⌘+K）**: ヘッダーの検索欄が契約先・ライセンス・請求書を横断して候補を表示（`↑` `↓` で選択、`Enter` で開く）。ID・請求番号は完全一致を先頭に並べます
- **ダッシュボード**: 契約先数、有効ライセンス、期限切れ、未払い請求、**支払期限超過**、**解約予定**、契約先別サマリ、**期限間近・期限切れライセンス（残り日数付き）**、最近の請求書、接続状態、**前回同期からの変化（新規／状態変化／消滅）**
- **契約先**: TUTIのテナント一覧（状態・環境・ライセンス数・期限間近・未払い）、**列ヘッダーのクリックで並び替え**、契約先ごとの詳細（**利用料の推移グラフ**と月別の請求ロールアップ、**期限超過の内訳**、ライセンスCSV・請求CSV）
- **ライセンス**: 全テナント横断の検索（ID・ラベル・契約先）、状態・契約先で絞り込み、**列ヘッダーのクリックで昇順／降順を切替**、**期限間近（`CRM_EXPIRY_WARN_DAYS` 日以内）/期限切れのクイック絞り込み**、**残り日数の表示**、**いま表示している条件のままCSV出力**
- **請求**: 全テナントの請求書（下書き／発行済み／入金済み／無効）、検索・契約先・**支払期限超過**での絞り込み、**期限超過バッジと超過日数**、**列ヘッダーのクリックで並び替え**、条件付きCSV出力
- **解約**: 契約先ごとの解約予定（解約日・理由・メモ）と履歴をCRMに記録。**解約済み／撤回**への更新、解約予定・今月の解約・累計の集計、契約先詳細からの登録。TUTI側のライセンス停止・削除は管理画面で操作します
- **対応メモ**: 契約先ごとの連絡・商談履歴をCRMに保存（追加・削除、登録者とJST時刻）
- **コピー**: ライセンスID・請求番号・テナントslugの横のアイコンで値をコピー、`リンクをコピー` でいまの検索条件のURLを共有
- **Stripe決済**: 決済ステータス列（決済済み／未払い／作成中／失敗／期限切れ）と絞り込み、**請求書ごとの決済履歴モーダル**（試行ごとの状態・金額・失敗理由を日本語表示、Stripeダッシュボードへのリンク）、**Stripeと請求書の状態差異の検出**（Stripeは決済済みなのに請求書が未入金＝Webhook未処理 など）、**未払いの決済状態を最大20件まで一括再取得**
- **本番ノード**: ダッシュボードに `2415.jp` / `backup.2415.jp` の `/license/ha/health.php` の応答とレイテンシを表示（30秒キャッシュ、`再チェック` で即時更新）
- **キーボード操作**: `?` でショートカット一覧。`Ctrl/⌘+K` 検索、`g → d/t/l/b/x/c` で画面移動、`s` 同期、`r` 再読み込み、`p` 本番ノード再チェック、`Esc` 閉じる
- **接続**: SSOログイン、接続解除、同期状態、**期限間近の通知設定とテスト送信**

## 認証とデータ取得

| 用途 | 呼び出し |
| --- | --- |
| 管理者ログイン | `admin_api.php?admin_sso_start=1&return_app=desktop`（ブラウザ + Passkey） |
| 契約先一覧 | `POST admin_api.php` `action=list_tenants` |
| ライセンス | `POST admin_api.php` `action=list_licenses` |
| 請求書 | `POST ha/api-billing-admin.php` `action=list` |

いずれも `X-HA-Session`（管理者セッション）で認証します。SSOの応答は `127.0.0.1` のループバックでのみ受け取り、state を照合したうえでセッションを保存します。

- セッションは AES-256-GCM で暗号化して SQLite に保存し、画面・ログ・APIレスポンスには出しません。
- **TUTIに対しては読み取り専用**です。ライセンスの発行・停止、請求書の発行・入金は管理センターで操作してください。
- 例外として、解約予定・対応メモはCRM内のSQLiteに保存します（TUTIの契約データは変更しません）。
- 管理セッションが失効すると同期がエラーになり、接続画面から再ログインできます。

## 起動方法

```powershell
cd <このリポジトリをクローンしたディレクトリ>
.\.venv\Scripts\python.exe -m uvicorn main:app --host 127.0.0.1 --port 8766
```

`.\Start-CustomerCrm.ps1` でも起動できます。ブラウザで `http://127.0.0.1:8766/` を開き、アプリのログイン（`admin` / `demo`）後に「接続」画面で **SSOでログイン** を押します。

デモログインは `CRM_PASSWORD` 未設定時のみ有効です。本番では必ず設定してください。

## Stripe 連携の考え方

CRM は TUTI と Stripe に対して**読み取り専用**です。本番の課金API（`ha/api-billing-admin.php`）が返す決済状態をそのまま表示し、
返金・入金消込・請求の発行・決済リンクの作成は行いません。

- 一覧同期（`action=list`）で `stripe_status` / 失敗コード / Webhook失敗件数をキャッシュ
- 決済履歴（`action=payment_status`）は**読み取り専用**のアクションのみ呼びます（`reconcile` は呼びません）
- 一括再取得は未払い請求を最大20件（本番APIのバッチ上限に合わせる）
- 状態差異の検出:
  - `paid_elsewhere` — Stripeは決済済みなのに請求書が未入金（Webhook未処理の疑い）
  - `unpaid_elsewhere` — 請求書は入金済みなのにStripeの最新試行が未完了
- Stripeダッシュボードのリンクは `dashboard.stripe.com` 固定（検索語のみURLエンコードして付与）

## 環境変数

| 変数 | 既定値 | 内容 |
| --- | --- | --- |
| `CRM_DATA` | `data`（リポジトリ直下） | SQLite の保存ディレクトリ |
| `CRM_USER` | `admin` | アプリのログインユーザー名 |
| `CRM_NAME` | `管理者` | 画面に表示する名前 |
| `CRM_PASSWORD` | 未設定時 `demo` | アプリのログインパスワード |
| `CRM_SESSION_KEY` | 起動ごとに生成 | セッション署名鍵 |
| `CRM_SECRET` | `data/.secret` を自動生成 | セッション暗号化の元鍵。本番では必ず設定 |
| `CRM_SECURE_COOKIES` | `0` | HTTPS運用時は `1`（HTTPSリクエストでは自動で Secure 付与） |
| `TUTI_ADMIN_BASE` | `https://2415.jp` | 管理APIのベースURL |
| `TUTI_ADMIN_SESSION` | 未設定 | 管理者セッションを直接渡す開発・自動化用。設定時はSSOログイン無効 |
| `CRM_PRODUCTION_NODES` | `https://2415.jp/license,https://backup.2415.jp/license` | 監視する本番ノード（カンマ区切り・httpsのみ）。CRM は `/ha/health.php` だけを取得します |
| `CRM_EXPIRY_WARN_DAYS` | `30` | 期限間近とみなす日数（1〜365）。ライセンス一覧・ダッシュボード・期限通知で共通 |
| `CRM_ALERT_SLACK_WEBHOOK` | 未設定 | Slack Incoming Webhook URL。設定すると Slack 通知が有効 |
| `CRM_ALERT_EMAIL_TO` | 未設定 | メール通知の宛先（カンマ区切り） |
| `CRM_SMTP_HOST` / `CRM_SMTP_PORT` | 未設定 / `587` | SMTP サーバー。`CRM_ALERT_EMAIL_TO` と併せて設定 |
| `CRM_SMTP_USER` / `CRM_SMTP_PASSWORD` | 未設定 | SMTP 認証（必要な場合） |
| `CRM_SMTP_FROM` | `CRM_SMTP_USER` | 送信元アドレス |
| `CRM_SMTP_TLS` | 未設定 | `1` で STARTTLS を強制（587は自動、465は SMTPS で接続）。SMTP認証時は TLS 必須 |
| `CRM_ALERT_MIN_INTERVAL_HOURS` | `24` | 同一内容の通知を再送しない時間（1〜720） |

`CRM_SECRET` を変更すると保存済みセッションは復号できなくなります（再ログインが必要）。APIキーやトークンをCSV・チャットへ貼り付けないでください。

## セキュリティ

診断結果と残存リスクは、接続先の KuriUni/API リポジトリにある `docs/SECURITY-AUDIT.md` にまとめています（このリポジトリには含まれません）。運用時の前提:

- `CRM_PASSWORD` と `CRM_SESSION_KEY` を必ず設定し、`127.0.0.1` のみで待ち受ける。`CRM_PASSWORD` 未設定の
  デモモードはループバック以外からのログインを拒否します。
- `CRM_SECRET` は 32 文字以上のランダム値（保存トークンの暗号鍵を SHA-256 で導出）。
- セッションは HMAC 署名 + `HttpOnly; SameSite=Lax`（HTTPS では自動で `Secure`）、TTL 12 時間。
- 変更系 API は `X-CSRF-Token` 必須、CSP は `default-src 'self'`、HSTS は HTTPS 時のみ付与。
- CSV 出力は `=`, `+`, `-`, `@` 等で始まるセルに `'` を前置し、Excel の数式実行を防ぎます。
- Slack 通知先は https のみ、SMTP 認証は STARTTLS/SMTPS 必須（平文送信は行いません）。

## データ

- `admin_auth`: 管理者セッション（暗号化）
- `tenants` / `licenses` / `invoices`: 管理APIから取得したスナップショット
- `sync_state`: 対象ごとの取得時刻とエラー
- `sync_digest`: 前回同期との差分（新規・状態変化・消滅）
- `cancellations`: 解約予定・解約済み・撤回の記録（契約先、解約日、理由、メモ、登録者）
- `tenant_notes`: 契約先ごとの対応メモ（登録者・UTC時刻）
- `notification_state`: 最後に通知した内容の指紋と送信時刻（スロットル用）
- `schema_meta`: データ移行の適用済みフラグ

同期は「今すぐ同期」で全件を取り直します。取得に失敗した対象は前回の内容を残したままエラーを表示します。

### 時刻の扱い

管理APIとStripeはUTCを返し、CRM自身の記録もUTCで保存します（`crm_time.now_utc()`、`...Z` 付き）。
画面はすべて日本時間（JST）で表示し、正確な分が要る箇所はツールチップにUTCを出します。
期限間近・期限切れ・支払期限超過はJSTの暦日で判定し、期限通知メールと同じ基準に揃えます（ライセンス状態は次回同期時に更新）。
旧版はホストのローカル時刻で保存していたため、起動時に一度だけ
`main._migrate_local_timestamps()` がローカル時刻の行をUTCへ読み替えます（`schema_meta.timestamps_utc` で
二重実行を防止）。`crm_time.py` 以外で `datetime.now()` や `date.today()` を書くとテストが落ちます。

## API

すべてアプリのログインセッションが必要です。書き込み系は `X-CSRF-Token` も必要です。

- `GET /api/connection` / `POST /api/connection/start` / `GET /api/connection/poll` / `POST /api/connection/disconnect`
- `POST /api/sync`
- `GET /api/dashboard`
- `GET /api/tenants` / `GET /api/tenants/{id}`
- `GET /api/cancellations`（`status`, `tenant_id`）
- `POST /api/cancellations`（`tenant_id`, `effective_date`, `reason`, `note`）
- `POST /api/cancellations/{id}/status`（`scheduled` / `done` / `withdrawn`） / `DELETE /api/cancellations/{id}`
- `POST /api/tenants/{id}/notes`（`body`） / `DELETE /api/tenants/{id}/notes/{note_id}`
- `GET /api/licenses`（`q`, `state`, `tenant_id`, `page`, `limit`, `sort`）
- `GET /api/invoices`（`q`, `status`, `tenant_id`, `page`, `limit`, `sort`, `stripe`, `overdue`。`overdue=1` は発行済みかつ支払期限超過）
- `GET /api/search`（`q`, `limit`。契約先・ライセンス・請求書を横断）
- `GET /api/invoices/{id}/payments` / `POST /api/stripe/refresh`（読み取りのみ・最大20件）
- `GET /api/export/licenses.csv`（`q`, `state`, `tenant_id`）
- `GET /api/export/invoices.csv`（`q`, `status`, `tenant_id`, `stripe`, `overdue`。決済状態・失敗理由・更新時刻も出力）
- `GET /api/notifications` / `POST /api/notifications/test`
- `GET /api/production/health`（本番ノードの応答・レイテンシ、30秒キャッシュ）

## 制限事項

- 管理者SSOはブラウザとPasskeyが必要です。CLIだけでは完結しません。
- 管理セッションはサーバー側の有効期限（約30分）で失効します。失効後は再ログインしてください。
- TUTIの管理センターに対する書き込み操作は行いません。解約予定・対応メモのみCRM内に保存します。
- SQLite は単一プロセス向けです。

## テスト

```powershell
cd <このリポジトリをクローンしたディレクトリ>
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
```

管理APIはローカルの擬似サーバーに対して検証し、SSOはループバックのstate照合までを検証します（外部通信なし）。

画面は `tests/test_crm_ui.py` がヘッドレスEdge/Chromeで実際に操作して確認します（JST表示・並べ替え・検索パレット・
差分リンク・CSVリンク・解約登録と対応メモ・コンソールエラー）。ブラウザが無い環境では自動でスキップし、
`CRM_UI_E2E=0` で明示的に無効化できます。
