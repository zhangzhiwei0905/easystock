#!/usr/bin/env bash
# 为你的域名申请 Let's Encrypt HTTPS 证书并开启 WebSocket 转发。
# 使用前请确保已添加 DNS A 记录：<YOUR_DOMAIN> -> <YOUR_SERVER_IP>
set -euo pipefail

SCRIPT_DIR=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
BASE_DIR=$(CDPATH= cd -- "$SCRIPT_DIR/.." && pwd)
WEBROOT="/var/www/certbot/easystock"
DOMAIN="${DOMAIN:-easystock.example.com}"

mkdir -p "$WEBROOT"

if [ ! -f "/etc/letsencrypt/live/${DOMAIN}/fullchain.pem" ]; then
  echo "==> 为 ${DOMAIN} 申请 Let's Encrypt 证书..."
  cat >/etc/nginx/conf.d/easystock.conf <<EOF
server {
    listen 80;
    listen [::]:80;
    server_name ${DOMAIN};
    location ^~ /.well-known/acme-challenge/ {
        root ${WEBROOT};
    }
    location / {
        return 200 'easystock acme ready';
    }
}
EOF
  nginx -t && systemctl reload nginx
  certbot certonly --webroot -w "$WEBROOT" -d "$DOMAIN" --non-interactive --agree-tos --register-unsafely-without-email
fi

sed "s/easystock\.example\.com/${DOMAIN}/g" "${BASE_DIR}/deploy/nginx-easystock.conf" > /etc/nginx/conf.d/easystock.conf

nginx -t && systemctl reload nginx
echo "==> ${DOMAIN} Nginx 与 WebSocket 配置完成"
