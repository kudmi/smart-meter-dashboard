#!/bin/sh
# 啟動本機 MQTT。若 .env 設了 CLOUD_BRIDGE=1，且有裝置 ID 與密碼，
# 就自動用電表的身分橋接到廠商雲端，讓手機 App 照常可用。
set -e
mkdir -p /tmp/mqtt.d
rm -f /tmp/mqtt.d/*.conf

ID=$(printf %s "${WZXH_DEVICE_ID:-}" | tr -d '\r\n ')
PW=$(printf %s "${WZXH_PASSWORD:-}" | tr -d '\r\n ')
MODEL=$(printf %s "${WZXH_MODEL:-N52-2068-12F-4M}" | tr -d '\r\n ')
CLOUD=$(printf %s "${WZXH_CLOUD_ADDRESS:-121.43.144.126:1883}" | tr -d '\r\n ')
BRIDGE=$(printf %s "${CLOUD_BRIDGE:-0}" | tr -d '\r\n ')

if [ "$BRIDGE" = "1" ] && [ -n "$ID" ] && [ -n "$PW" ]; then
  cat > /tmp/mqtt.d/bridge.conf <<CONF
connection wzxh-cloud
address $CLOUD
bridge_protocol_version mqttv311
try_private false
cleansession true
notifications false
start_type automatic
restart_timeout 10 300
keepalive_interval 60
remote_clientid $ID
remote_username $ID
remote_password $PW
topic hex/# out 0
topic $MODEL/$ID/# in 0
CONF
  chmod 644 /tmp/mqtt.d/bridge.conf
  echo "雲端橋接：開啟（$CLOUD）"
else
  echo "雲端橋接：關閉"
fi

exec mosquitto -c /broker/mosquitto.conf
