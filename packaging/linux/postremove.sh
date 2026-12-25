#!/bin/sh
# Data and logs stay, except after "apt purge". The user stays too, so that nobody else gets its files
set -e
if [ "$1" = purge ]; then rm -rf /var/lib/telegrafpy /var/log/telegrafpy; fi
if [ -d /run/systemd/system ]; then systemctl daemon-reload; fi
