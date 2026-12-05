# 智慧電表儀表板（非官方）

> 適用「智控電儀／智能儀表」App 的 WiFi 智慧電表（例如 N52-2068 單相 DIN 電表）。
> 本專案為個人開發的**非官方**工具，與電表及 App 廠商無任何關係。

把家裡的智慧電表變成一個可以在手機、電腦打開的網頁儀表板：即時功率、每日／每月用電、台電電價試算、用電過高提醒。
跑在任何可以執行 Docker 的機器上（Synology／QNAP NAS、樹莓派、一般電腦）。

![桌面版畫面](docs/screenshots/screenshot-desktop.png)

## 功能

- **即時數值**：功率、電壓、電流、功率因數、頻率、電表累積度數（約每 6 秒更新）
- **即時功率曲線**：15 分／1 時／6 時／24 時
- **用電統計**：日（每小時）、月（每天）、年（每月），並和前一期同期比較
- **台電電費估算**：累進費率、簡易型時間電價二段式／三段式、固定單價，自動判斷夏月、尖離峰與假日，預估月底電費
- **方案比較**：用你實際的每小時用電，同時試算三種台電方案，看哪種最省
- **提醒**：用電過高、電表離線、電費超過預算；可推播到手機（ntfy 或 Telegram）
- **匯入 App 歷史**：把 App 上看到的每月／每日度數貼進來，補齊過去的統計
- **基礎負載、碳排估算、CSV 匯出、深色模式**，手機可「加入主畫面」當 App 用
- **進階：不依賴廠商雲端**：讓電表改連到你家，廠商雲端關閉也能繼續用

---

## 安裝前準備

| 需要 | 說明 |
| --- | --- |
| 電表 | 已經用「智控電儀」App 設定好 WiFi、App 裡看得到即時數據 |
| 一台一直開著、可以跑 Docker 的機器 | Synology NAS（Container Manager）、QNAP（Container Station）、樹莓派、Windows／Mac（Docker Desktop）、Linux 都可以 |
| 一支 Android 手機 | 只在第一步用一次，用來取得電表的連線密碼。iPhone 沒辦法錄封包，可以借一支 Android 手機登入同一個 App 帳號 |
| 一台電腦 | 用來執行一個小工具（需要 [Python 3](https://www.python.org/downloads/)，安裝時勾選「Add Python to PATH」） |

---

## 第 1 步：取得電表的裝置 ID 與密碼

儀表板要用電表自己的「裝置 ID」和「密碼」連線。這兩個值 App 不會直接顯示，但 App 連線時是未加密的，所以可以用 PCAPdroid 錄下來，再用本專案附的小工具找出來。整個過程不需要 root。

1. Android 手機從 Google Play 安裝 **PCAPdroid**。
2. 打開 PCAPdroid：
   - 「目標 App（Target apps）」選 **智控電儀**。
   - 「傾印模式（Dump mode）」選 **PCAP 檔案**。
3. 先把智控電儀 App **完全關掉**（從最近使用的 App 滑掉）。
4. 在 PCAPdroid 按 **開始**（第一次會要求建立 VPN，按允許）。
5. 打開智控電儀 App，點進你的電表，停在**即時數據**頁面等 30 秒。
6. 回到 PCAPdroid 按 **停止**，把 `.pcap` 檔存下來，傳到電腦（例如用 Google Drive、LINE Keep 或 USB）。
7. 在電腦上執行（把檔名換成你的）：

   ```
   python tools/find_credentials.py PCAPdroid_xx_xx_xx.pcap
   ```

   會印出類似這樣的三行，等一下要貼到設定檔：

   ```
   WZXH_DEVICE_ID=0123456789abcdef0123456789abcdef
   WZXH_PASSWORD=fedcba9876543210fedcba9876543210
   WZXH_MODEL=N52-2068-12F-4M
   ```

> 這組 ID 和密碼等於電表的鑰匙，**不要分享、不要上傳**。小工具只在你的電腦上執行，不會連網。
> 如果電表重新配網、在 App 重新綁定或恢復出廠設定，密碼可能會變，屆時重做一次這一步即可。

---

## 第 2 步：下載與設定

1. 下載本專案：GitHub 頁面上按 **Code → Download ZIP**，解壓縮。
2. 把 `.env.example` 複製一份，改名成 **`.env`**（注意前面有一點，沒有副檔名）。
3. 用記事本打開 `.env`：
   - `SOURCE=mock` 改成 `SOURCE=wzxh`
   - 貼上第 1 步得到的 `WZXH_DEVICE_ID`、`WZXH_PASSWORD`、`WZXH_MODEL`

> 想先看看畫面長怎樣？`SOURCE=mock` 不用改，會顯示模擬數據。之後改成 `wzxh` 時，模擬的歷史資料會自動清掉。

---

## 第 3 步：啟動

### Synology NAS（DSM 7.2 以上）

1. **套件中心** 安裝 **Container Manager**。
2. 用 **File Station** 在 `docker` 共用資料夾建立 `smart-meter-dashboard`，把整個專案資料夾的內容（包含 `.env`）上傳進去。
3. **Container Manager → 專案 → 新增**：
   - 專案名稱：`smart-meter-dashboard`
   - 路徑：剛剛的 `docker/smart-meter-dashboard`
   - 來源：「使用現有的 docker-compose.yml」
   - 一路下一步，它會自動建置並啟動（第一次約 2～5 分鐘）。
4. 瀏覽器打開 `http://NAS的IP:8080`。

### QNAP NAS

**Container Station → 應用程式 → 建立**，把 `docker-compose.yml` 內容貼上，並把專案資料夾放到對應路徑；或用 SSH 依下方「一般 Docker」方式。

### 樹莓派／Linux／Windows／Mac（Docker Desktop）

在專案資料夾開終端機：

```
docker compose up -d --build
```

瀏覽器打開 `http://這台機器的IP:8080`（同一台電腦就用 `http://localhost:8080`）。

---

## 使用與設定

儀表板右上角 ⚙：

| 項目 | 說明 |
| --- | --- |
| 電表名稱 | 顯示在左上角 |
| 計價方式 | 累進費率／簡易型時間電價二段式／三段式／固定單價 |
| 固定每度單價 | 選「固定單價」時使用（例如租屋按度計費） |
| 離峰日 | 時間電價用。週六日自動算離峰；國定假日填 `MM-DD`，農曆節日填 `YYYY-MM-DD` |
| 功率提醒門檻／持續分鐘 | 例如 3000 W 持續 2 分鐘就提醒 |
| 每月電費預算 | 預估超過就提醒，0 = 不提醒 |

- **匯入 App 歷史用電**：儀表板只會從開始運作那一刻記錄。過去的資料可以在 App 的用電統計看每月／每日度數，照 `2026-03 344.29` 或 `2026-12-04 23.53` 的格式貼進「匯入 App 歷史用電」。
- **資料位置**：所有紀錄存在 `data/meter.db`，備份這個資料夾即可（Synology 可用 Hyper Backup）。
- **頁尾**會顯示版本號與資料來源（雲端或本機 MQTT）。

### 手機推播（選用）

- **ntfy**（最簡單）：手機裝 ntfy App，訂閱一個只有你知道的主題名稱（例如一串亂碼）；`.env` 填 `NTFY_URL=https://ntfy.sh/你的主題名稱`。
- **Telegram**：找 @BotFather 建立 bot 取得 token，填 `TELEGRAM_BOT_TOKEN` 和 `TELEGRAM_CHAT_ID`。

改完 `.env` 要讓設定生效：Synology 是「專案 → 停止 → 啟動」，一般 Docker 是 `docker compose up -d`。可在 ⚙ 按「傳送測試通知」確認。

### 出門在外怎麼看

建議用 **[Tailscale](https://tailscale.com)**（免費）：主機和手機都安裝並登入同一個帳號，手機就能用 `http://主機的Tailscale名稱:8080` 連回家，不用在路由器開 port。Synology 可直接在套件中心安裝 Tailscale。

如果一定要用公開網址（反向代理 + DDNS），請務必在 `.env` 設定 `DASHBOARD_PASSWORD`。

### 更新到新版本

1. 下載新版，把 `app`、`static` 資料夾覆蓋過去（`.env` 和 `data` 不要動）。
2. 重新啟動：Synology「專案 → 停止 → 啟動」；一般 Docker `docker compose restart`。
3. 如果新版的 `Dockerfile`、`requirements.txt` 或 `docker-compose.yml` 有改，改成重新建置：Synology「專案 → 停止 → 建置」；一般 Docker `docker compose up -d --build`。
4. 看頁尾版本號是否更新；瀏覽器可按 Ctrl+F5 強制重新整理。

---

## 進階：不依賴廠商雲端（本機 MQTT）

預設的資料路徑是「電表 → 廠商雲端 → 儀表板」。如果擔心廠商哪天關閉雲端，可以讓電表改連到你家的主機，路徑變成「電表 → 本機 MQTT → 儀表板」，全程在區網內。

原理：電表是用網址 `broker1.wzxh.tech` 找伺服器，而且連線沒有加密。只要家裡的 DNS 把這個網址指向你的主機，電表就會連到主機上的 MQTT 伺服器（本專案已內建，預設不啟動）。電表本身不用改任何設定，隨時可以還原。

> 需要能設定 DNS：路由器的自訂 DNS 紀錄、Pi-hole（Local DNS Records）、AdGuard Home（DNS rewrites）、Synology DNS Server、企業級防火牆等都可以。
> 如果主機上已經有其他程式佔用 1883 埠（例如 Home Assistant 的 Mosquitto），這個方法需要另外調整。

1. **固定主機的 IP**（多數 NAS 本來就是）。
2. **新增一筆本機 DNS 紀錄（A 紀錄）**：讓家裡查 `broker1.wzxh.tech` 時，回答你主機的 IP，而不是廠商雲端的 IP。
   這**不是**「DNS 轉發」：轉發是把查詢交給另一台 DNS 伺服器處理；這裡要的是「這個網址直接回答這個 IP」。各種設備的叫法不同：

   | 設備 | 功能名稱 |
   | --- | --- |
   | 一般家用路由器 | 自訂 DNS 紀錄、Host 對應、靜態 DNS、DNS 覆寫（不是每台都有） |
   | Pi-hole | Local DNS → DNS Records |
   | AdGuard Home | 過濾器 → DNS 重寫（DNS rewrites） |
   | Synology DNS Server | 區域 → 新增主要區域 `broker1.wzxh.tech`，再新增 A 紀錄 |
   | Zyxel USG／ATP（Nebula） | 防火牆 → 防火牆設定 → DNS → 位址記錄 |
   | pfSense／OPNsense | pfSense：DNS Resolver → Host Overrides；OPNsense：Unbound DNS → Overrides |

   填法都一樣：網址 `broker1.wzxh.tech`，IP 填主機的區網 IP。只加這一筆，不要把整個 `wzxh.tech` 都導過來（App 的歷史圖表還要用 `api.wzxh.tech`）。
   另外要確認電表拿到的 DNS 伺服器就是這台（通常由路由器 DHCP 發送）。在電腦上執行 `nslookup broker1.wzxh.tech 你的DNS伺服器IP`，回答是主機 IP 就對了。

3. **防火牆**：如果電表在隔離的 IoT 網段／VLAN，要允許「電表 → 主機 TCP 1883」。建議先在 DHCP 給電表固定 IP，規則只開這一條。
4. **啟用本機 MQTT**：`.env` 加上

   ```
   COMPOSE_PROFILES=local
   WZXH_HOST=meter-mqtt
   ```

   然後重新建置（Synology「專案 → 停止 → 建置」；一般 Docker `docker compose up -d --build`）。
5. **讓電表重新連線**：重開 WiFi 路由器／AP，或在路由器把電表踢下線。
6. **確認**：看 `meter-mqtt` 容器的日誌，出現 `New client connected ... as <你的裝置 ID>`（不是 `mobile-` 開頭的那個）就代表電表連進來了。儀表板頁尾會顯示「資料來源：本機 MQTT」。
7. **（建議）開啟雲端橋接**：這時電表已不在雲端，手機 App 會顯示離線。`.env` 加上 `CLOUD_BRIDGE=1` 再重新啟動，主機會用電表的身分把數據轉送到雲端，App 就恢復正常；雲端哪天關閉也不影響家裡。

   > 一定要先完成第 6 步再開橋接。電表還連在雲端時開橋接，兩邊會用同一個身分互搶連線。

**還原**：刪除 DNS 紀錄、讓電表重新連線，並從 `.env` 拿掉上面加的幾行後重新建置。

---

## 疑難排解

| 狀況 | 處理方式 |
| --- | --- |
| 畫面上方顯示「模擬數據」 | `.env` 的 `SOURCE` 還是 `mock` |
| 顯示「連不上 broker1.wzxh.tech」 | 主機無法連外網，或 DNS 有問題 |
| 顯示「已連上但還沒收到電表數據」 | 裝置 ID／密碼／型號不對，或電表本身離線（先確認 App 看得到即時數據） |
| 手機 App 和儀表板互相影響 | 兩者用不同的連線名稱，可同時使用；若有問題重啟容器 |
| 用電量和台電帳單有差 | 電表只量它所在的迴路；台電抄表日也不一定是月初 |
| 想看電表送來的原始資料 | 開 `http://主機:8080/api/debug/mqtt` |

---

## 運作原理

通訊格式與每個欄位的意義見 [docs/protocol.md](docs/protocol.md)。

- `app/main.py`：FastAPI 伺服器。背景讀取電表，存進 SQLite（原始資料保留 30 天，每小時彙總永久保留），並提供 API 與網頁。
- `app/sources/`：資料來源。`wzxh.py` 是智控電儀電表，`mock.py` 是模擬電表，`mqtt.py`、`http_json.py` 是通用介面（可接其他電表）。
- `app/tariff.py`：台電電價表。電價調整時改這裡。
- `static/`：前端（純 HTML／JS + Chart.js，不需建置）。
- `broker/`：選用的本機 MQTT 伺服器與雲端橋接。
- `tools/find_credentials.py`：從封包找出電表的連線資訊。

本機開發：

```
pip install -r requirements.txt
DATA_DIR=./data uvicorn app.main:app --reload --port 8080
```

## 免責聲明

- 本專案為非官方、非商業的個人專案，與電表製造商及「智控電儀」App 開發者沒有任何關係，也未獲其授權或背書。文中提及的產品與服務名稱屬於其各自的權利人。
- 本專案只透過分析**使用者自己設備**的網路通訊來達成相容，不包含廠商 App 的任何程式碼。請只用在你自己擁有的電表上。
- 使用前請自行確認是否符合 App 的使用條款。廠商可能隨時變更通訊方式，導致本專案無法使用。
- 電費為估算值，實際以台電帳單為準。作者不對使用本專案造成的任何損失負責。

## 授權

[MIT License](LICENSE)。第三方元件見 [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md)。
