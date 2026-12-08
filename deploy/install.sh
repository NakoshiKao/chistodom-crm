#!/usr/bin/env bash
# Первичная установка на чистый Ubuntu 24.04 или новее (запускать от root из папки с кодом: sudo bash deploy/install.sh crm.example.de)
set -euo pipefail
DOMAIN="${1:?Укажите домен: sudo bash deploy/install.sh crm.example.de}"
APP=/opt/chistodom
DATA=/var/lib/chistodom

apt-get update
apt-get install -y nginx certbot python3-certbot-nginx sqlite3 tzdata rsync ufw curl
timedatectl set-timezone Europe/Berlin

# Python 3.12 (как в ТЗ). В Ubuntu 24.04 он в пакетах; в более новых — ставим через uv (официальные сборки Python)
if apt-cache show python3.12-venv >/dev/null 2>&1; then
  apt-get install -y python3.12 python3.12-venv
  PY=python3.12
else
  command -v uv >/dev/null || curl -LsSf https://astral.sh/uv/install.sh | env UV_INSTALL_DIR=/usr/local/bin UV_NO_MODIFY_PATH=1 sh
  export UV_PYTHON_INSTALL_DIR=/opt/python
  uv python install 3.12
  PY="$(uv python find 3.12)"
fi
echo ">>> Python: $($PY --version)"

# Маленькому серверу (1 ГБ памяти) — файл подкачки, чтобы установка библиотек и пики нагрузки не упирались в память
if [ "$(swapon --noheadings | wc -l)" -eq 0 ] && [ "$(awk '/MemTotal/ {print $2}' /proc/meminfo)" -lt 2000000 ]; then
  fallocate -l 1G /swapfile && chmod 600 /swapfile && mkswap /swapfile && swapon /swapfile
  grep -q '^/swapfile' /etc/fstab || echo '/swapfile none swap sw 0 0' >> /etc/fstab
fi

# Брандмауэр: наружу открыты только SSH и веб
ufw allow OpenSSH
ufw allow 'Nginx Full'
ufw --force enable

id chistodom >/dev/null 2>&1 || useradd --system --home "$APP" --shell /usr/sbin/nologin chistodom
mkdir -p "$APP" "$DATA"
rsync -a --exclude .venv --exclude data --exclude .git ./ "$APP/"
[ -x "$APP/.venv/bin/python" ] || "$PY" -m venv "$APP/.venv"
"$APP/.venv/bin/pip" install --upgrade pip
"$APP/.venv/bin/pip" install -r "$APP/requirements.txt"

if [ ! -f "$APP/.env" ]; then
  cat > "$APP/.env" <<EOF
SECRET_KEY=$(python3 -c 'import secrets; print(secrets.token_hex(32))')
DATA_DIR=$DATA
BASE_URL=https://$DOMAIN
TELEGRAM_BOT_TOKEN=
BEHIND_PROXY=1
SESSION_COOKIE_SECURE=1
EOF
  echo ">>> Впишите токен бота в $APP/.env (TELEGRAM_BOT_TOKEN=...)"
fi
chmod 600 "$APP/.env"
chown -R chistodom:chistodom "$APP" "$DATA"

echo 'limit_req_zone $binary_remote_addr zone=chistodom_form:10m rate=10r/m;' > /etc/nginx/conf.d/chistodom-limits.conf
sed "s/crm.example.de/$DOMAIN/g" "$APP/deploy/nginx.conf" > /etc/nginx/sites-available/chistodom
ln -sf /etc/nginx/sites-available/chistodom /etc/nginx/sites-enabled/chistodom
rm -f /etc/nginx/sites-enabled/default
nginx -t && systemctl reload nginx

# Миграции — один раз до запуска сервисов (иначе их одновременно начнут все процессы gunicorn)
sudo -u chistodom bash -c "cd $APP && set -a && . ./.env && .venv/bin/python -c 'from app import create_app; create_app()'"

cp "$APP"/deploy/chistodom-{web,worker,backup}.service "$APP"/deploy/chistodom-backup.timer /etc/systemd/system/
systemctl daemon-reload
systemctl enable --now chistodom-web chistodom-worker chistodom-backup.timer

certbot --nginx -d "$DOMAIN" --redirect --agree-tos --register-unsafely-without-email || \
  echo ">>> certbot не смог получить сертификат: проверьте DNS-запись домена и запустите certbot ещё раз"

echo ">>> Создайте владельца:  sudo -u chistodom bash -c 'cd $APP && set -a && . ./.env && .venv/bin/flask --app wsgi create-admin'"
