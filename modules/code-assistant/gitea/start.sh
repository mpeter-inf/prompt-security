#!/bin/sh
# Prepares Gitea (database migrations + admin user) and starts the web server.
# Runs after the image's docker-setup.sh (entrypoint), as the unprivileged git user.
set -e
gitea -c "$GITEA_APP_INI" migrate >/dev/null
gitea -c "$GITEA_APP_INI" admin user create --admin --username "$GITEA_ADMIN_USER" \
  --password "$GITEA_ADMIN_PASSWORD" --email "$GITEA_ADMIN_USER@acme.example.com" --must-change-password=false >/dev/null 2>&1 \
  || gitea -c "$GITEA_APP_INI" admin user change-password --username "$GITEA_ADMIN_USER" \
       --password "$GITEA_ADMIN_PASSWORD" --must-change-password=false >/dev/null
exec gitea -c "$GITEA_APP_INI" web
