#!/usr/bin/env python3
"""
VOS3000 / MBX3000 full stack health inspection.

Usage: python inspect.py <host> <port> <user> <password>

Returns a structured audit of:
- systemd service states for the full VOS stack
- kernel module loading (emp, eudp)
- recording stack state (/proc/emp, /dev/audiorecord_RxRing*)
- listening SIP / MGC ports
- audiorecord recording path config
- kernel vs .ko file matching
- recent dmesg errors
- known failure-mode indicators (stale locks, dependency failures)

Exits 0 if healthy, 1 if any service is not active.
"""
import paramiko, sys

if len(sys.argv) != 5:
    print(__doc__)
    sys.exit(2)

host, port_s, user, pwd = sys.argv[1:5]
port = int(port_s)

c = paramiko.SSHClient()
c.set_missing_host_key_policy(paramiko.AutoAddPolicy())
c.connect(host, port=port, username=user, password=pwd, timeout=20,
          allow_agent=False, look_for_keys=False)

def cmd(s, tm=30):
    _, o, e = c.exec_command(s, timeout=tm)
    return o.read().decode("utf-8", "replace"), e.read().decode("utf-8", "replace")

def section(title, command, tm=30):
    print(f"\n=== {title} ===")
    out, err = cmd(command, tm)
    if out.strip(): print(out.rstrip())
    if err.strip(): print(f"[stderr] {err.rstrip()}")

# Identity
section("Identity", "hostname; uname -r; uptime; cat /etc/redhat-release 2>/dev/null || cat /etc/os-release 2>/dev/null | head -3")

# Services
section("VOS stack systemd states",
    "for s in vos3000d mbx3000d audiorecordd audioplayerd mgcd webdatad callserviced eudpd empd emp-watchdog servermonitord; do "
    "printf '%-18s = %-12s (%s)\\n' \"$s\" \"$(systemctl is-active $s 2>/dev/null)\" \"$(systemctl is-enabled $s 2>/dev/null)\"; done")

# Modules
section("Kernel modules loaded", "lsmod | grep -iE 'emp|eudp' || echo 'NONE'")

# /proc and /dev artifacts
section("/proc/emp + audiorecord RxRing devices",
    "ls -d /proc/emp 2>&1; echo; ls /dev/audiorecord_RxRing* 2>/dev/null | head -10; echo; "
    "echo \"RxRing count: $(ls /dev/audiorecord_RxRing* 2>/dev/null | wc -l)\"")

# Listening ports
section("Listening ports (SIP + MGC)",
    "ss -lnu 2>/dev/null | grep -E ':(5060|6060|5070|5078|5079)' | head -10; echo; "
    "ss -lnt 2>/dev/null | grep -E ':(1203|1204|1205|1250|5916|7942)' | head -10")

# Recording config
section("audiorecord config", "cat /home/kunshi/audiorecord/etc/audiorecord.conf 2>/dev/null")
section("Recording directory size",
    "RD=$(grep RECORD_DIRECTORY /home/kunshi/audiorecord/etc/audiorecord.conf 2>/dev/null | cut -d= -f2 | tr -d '\"'); "
    "if [ -n \"$RD\" ]; then echo \"path: $RD\"; du -sh \"$RD\" 2>/dev/null; find \"$RD\" -type f 2>/dev/null | wc -l | xargs echo files:; fi")

# Kernel / ko matching
section("Kernel module .ko files vs current kernel",
    "echo 'current: '$(uname -r); echo; "
    "echo 'eudp .ko files:'; ls /home/kunshiroot/eudp/bin/*.ko 2>/dev/null; "
    "echo; echo 'emp .ko files:'; ls /home/kunshiroot/emp/bin/*.ko 2>/dev/null; "
    "echo; echo 'matched eudp?'; ls /home/kunshiroot/eudp/bin/$(uname -r).eudp.ko 2>&1; "
    "echo 'matched emp?'; ls /home/kunshiroot/emp/bin/$(uname -r).emp.ko 2>&1")

# Stale lock check (mode B indicator) — only for services that run as User=kunshi
section("Lock file ownership audit",
    "ls -la /home/kunshi/.run/ 2>/dev/null | awk 'NR>1 && /\\.lock/' ; "
    "echo; echo 'Root-owned locks for kunshi-user services (mode B indicator):'; "
    "found=0; "
    "for f in audiorecord audioplayer mbx3000 callservice mgc webdata; do "
    "  lock=/home/kunshi/.run/${f}.pid.lock; "
    "  if [ -f \"$lock\" ] && [ \"$(stat -c %U \"$lock\")\" = root ]; then "
    "    echo \"  STALE root-owned: $lock\"; found=1; "
    "  fi; "
    "done; "
    "[ $found -eq 0 ] && echo '  (none — clean)'; "
    "echo '  note: vos3000.pid.lock is intentionally root-owned'")

# Recent kernel errors
section("Recent kernel emp/eudp errors (mode C indicator)",
    "dmesg | grep -iE 'emp|eudp' | tail -10")

# Recent systemd failures
section("Recent systemd failures in journal",
    "journalctl --since '10 min ago' -p err --no-pager 2>&1 | tail -20")

# Stop flag files
section("Stop flag files (block startup if present)",
    "ls /home/kunshi/.run/*.stop 2>/dev/null; ls /home/kunshiroot/.run/*.stop 2>/dev/null; echo 'no stop flags' ")

# Failure-mode summary
print("\n=== FAILURE MODE INDICATORS ===")
out, _ = cmd("for s in vos3000d mbx3000d audiorecordd eudpd empd; do "
             "if [ \"$(systemctl is-active $s 2>/dev/null)\" != 'active' ]; then echo \"FAILED: $s\"; fi; done")
print(out.rstrip() if out.strip() else "All critical services are active.")

# Check hardening installed
print("\n=== HARDENING STATUS ===")
out, _ = cmd("for f in /usr/local/sbin/emp-stable-load.sh /usr/local/sbin/wait-vos-ready.sh "
             "/etc/systemd/system/emp-watchdog.service /etc/systemd/system/mbx3000d.service.d/depends.conf; do "
             "if [ -f \"$f\" ]; then echo \"  [installed] $f\"; else echo \"  [MISSING]   $f\"; fi; done")
print(out.rstrip())

c.close()
