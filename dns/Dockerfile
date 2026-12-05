FROM alpine:3.20
RUN apk add --no-cache dnsmasq
COPY start.sh /start.sh
ENTRYPOINT ["/bin/sh", "/start.sh"]
