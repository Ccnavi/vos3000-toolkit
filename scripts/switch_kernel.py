#!/usr/bin/env python3
"""
VOS3000 kernel switching helper.

Many VOS3000 installs ship eudp.ko / emp.ko compiled for a specific kernel
version. After yum kernel updates, the .ko files no longer match. This script
helps you find which installed kernel matches the bundled .ko files and switch
default boot to it.

Usage:
  python switch_kernel.py <host> <port> <user> <password>             # inspect only
  python switch_kernel.py <host> <port> <user> <password> --apply     # set default + reboot

The script never changes default boot without --apply.
"""
import paramiko, sys, time

if len(sys.argv) < 5:
    print(__doc__)
    sys.exit(2)

host, port_s, user, pwd = sys.argv[1:5]
port = int(port_s)
apply = "--apply" in sys.argv

c = paramiko.SSHClient()
c.set_missing_host_key_policy(paramiko.AutoAddPolicy())
c.connect(host, port=port, username=user, password=pwd, timeout=20,
          allow_agent=False, look_for_keys=False)

def cmd(s, tm=30):
    _, o, e = c.exec_command(s, timeout=tm)
    return o.read().decode("utf-8","replace"), e.read().decode("utf-8","replace")

def section(title, sh, tm=30):
    print(f"\n=== {title} ===")
    out, err = cmd(sh, tm)
    if out.strip(): print(out.rstrip())
    if err.strip(): print(f"[stderr] {err.rstrip()}")

section("Currently running kernel", "uname -r")
section("Installed kernels", "rpm -qa | grep -E '^kernel-[0-9]' | sort")
section("GRUB known kernels", "grubby --info=ALL 2>/dev/null | grep -E '^(index|title|kernel)='")
section("Bundled .ko files (eudp + emp)",
    "echo 'eudp:'; ls /home/kunshiroot/eudp/bin/*.ko 2>/dev/null; "
    "echo; echo 'emp:'; ls /home/kunshiroot/emp/bin/*.ko 2>/dev/null")

# Find matching kernel for .ko
out, _ = cmd("ls /home/kunshiroot/eudp/bin/*.ko 2>/dev/null | sed 's|.*/||; s|.eudp.ko$||' | head -1")
target_kernel = out.strip()

if not target_kernel:
    print("\n[!] No .ko files found — VOS appears not installed at expected paths.")
    sys.exit(1)

print(f"\n=== Recommendation ===")
print(f"Bundled .ko files require kernel: {target_kernel}")

# Check if installed
out, _ = cmd(f"ls /boot/vmlinuz-{target_kernel} /lib/modules/{target_kernel} 2>/dev/null | wc -l")
installed_files = int(out.strip() or "0")

if installed_files < 2:
    print(f"\n[!] Target kernel {target_kernel} is NOT fully installed on this server.")
    print("    Either yum install the matching kernel package, or obtain new .ko files from 昆石.")
    sys.exit(1)

# Find GRUB index for target
out, _ = cmd("grubby --info=ALL 2>/dev/null | awk '/^index=/{i=$0} /^kernel=/{print i\" \"$0}'")
print("\nGRUB index map:")
print(out.rstrip())

# Find the index matching our target
target_index = None
for line in out.splitlines():
    if target_kernel in line:
        idx_part = line.split()[0].split("=")[1]
        target_index = idx_part
        break

if target_index is None:
    print(f"\n[!] Could not find GRUB index for {target_kernel}")
    sys.exit(1)

current_default, _ = cmd("grubby --default-kernel")
print(f"\nCurrent default: {current_default.strip()}")
print(f"Target kernel:   /boot/vmlinuz-{target_kernel}  (GRUB index {target_index})")

if not apply:
    print("\n--- DRY RUN ---")
    print(f"To switch, run: python switch_kernel.py {host} {port} <user> <password> --apply")
    sys.exit(0)

# Apply
print(f"\n=== APPLYING: grubby --set-default-index={target_index} ===")
out, err = cmd(f"grubby --set-default-index={target_index}; echo exit=$?")
print(out.rstrip())

new_default, _ = cmd("grubby --default-kernel")
print(f"New default: {new_default.strip()}")

print("\n=== Triggering reboot ===")
print("WARNING: server will reboot. Use install_hardening.py --reboot-verify if you want")
print("         automated post-boot validation (~5 minutes total).")
print()
ans = input("Confirm reboot? [y/N]: ")
if ans.strip().lower() != "y":
    print("Reboot cancelled. Default kernel is set; reboot manually when ready.")
    sys.exit(0)

c.exec_command("(sleep 1 && /sbin/reboot) >/dev/null 2>&1 &")
print("reboot triggered — disconnect.")
c.close()
