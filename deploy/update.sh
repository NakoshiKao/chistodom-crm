#!/usr/bin/env bash
# Обновление на сервере (от root, из папки с кодом): git pull && sudo bash deploy/update.sh
set -euo pipefail
APP=/opt/chistodom
cd "$(dirname "$0")/.."

rsync -a --delete --exclude .venv --exclude data --exclude .git --exclude .env ./ "$APP/"
chown -R chistodom:chistodom "$APP"
sudo -u chistodom "$APP/.venv/bin/pip" install -q -r "$APP/requirements.txt"
# Бэкап и миграции до перезапуска
sudo -u chistodom bash -c "cd $APP && set -a && . ./.env && .venv/bin/python scripts/backup.py --keep-days 14"
sudo -u chistodom bash -c "cd $APP && set -a && . ./.env && .venv/bin/python -c 'from app import create_app; create_app()'"
cp "$APP"/deploy/chistodom-{web,worker,backup}.service "$APP"/deploy/chistodom-backup.timer /etc/systemd/system/
systemctl daemon-reload
systemctl restart chistodom-web chistodom-worker
sleep 2
curl -fsS http://127.0.0.1:8000/healthz && echo "  <- OK"
