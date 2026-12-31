#!/usr/bin/python3 -I
# -*- coding: utf-8 -*-
"""
Created on Tue Sep 22 00:13:34 2026

@author: fatih

Privileged helper, executed with pkexec. It never accepts fstab content from
the caller: it only takes an operation and a block device, and builds the
fstab entry itself.
"""

import fcntl
import os
import re
import stat
import subprocess
import sys
import tempfile


FSTAB_PATH = "/etc/fstab"
# Must be a file that only root can open: any user able to open it could hold
# the lock and block the helper.
LOCK_PATH = "/run/pardus-mycomputer-fstab.lock"
MOUNT_OPTIONS = "nosuid,nodev,nofail,x-gvfs-show"

# Only entries mounted below these directories can be removed, so system
# entries such as /, /boot, /home or swap are never touched.
REMOVABLE_MOUNT_ROOTS = ("/mnt/", "/media/")

DEVICE_PATTERN = re.compile(r"/dev/(?:mapper/)?[A-Za-z0-9_][A-Za-z0-9._+-]*")
UUID_PATTERN = re.compile(r"[A-Za-z0-9-]+")

TAG_DIRECTORIES = {
    "UUID": "/dev/disk/by-uuid",
    "LABEL": "/dev/disk/by-label",
    "PARTUUID": "/dev/disk/by-partuuid",
    "PARTLABEL": "/dev/disk/by-partlabel",
}


def is_valid_device(device):
    if not DEVICE_PATTERN.fullmatch(device):
        return False
    try:
        return stat.S_ISBLK(os.stat(device).st_mode)
    except OSError:
        return False


def unescape_field(field):
    return re.sub(r"\\([0-7]{3})", lambda m: chr(int(m.group(1), 8)), field)


def resolve_source(source):
    tag, separator, value = source.partition("=")
    if separator and tag in TAG_DIRECTORIES:
        source = os.path.join(TAG_DIRECTORIES[tag], value.strip('"'))
    return os.path.realpath(source)


def parse_entry(line):
    """Return (source, mount point) of an fstab line, None if it has no entry."""
    parts = line.split()
    if len(parts) < 2 or parts[0].startswith("#"):
        return None
    return unescape_field(parts[0]), unescape_field(parts[1])


def is_device_entry(line, device):
    entry = parse_entry(line)
    return entry is not None and resolve_source(entry[0]) == os.path.realpath(device)


def is_removable_entry(line, device):
    if not is_device_entry(line, device):
        return False
    mount_point = os.path.normpath(parse_entry(line)[1])
    return mount_point.startswith(REMOVABLE_MOUNT_ROOTS)


def read_fstab():
    with open(FSTAB_PATH, "r", encoding="utf-8", errors="surrogateescape", newline="") as f:
        return f.read()


def has_removable_entry(device):
    return any(is_removable_entry(line, device) for line in read_fstab().splitlines(True))


def get_uuid(device):
    result = subprocess.run(["/usr/bin/lsblk", "--nodeps", "--noheadings", "--raw", "--output", "UUID", device],
                            stdout=subprocess.PIPE, universal_newlines=True)
    uuid = result.stdout.strip()
    if result.returncode == 0 and UUID_PATTERN.fullmatch(uuid):
        return uuid
    return ""


def add_entry(content, device):
    if any(is_device_entry(line, device) for line in content.splitlines(True)):
        return content

    uuid = get_uuid(device)
    identifier = f"UUID={uuid}" if uuid else device
    mount_point = f"/mnt/{os.path.basename(device)}"

    if content and not content.endswith("\n"):
        content += "\n"
    return content + f"{identifier} {mount_point} auto {MOUNT_OPTIONS} 0 0\n"


def remove_entry(content, device):
    return "".join(line for line in content.splitlines(True) if not is_removable_entry(line, device))


def write_fstab(content):
    file_stat = os.stat(FSTAB_PATH)

    fd, temp_path = tempfile.mkstemp(
        dir=os.path.dirname(FSTAB_PATH),
        prefix=".fstab.",
        text=True,
    )

    try:
        os.fchmod(fd, stat.S_IMODE(file_stat.st_mode))
        os.fchown(fd, file_stat.st_uid, file_stat.st_gid)

        with os.fdopen(fd, "w", encoding="utf-8", errors="surrogateescape", newline="") as f:
            f.write(content)
            f.flush()
            os.fsync(f.fileno())

        os.replace(temp_path, FSTAB_PATH)

    except Exception:
        try:
            os.unlink(temp_path)
        except OSError:
            pass
        raise


def main(args):
    operations = {"add": add_entry, "remove": remove_entry}

    if len(args) != 2 or args[0] not in operations:
        print("usage: FstabWriter.py add|remove DEVICE", file=sys.stderr)
        return 2

    operation, device = args
    if not is_valid_device(device):
        print("invalid block device", file=sys.stderr)
        return 2

    # Serialize concurrent helpers. fstab itself is replaced, so it can not be the lock.
    lock_fd = os.open(LOCK_PATH, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600)
    try:
        fcntl.flock(lock_fd, fcntl.LOCK_EX)
        content = read_fstab()
        new_content = operations[operation](content, device)
        if new_content != content:
            write_fstab(new_content)
    finally:
        os.close(lock_fd)

    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
