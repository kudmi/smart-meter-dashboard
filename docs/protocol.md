# 通訊協定筆記（N52-2068／智控電儀）

以下是分析自己電表的 App 連線所整理的資料，供相容性用途參考。廠商隨時可能更改，本文件不保證正確。

## 連線

| 項目 | 值 |
| --- | --- |
| Broker | `broker1.wzxh.tech:1883`，一般 TCP，沒有 TLS |
| 協定 | App 用 MQTT 3.1（MQIsdp）；電表本身用 MQTT 3.1.1 |
| 使用者名稱 | 裝置 ID（32 位十六進位） |
| 密碼 | 32 位十六進位，每台電表不同，與 App 帳號密碼無關 |
| Client ID | App：`mobile-<裝置 ID>`；電表：`<裝置 ID>` |

## 主題

| 方向 | 主題 | 內容 |
| --- | --- | --- |
| App → 電表 | `<型號>/<裝置 ID>/property/set` | JSON 指令 |
| 電表 → App | `hex/realtime/<型號>/<裝置 ID>/property/post` | 36 bytes 即時數據 |
| 電表 → 雲端 | `hex/<型號>/<裝置 ID>/property/post` | 連線時送出 10、19 bytes 訊息（內容未解析） |

型號例如 `N52-2068-12F-4M`。

## 要求即時數據

對 `property/set` 發布：

```json
{"cmd":"realtime","local":0,"token":""}
```

電表之後大約每 6 秒回報一次；即時模式只會維持一段時間，所以 App 每 25 秒左右重送一次。

## 即時數據格式（36 bytes）

| Bytes | 欄位 | 型別 | 單位 |
| --- | --- | --- | --- |
| 0–5 | 電表 MAC（App 裡的序號） | 6 bytes | — |
| 6–7 | 封包類型，固定 `02 02` | 2 bytes | — |
| 8–11 | 視在功率 | float32 LE | VA |
| 12–15 | 有功功率 | float32 LE | W |
| 16–19 | 電流 | float32 LE | A |
| 20–23 | 電壓 | float32 LE | V |
| 24–27 | 功率因數 | float32 LE | 0–1 |
| 28–31 | 頻率 | float32 LE | Hz |
| 32–35 | 累積電能 | float32 LE | kWh |

Python：`struct.unpack("<6s2s7f", payload)`。驗算：電壓 × 電流 ≈ 視在功率；有功功率 ÷ 視在功率 ≈ 功率因數。

## 歷史數據

App 的歷史圖表走另一組 HTTPS API（`api.wzxh.tech`），格式未分析，本專案改用手動匯入。
