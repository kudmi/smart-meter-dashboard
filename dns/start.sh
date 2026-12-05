#!/bin/sh
# 小型 DNS：只把 broker1.wzxh.tech 指向這台主機（HOST_IP），其他網址照常轉給外面的 DNS。
set -e
HOST_IP=$(printf %s "${HOST_IP:-}" | tr -d '\r\n ')
UPSTREAM=$(printf %s "${UPSTREAM_DNS:-1.1.1.1 8.8.8.8}" | tr -d '\r' | tr ',' ' ')

if [ -z "$HOST_IP" ]; then
  echo "錯誤：.env 沒有設定 HOST_IP（這台主機的區網 IP），DNS 不啟動。"
  while true; do sleep 3600; done
fi

{
  echo "no-resolv"
  echo "no-hosts"
  echo "cache-size=1000"
  echo "log-facility=-"
  for s in $UPSTREAM; do echo "server=$s"; done
  echo "address=/broker1.wzxh.tech/$HOST_IP"
} > /tmp/dnsmasq.conf

echo "本機 DNS：broker1.wzxh.tech → $HOST_IP；其他網址轉給 $UPSTREAM"
exec dnsmasq -k --conf-file=/tmp/dnsmasq.conf
