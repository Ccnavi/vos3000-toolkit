#!/bin/sh
# /usr/local/sbin/wait-vos-ready.sh
# Run as mbx3000d ExecStartPre. Waits for vos3000 MGC ports + /proc/emp.
# emp loading is handled separately by emp-watchdog.service (which mbx3000d
# Requires=). This script only waits for readiness.

PORT_WAIT_MAX=180
TAG="wait-vos-ready"

need_ports() {
    ss -lnt 2>/dev/null | grep -q ":1203 " && \
    ss -lnt 2>/dev/null | grep -q ":1204 " && \
    ss -lnt 2>/dev/null | grep -q ":1250 "
}

iters=$((PORT_WAIT_MAX / 2))
for i in $(seq 1 $iters); do
    if [ -d /proc/emp ] && need_ports; then
        sleep 3
        logger -t $TAG "OK at iteration $i"
        exit 0
    fi
    sleep 2
done
logger -t $TAG "TIMEOUT"
exit 1
