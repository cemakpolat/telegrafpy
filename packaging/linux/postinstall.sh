#!/bin/sh
# After installing and updating, for .deb and .rpm
set -e
getent passwd telegrafpy >/dev/null ||
    useradd --system --user-group --home-dir /var/lib/telegrafpy --shell /usr/sbin/nologin telegrafpy
if [ -d /run/systemd/system ]; then
    systemctl daemon-reload
    systemctl try-restart telegrafpy || true  # only if it is running
fi
if ! systemctl is-enabled --quiet telegrafpy 2>/dev/null; then
    echo "Edit /etc/telegrafpy/telegrafpy.toml, then run: systemctl enable --now telegrafpy"
fi
