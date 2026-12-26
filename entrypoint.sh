#!/bin/bash
set -e

# Apply schema changes before accepting login or ADMS requests. In particular,
# this creates accounts_staffscanneridentity on production databases.
echo "Applying database migrations..."
python manage.py migrate --noinput
python manage.py showmigrations accounts staff

# Start the Telegram bot in the background
echo "Starting Telegram bot..."
python manage.py run_telegram_bot &

# Start the web server (foreground — keeps the container alive)
echo "Starting Gunicorn..."
exec gunicorn --bind 0.0.0.0:${PORT:-8001} --workers 3 --threads 4 core.wsgi:application
