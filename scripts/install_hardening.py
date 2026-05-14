#!/usr/bin/env python3
"""
Install the VOS3000 boot-stability hardening: emp-watchdog service + mbx3000d
drop-in override. Idempotent — safe to run multiple times.

Usage:
  python install_hardening.py <host> <port> <user> <password> [--reboot-verify]

By default just installs files and reloads systemd. Pass --reboot-verify to
trigger a reboot afterwards and validate that the full stack auto-recovers.

What this does:
  1. Pushes 4 files to the target server:
       /usr/local/sbin/emp-stable-load.sh
       /usr/local/sbin/wait-vos-ready.sh
       /etc/systemd/system/emp-watchdog.service
       /etc/systemd/system/mbx3000d.service.d/depends.conf
  2. systemctl daemon-reload + enable emp-watchdog
  3. Triggers emp-watchdog + mbx3000d restart (to align state immediately)
  4. Optional: reboots, waits for boot, validates all services come up
"""
import paramiko, sys, os, time, socket

if len(sys.argv) < 5:
    print(__doc__)
    sys.exit(2)

host, port_s, user, pwd = sys.argv[1:5]
port = int(port_s)
reboot_verify = "--reboot-verify" in sys.argv

# Locate the files/ dir relative to this script
HERE = os.path.dirname(os.path.abspath(__file__))
FILES = os.path.join(HERE, "..", "files")

DEPLOY = [
    # (local_path, remote_path, mode)
    (os.path.join(FILES, "emp-stable-load.sh"), "/usr/local/sbin/emp-stable-load.sh", 0o755),
    (os.path.join(FILES, "wait-vos-ready.sh"), "/usr/local/sbin/wait-vos-ready.sh", 0o755),
    (os.path.join(FILES, "emp-watchdog.service"), "/etc/systemd/system/emp-watchdog.service", 0o644),
    (os.path.join(FILES, "mbx3000d-depends.conf"), "/etc/systemd/system/mbx3000d.service.d/depends.conf", 0o644),
]

def ssh():
    c = paramiko.SSHClient(); c.set_missing_host_key_policy(paramiko.AutoAddPolicy())
    c.connect(host, port=port, username=user, password=pwd, timeout=30,
              allow_agent=False, look_for_keys=False, banner_timeout=30)
    return c

def run(c, title, cmd, tm=60):
    print(f"\n=== {title} ===")
    _, o, e = c.exec_command(cmd, timeout=tm)
    out = o.read().decode("utf-8","replace"); err = e.read().decode("utf-8","replace")
    if out.strip(): print(out.rstrip())
    if err.strip(): print(f"[stderr] {err.rstrip()}")

c = ssh()

# Ensure remote dirs exist
print("=== Creating remote directories ===")
for _, rp, _ in DEPLOY:
    rd = os.path.dirname(rp)
    c.exec_command(f"mkdir -p {rd}")[1].channel.recv_exit_status()

# Upload files
print("\n=== Uploading files ===")
sftp = c.open_sftp()
for lp, rp, mode in DEPLOY:
    if not os.path.exists(lp):
        print(f"  [SKIP] local file missing: {lp}")
        continue
    with open(lp, "rb") as src, sftp.open(rp, "wb") as dst:
        dst.write(src.read())
    sftp.chmod(rp, mode)
    print(f"  pushed {lp} -> {rp} (mode {oct(mode)})")
sftp.close()

run(c, "daemon-reload + enable emp-watchdog",
    "systemctl daemon-reload; systemctl enable emp-watchdog.service 2>&1")

run(c, "Resolved emp-watchdog unit", "systemctl cat emp-watchdog")
run(c, "Resolved mbx3000d unit", "systemctl cat mbx3000d")

# Bring current state in line — restart sequence
print("\n=== Aligning current state (emp + mbx3000) ===")
run(c, "Stop mbx3000d", "systemctl stop mbx3000d; systemctl reset-failed mbx3000d; echo done")
run(c, "rmmod + restart empd", "rmmod emp 2>/dev/null; systemctl restart empd")
time.sleep(3)
run(c, "Start emp-watchdog", "systemctl reset-failed emp-watchdog; systemctl start emp-watchdog; echo exit=$?")
time.sleep(2)
run(c, "Start mbx3000d", "systemctl start mbx3000d; echo exit=$?")
time.sleep(8)
run(c, "Verify all services",
    "for s in vos3000d mbx3000d audiorecordd audioplayerd mgcd webdatad callserviced eudpd empd emp-watchdog servermonitord; do "
    "[ \"$(systemctl is-active $s 2>/dev/null)\" = '' ] && continue; "
    "printf '%-18s = %s\\n' \"$s\" \"$(systemctl is-active $s)\"; done")
run(c, "Modules loaded", "lsmod | grep -iE 'emp|eudp'")

if not reboot_verify:
    print("\n=== Installation complete. Pass --reboot-verify to test cold-boot recovery. ===")
    c.close()
    sys.exit(0)

# Reboot-verify path
print("\n########## REBOOT VERIFICATION ##########")
print("WARNING: server will reboot now (~70s service interruption)")
c.exec_command("(sleep 1 && /sbin/reboot) >/dev/null 2>&1 &")
try: c.close()
except: pass

print("\nWaiting 60s for shutdown...")
time.sleep(60)

def port_open(timeout=5):
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM); s.settimeout(timeout)
    try: s.connect((host, port)); s.close(); return True
    except Exception:
        try: s.close()
        except: pass
        return False

c2 = None
start = time.time(); deadline = start + 360
while time.time() < deadline:
    el = int(time.time() - start)
    if port_open():
        try: c2 = ssh(); print(f"[+{el}s] SSH reconnected"); break
        except Exception: time.sleep(5)
    else:
        if el % 15 == 0: print(f"[+{el}s] waiting for SSH...")
        time.sleep(5)

if not c2:
    print("TIMEOUT — server did not come back"); sys.exit(2)

print("\nWaiting 150s for boot sequence (emp-watchdog uptime threshold + service startup)...")
time.sleep(150)

print("\n########## POST-BOOT AUDIT ##########")
run(c2, "Kernel + uptime", "uname -r; uptime")
run(c2, "All services",
    "for s in vos3000d mbx3000d audiorecordd audioplayerd mgcd webdatad callserviced eudpd empd emp-watchdog servermonitord; do "
    "printf '%-18s = %s\\n' \"$s\" \"$(systemctl is-active $s)\"; done")
run(c2, "Modules loaded", "lsmod | grep -iE 'emp|eudp'")
run(c2, "/proc/emp", "ls /proc/emp 2>&1 | head -3")
run(c2, "SIP ports listening", "ss -lnu 2>/dev/null | grep -E ':(5060|5070|6060)'")
run(c2, "emp-watchdog log", "journalctl -t emp-stable-load -b --no-pager 2>&1")
run(c2, "wait-vos-ready log", "journalctl -t wait-vos-ready -b --no-pager 2>&1")
run(c2, "mbx3000d journal", "journalctl -u mbx3000d -b --no-pager 2>&1 | tail -8")

# Pass/fail
out, _ = c2.exec_command("for s in vos3000d mbx3000d audiorecordd eudpd empd emp-watchdog; do "
                         "[ \"$(systemctl is-active $s)\" = 'active' ] || echo FAIL=$s; done")[1].read().decode(), None
failed = [l for l in out.splitlines() if l.startswith("FAIL=")]
if failed:
    print(f"\n[!] VERIFICATION FAILED: {failed}")
    sys.exit(1)
else:
    print("\n=== VERIFICATION PASSED — full stack auto-recovered on cold boot ===")
c2.close()
