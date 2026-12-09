"""Фоновый процесс CRM: отправка уведомлений в Telegram, напоминания, сводки, приём команд бота.

Запуск:  python worker.py          — работает постоянно (на сервере — systemd-сервис chistodom-worker)
         python worker.py --once   — один проход очереди и напоминаний (для проверки)
"""
import argparse
import contextlib
import logging
import threading
import time

from apscheduler.schedulers.blocking import BlockingScheduler

from app import create_app, jobs
from app.db import connect
from app.telegram import TelegramError
from app.timeutil import TZ

log = logging.getLogger("worker")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--once", action="store_true")
    args = parser.parse_args()

    app = create_app()
    token = app.config["TELEGRAM_BOT_TOKEN"]
    db_path = app.config["DATABASE"]
    log_dir = app.config["LOG_DIR"]

    def run(fn, *a):
        def job():
            conn = connect(db_path)
            try:
                with app.app_context():
                    result = fn(conn, *a)
                    if result:
                        log.info("%s: %s", fn.__name__, result)
            except Exception:
                log.exception("job %s failed", fn.__name__)
            finally:
                conn.close()
        return job

    if args.once:
        run(jobs.check_reminders)()
        run(jobs.flush_outbox, token, log_dir)()
        run(jobs.flush_email)()
        return

    if token:
        run(jobs.remember_bot_username, token)()
        run(jobs.set_bot_commands, token)()
        threading.Thread(target=_poll_forever, args=(app, db_path, token), daemon=True).start()
    else:
        log.warning("TELEGRAM_BOT_TOKEN is empty: messages go to %s", log_dir / "telegram.log")

    sched = BlockingScheduler(timezone=TZ)
    sched.add_job(run(jobs.flush_outbox, token, log_dir), "interval", seconds=5, max_instances=1, coalesce=True)
    sched.add_job(run(jobs.check_reminders), "interval", seconds=30, max_instances=1, coalesce=True)
    sched.add_job(run(jobs.master_digest), "cron", hour=18, minute=0, misfire_grace_time=3600, coalesce=True)
    sched.add_job(run(jobs.owner_summary), "cron", hour=9, minute=0, misfire_grace_time=3600, coalesce=True)
    sched.add_job(run(jobs.flush_email), "interval", seconds=60, max_instances=1, coalesce=True)
    sched.add_job(run(jobs.client_reminders), "cron", hour=18, minute=0, misfire_grace_time=3600, coalesce=True)
    log.info("worker started")
    with contextlib.suppress(KeyboardInterrupt, SystemExit):
        sched.start()


def _poll_forever(app, db_path, token):
    while True:
        conn = connect(db_path)
        try:
            with app.app_context():
                jobs.poll_updates(conn, token)
        except TelegramError as exc:
            log.warning("getUpdates: %s", exc)
            time.sleep(10)
        except Exception:
            log.exception("polling failed")
            time.sleep(10)
        finally:
            conn.close()


if __name__ == "__main__":
    main()
