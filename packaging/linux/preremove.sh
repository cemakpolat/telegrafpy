#!/bin/sh
# Before removing (.deb: "remove", .rpm: 0), but not before updating
set -e
if [ "$1" = remove ] || [ "$1" = 0 ]; then
    if [ -d /run/systemd/system ]; then systemctl disable --now telegrafpy || true; fi
fi
