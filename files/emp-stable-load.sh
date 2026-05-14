#!/bin/sh
# /usr/local/sbin/emp-stable-load.sh
# Run via emp-watchdog.service. Sidesteps the early-boot vermagic instability
# where emp.ko gets silently unloaded if loaded before kernel networking settles.
# Strategy: wait until uptime >= STABLE_AT, then force a clean reload of emp.

STABLE_AT=60
TAG="emp-stable-load"
uptime_sec() { awk '{print int($1)}' /proc/uptime; }

u=$(uptime_sec)
if [ "$u" -lt "$STABLE_AT" ]; then
    sleep $((STABLE_AT - u))
    logger -t $TAG "waited until uptime $(uptime_sec)s"
fi

# Force a fresh load. rmmod first (no-op if not loaded), then start empd.
/sbin/rmmod emp 2>/dev/null || true
sleep 1
/usr/local/sbin/empd start >/dev/null 2>&1
sleep 2

if [ -d /proc/emp ]; then
    logger -t $TAG "emp loaded stably at uptime $(uptime_sec)s"
    exit 0
fi
logger -t $TAG "FAILED to load emp module"
exit 1
