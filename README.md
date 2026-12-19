# 充電樁空樁監看

監看台南「台灣國際充電站（民生路停車場，民生路二段 392 號）」4 支 J1772 慢充的即時狀態，
台北時間週一到週五 07:00～12:00、每 15 分鐘讀一次交通部 TDX，空樁數有變化時用 Bark 推播到 iPhone（ntfy 當備用）。

- workflow：`.github/workflows/ev-charger.yml`
- 腳本：`watch.py`（只用 Python 標準函式庫）

## 什麼時候會通知

| 狀況 | 通知 |
|---|---|
| 今天第一次讀到有空樁，或從 0 支變成 1 支以上 | 有空樁了（高優先） |
| 有空樁時支數改變（例如 2 → 1） | 空樁變成 N 支 |
| 從有空樁變成 0 支 | 空樁被用走了（低優先） |
| TDX 連續 3 次讀不到 | 監看讀不到資料（一次） |

## 設定

1. iPhone 安裝 Bark App，打開後複製它給的裝置金鑰（網址 `https://api.day.app/` 後面那一串）。
2. Settings → Secrets and variables → Actions → New repository secret，加三個：

| 名稱 | 內容 |
|---|---|
| `TDX_CLIENT_ID` | TDX 會員中心 → 資料服務 → API 金鑰 的 Client Id |
| `TDX_CLIENT_SECRET` | 同上的 Client Secret |
| `BARK_KEY` | Bark 的裝置金鑰（不要寫進程式，repo 是公開的） |

3. Actions → ev-charger → Run workflow（勾著「只讀一次並送測試通知」），手機應收到一則目前狀態。

「有空樁了」用 Bark 的時效性通知（timeSensitive），專注模式下也會跳出來。

沒有 `BARK_KEY` 或 Bark 送失敗時，改送到 ntfy 主題 `ev-minsheng-970c4b4e88b6bcaf`（`watch.py` 的 `DEFAULT_TOPIC`，repo 公開，誰都能訂閱）。可另外加 secret `NTFY_TOPIC` 換成別的主題。

## 額度

TDX 免費的基礎會員每月 3 點，充電樁 API 1 點 = 1,500 次，約 4,500 次／月，超過 105% 當月停用。
每 15 分鐘 × 5 小時 ≈ 21 次／天、約 650 次／月，遠低於免費額度（約 4,500 次／月）。間隔最短不要低於 2 分鐘。
本 repo 是公開的，GitHub Actions 不計分鐘數。

## 狀態碼（TDX 文件）

`ConnectorStatus`：1 可使用閒置、2 佔用或充電中、3 異常故障。

## 每天準時啟動（cron-job.org）

GitHub 內建排程常晚好幾小時，所以主要靠 cron-job.org 觸發，GitHub 排程只當備援。

1. GitHub token：Fine-grained token 的 Repository access 加入 ev-charge-watch，Actions 設 Read and write。
2. cron-job.org 新增工作：
   - URL：`https://api.github.com/repos/t3dtim/ev-charge-watch/actions/workflows/ev-charger.yml/dispatches`
   - 排程：週一到週五 06:50，時區 Asia/Taipei
   - Request method：POST
   - Headers：`Authorization: Bearer <token>`、`Accept: application/vnd.github+json`
   - Request body：`{"ref":"main","inputs":{"test":"false"}}`
   - 存好後按 TEST RUN，回應 204 代表成功。
