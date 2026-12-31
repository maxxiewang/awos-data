#!/bin/sh
set -eu
cd "$(dirname "$0")"
if [ "${AWOS_LID:-1}" = 1 ] && [ "${XDG_SESSION_TYPE:-x11}" = x11 ] &&
   command -v systemd-inhibit >/dev/null && command -v xrandr >/dev/null &&
   command -v xfconf-query >/dev/null &&
   xfconf-query -c xfce4-power-manager -p /xfce4-power-manager/logind-handle-lid-switch >/dev/null 2>&1 &&
   xrandr --current | grep -Eq '^eDP-1 connected (primary )?[0-9]+x[0-9]+\+'; then
    for lid in /proc/acpi/button/lid/*/state; do
        [ -r "$lid" ] || continue
        exec systemd-inhibit --what=handle-lid-switch:idle --mode=block \
            --who=AWOS --why="AWOS continuous collection" \
            python3 -u -m collector.live --monitor-lid
    done
fi
exec python3 -u -m collector.live
