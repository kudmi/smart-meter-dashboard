#!/usr/bin/env python3
"""從 PCAPdroid 錄到的封包檔找出智控電儀電表的連線資訊（裝置 ID、密碼、型號）。

用法：
    python find_credentials.py 錄到的檔案.pcap

只用 Python 內建模組，不需要安裝任何套件。結果只會顯示在你的電腦上，不會上傳到任何地方。
原理：App 連到 broker1.wzxh.tech:1883 時用的是未加密的 MQTT，登入封包（CONNECT）裡就有
裝置 ID 與密碼；訂閱的主題 hex/realtime/<型號>/<裝置 ID>/property/post 裡有型號。
"""
from __future__ import annotations

import re
import sys

PROTOCOLS = (b"\x00\x06MQIsdp", b"\x00\x04MQTT")
HEX32 = re.compile(rb"^[0-9a-fA-F]{32}$")
TOPIC = re.compile(rb"hex/realtime/([A-Za-z0-9._-]{3,40})/([0-9a-fA-F]{32})/property/post")


def read_str(buf: bytes, pos: int) -> tuple[bytes, int]:
    n = int.from_bytes(buf[pos:pos + 2], "big")
    return buf[pos + 2:pos + 2 + n], pos + 2 + n


def connects(data: bytes):
    """找出所有 MQTT CONNECT 封包，回傳 (client_id, username, password)。"""
    for proto in PROTOCOLS:
        start = 0
        while (i := data.find(proto, start)) >= 0:
            start = i + 1
            try:
                pos = i + len(proto)
                flags = data[pos + 1]
                pos += 4  # protocol level, flags, keep-alive
                client_id, pos = read_str(data, pos)
                if flags & 0x04:  # will topic + will message
                    _, pos = read_str(data, pos)
                    _, pos = read_str(data, pos)
                user = pw = b""
                if flags & 0x80:
                    user, pos = read_str(data, pos)
                if flags & 0x40:
                    pw, pos = read_str(data, pos)
                yield client_id, user, pw
            except IndexError:
                continue


def main() -> int:
    if len(sys.argv) != 2:
        print(__doc__)
        return 1
    data = open(sys.argv[1], "rb").read()

    found = {}
    for cid, user, pw in connects(data):
        if HEX32.match(user) and HEX32.match(pw):
            found[(user.decode(), pw.decode())] = cid.decode(errors="replace")
    models = {}
    for m in TOPIC.finditer(data):
        models[m.group(2).decode().lower()] = m.group(1).decode()

    if not found:
        print("找不到電表的登入資訊。請確認：")
        print("  1. PCAPdroid 有選智控電儀 App，並在錄製期間打開電表的即時數據頁面")
        print("  2. 錄製前先把 App 完全關掉再重新打開，這樣才會錄到登入那一刻")
        print("  3. 儲存的是 .pcap 檔")
        return 2

    for (user, pw), cid in found.items():
        model = models.get(user.lower(), "N52-2068-12F-4M")
        print(f"# 找到電表（App 連線名稱 {cid}）")
        print("# 把下面三行貼到 .env，並把 SOURCE 改成 wzxh")
        print(f"WZXH_DEVICE_ID={user}")
        print(f"WZXH_PASSWORD={pw}")
        print(f"WZXH_MODEL={model}")
        print()
    print("提醒：這組資料等於電表的鑰匙，不要分享或上傳。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
