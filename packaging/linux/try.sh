#!/bin/sh
# Installs, updates and removes a package in a container with systemd. Needs Docker.
# Usage: packaging/linux/try.sh OLD_PACKAGE NEW_PACKAGE   (both .deb or both .rpm)
set -eu
[ $# = 2 ] || { sed -n 3p "$0"; exit 2; }
kind=${1##*.}
if [ "$kind" = deb ]; then
    base="FROM ubuntu:24.04
RUN apt-get update -qq && DEBIAN_FRONTEND=noninteractive apt-get install -y -qq systemd systemd-sysv >/dev/null"
else
    base="FROM fedora:43
RUN dnf install -y -q systemd >/dev/null"
fi
printf '%s\n' "$base" | docker build -q -t "telegrafpy-try-$kind" - >/dev/null
box=$(docker run -d --privileged "telegrafpy-try-$kind" /sbin/init)
trap 'code=$?; [ $code = 0 ] || docker exec "$box" journalctl -u telegrafpy --no-pager -n 40; docker rm -fv "$box" >/dev/null; exit $code' EXIT
docker cp -q "$1" "$box:/root/old.$kind"
docker cp -q "$2" "$box:/root/new.$kind"
docker exec -i -e kind="$kind" "$box" bash -s <<'IN'
set -eu
# "! command" does not stop a script with set -e, this does
no() { if "$@"; then echo "FAILED: should not be true: $*"; exit 1; fi; }
step() { echo "ok: $1"; }
wait_for() { for _ in $(seq 240); do if eval "$1"; then return; fi; sleep 0.5; done; echo "FAILED: $1"; exit 1; }
put() { if [ $kind = deb ]; then apt-get install -y -qq "$1" >/tmp/put.log 2>&1; else dnf install -y -q "$1" >/tmp/put.log 2>&1; fi || { cat /tmp/put.log; exit 1; }; }
version() { if [ $kind = deb ]; then dpkg-query -W -f '${Version}' telegrafpy; else rpm -q --qf '%{VERSION}' telegrafpy; fi; }
pid() { systemctl show -p MainPID --value telegrafpy; }
data=/var/lib/telegrafpy/telegrafpy_metrics.jsonl conf=/etc/telegrafpy/telegrafpy.toml
wait_for '[ -S /run/systemd/private ] && systemctl list-units >/dev/null 2>&1'

put /root/old.$kind
telegrafpy --version
no systemctl is-active -q telegrafpy
no systemctl is-enabled -q telegrafpy
step "installed, and waits for its configuration"

sed -i 's/^interval = .*/interval = 1/' $conf
systemctl enable --now telegrafpy
wait_for '[ -s $data ]'
[ "$(stat -c %U $data)" = telegrafpy ]
[ -s /var/log/telegrafpy/telegrafpy.log ]
step "runs as its own user and writes metrics"

old=$(version) before=$(pid)
put /root/new.$kind
[ "$(version)" != "$old" ]
grep -q '^interval = 1$' $conf
wait_for '[ "$(pid)" != 0 ] && [ "$(pid)" != '$before' ]'
lines=$(wc -l < $data)
wait_for '[ "$(wc -l < $data)" -gt '$lines' ]'
journalctl -u telegrafpy --no-pager > /tmp/journal
no grep -E "Traceback|code=killed|Failed with result" /tmp/journal
step "updated from $old to $(version): restarted, configuration kept"

if [ $kind = deb ]; then apt-get remove -y -qq telegrafpy >/dev/null 2>&1; else dnf remove -y -q telegrafpy >/dev/null 2>&1; fi
no systemctl is-active -q telegrafpy
no grep -qx telegrafpy /proc/[0-9]*/comm
[ ! -e /usr/bin/telegrafpy ]
[ ! -e /usr/lib/systemd/system/telegrafpy.service ]
[ -s $data ]
grep -q '^interval = 1$' $conf $conf.rpmsave 2>/dev/null || { echo "FAILED: changed configuration is gone"; exit 1; }
step "removed: stopped, configuration and data kept"

if [ $kind = deb ]; then
    apt-get purge -y -qq telegrafpy >/dev/null 2>&1
    [ ! -e $conf ]
    [ ! -e /var/lib/telegrafpy ]
    step "purged: nothing left"
fi
put /root/new.$kind
rm -f $data
systemctl start telegrafpy
wait_for '[ -s $data ]'
step "installed again"
IN
