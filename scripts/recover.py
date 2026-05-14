#!/usr/bin/env python3
"""
VOS3000 manual recovery — fix common boot-time failures without rebooting.

Usage:
  python recover.py <host> <port> <user> <password> [target]

Targets:
  audiorecord  — clean stale root-owned pid.lock + restart audiorecordd
  emp          — rmmod emp, restart empd, verify /proc/emp exists
  mbx3000      — stop loop, wait for emp ready, restart mbx3000d
  all          — do all three in order (default)
"""
import paramiko, sys, time

if len(sys.argv) < 5:
    print(__doc__)
    sys.exit(2)

host, port_s, user, pwd = sys.argv[1:5]
target = sys.argv[5] if len(sys.argv) > 5 else "all"
port = int(port_s)

c = paramiko.SSHClient()
c.set_missing_host_key_policy(paramiko.AutoAddPolicy())
c.connect(host, port=port, username=user, password=pwd, timeout=20,
          allow_agent=False, look_for_keys=False)

def run(title, cmd, tm=60):
    print(f"\n=== {title} ===")
    _, o, e = c.exec_command(cmd, timeout=tm)
    out = o.read().decode("utf-8", "replace")
    err = e.read().decode("utf-8", "replace")
    if out.strip(): print(out.rstrip())
    if err.strip(): print(f"[stderr] {err.rstrip()}")

def fix_audiorecord():
    print("\n########## RECOVERY: audiorecord ##########")
    run("Stop service + break retry loop", "systemctl stop audiorecordd; systemctl reset-failed audiorecordd; echo done")
    run("Remove stale root-owned lock", "ls -la /home/kunshi/.run/audiorecord.pid.lock 2>/dev/null; "
        "rm -fv /home/kunshi/.run/audiorecord.pid.lock /home/kunshi/.run/audiorecord.pid")
    run("Remove any audiorecord stop flag", "rm -fv /home/kunshi/.run/audiorecord.stop 2>/dev/null")
    run("Start audiorecordd", "systemctl start audiorecordd; echo exit=$?")
    time.sleep(4)
    run("Verify", "systemctl is-active audiorecordd; ps -ef | grep '/audiorecord/bin/audiorecord' | grep -v grep")

def fix_emp():
    print("\n########## RECOVERY: emp module ##########")
    run("Stop dependents", "systemctl stop mbx3000d 2>/dev/null; systemctl reset-failed mbx3000d 2>/dev/null; echo done")
    run("Force rmmod emp", "rmmod emp 2>&1 | head -3; lsmod | grep emp || echo 'emp unloaded'")
    run("Remove emp stop flag", "rm -fv /home/kunshiroot/.run/emp.stop 2>/dev/null")
    run("Restart empd (will insmod emp.ko)", "systemctl reset-failed empd; systemctl restart empd; echo exit=$?")
    time.sleep(3)
    run("Verify /proc/emp + module", "ls -d /proc/emp 2>&1; lsmod | grep emp")
    out, _ = c.exec_command("ls -d /proc/emp 2>/dev/null")[1].read().decode().strip(), None
    if "/proc/emp" not in out:
        print("\n[!] emp module load FAILED — see dmesg below")
        run("dmesg emp", "dmesg | grep -i emp | tail -10")
        return False
    return True

def fix_mbx3000():
    print("\n########## RECOVERY: mbx3000 ##########")
    run("Pre-flight: /proc/emp exists?", "ls -d /proc/emp 2>&1")
    run("Stop mbx3000d (kill loop)", "systemctl stop mbx3000d; systemctl reset-failed mbx3000d; echo done")
    run("Remove mbx3000 stop flag if any", "rm -fv /home/kunshi/.run/mbx3000.stop 2>/dev/null")
    # Wait for VOS3000 MGC ports if not already up
    print(">>> Waiting up to 30s for vos3000 ports 1203/1204/1250...")
    for i in range(15):
        _, o, _ = c.exec_command("ss -lnt 2>/dev/null | grep -cE ':(1203|1204|1250) '")
        n = int(o.read().decode().strip() or "0")
        if n >= 3:
            print(f"  ports ready after {i*2}s")
            break
        time.sleep(2)
    run("Start mbx3000d", "systemctl start mbx3000d; echo exit=$?")
    time.sleep(6)
    run("Verify", "systemctl is-active mbx3000d; ps -ef | grep '\\.mbx3000' | grep -v grep")

# Execute requested target
if target in ("audiorecord", "all"):
    fix_audiorecord()
if target in ("emp", "all"):
    fix_emp()
if target in ("mbx3000", "all"):
    fix_mbx3000()

# Final summary
print("\n########## FINAL STATE ##########")
run("All VOS services",
    "for s in vos3000d mbx3000d audiorecordd audioplayerd mgcd webdatad callserviced eudpd empd emp-watchdog servermonitord; do "
    "[ \"$(systemctl is-active $s 2>/dev/null)\" = '' ] && continue; "
    "printf '%-18s = %s\\n' \"$s\" \"$(systemctl is-active $s)\"; done")
run("Kernel modules", "lsmod | grep -iE 'emp|eudp' || echo 'NONE LOADED'")
run("SIP listening ports", "ss -lnu 2>/dev/null | grep -E ':(5060|5070)' | head -5")
c.close()
