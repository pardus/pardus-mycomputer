import subprocess
import os

import gi

import FstabWriter

try:
    gi.require_version("GioUnix", "2.0")
    from gi.repository import GioUnix
except (ValueError, ImportError):
    gi.require_version("Gio", "2.0")
    from gi.repository import Gio
    GioUnix = None


# Largest size that still fits in guint64 after being converted to bytes
MAX_SIZE_KB = (2 ** 64 - 1) // 1000


def parse_size_kb(value):
    # df reports what the (possibly remote) filesystem claims, or "-" if unknown
    try:
        return min(max(int(value), 0), MAX_SIZE_KB)
    except ValueError:
        return 0


def get_file_info(file, network=False):
    values = None
    command = ["df", file, "--block-size=1000", "-T"]

    if network:
        try:
            process = subprocess.check_output(command, timeout=1)
        except subprocess.TimeoutExpired:
            print("timeout error on {}".format(file))
            return None
        except subprocess.CalledProcessError:
            print("CalledProcessError error on {}".format(file))
            return None
    else:
        try:
            process = subprocess.check_output(command)
        except Exception as e:
            print("get_file_info subprocess error: {}".format(file))
            return None

    lines = process.decode().splitlines()

    if len(lines) > 1:
        data = lines[1].split()
        if len(data) > 6:
            values = data[0], data[1], data[2], data[3], data[4], data[6]
        else:
            values = None

    if values is not None:
        keys = ["device", "fstype", "total_kb", "usage_kb", "free_kb", "mountpoint"]
        obj = dict(zip(keys, values))
        for key in ("total_kb", "usage_kb", "free_kb"):
            obj[key] = parse_size_kb(obj[key])
        try:
            obj["usage_percent"] = (int(obj['total_kb']) - int(obj['free_kb'])) / int(obj['total_kb'])
        except:
            obj["usage_percent"] = 0
        try:
            obj["free_percent"] = int(obj['free_kb']) / int(obj['total_kb'])
        except:
            obj["free_percent"] = 0
    else:
        obj = {"device": "", "fstype": "", "total_kb": 0, "usage_kb": 0, "free_kb": 0, "mountpoint": "",
               "usage_percent": 0, "free_percent": 0}

    return obj


def resolve_device(source):
    if source.startswith("UUID="):
        source = f"/dev/disk/by-uuid/{source[5:]}"
    elif source.startswith("LABEL="):
        source = f"/dev/disk/by-label/{source[6:]}"
    elif source.startswith("PARTUUID="):
        source = f"/dev/disk/by-partuuid/{source[9:]}"
    elif source.startswith("PARTLABEL="):
        source = f"/dev/disk/by-partlabel/{source[10:]}"

    return os.path.realpath(source)


def get_matching_fstab_sources(dev_path):
    target_real_path = resolve_device(dev_path)
    matching_sources = set()

    if GioUnix is not None:
        mount_points, _ = GioUnix.mount_points_get()
    else:
        mount_points, _ = Gio.unix_mount_points_get()

    for mount_point in mount_points:
        source = mount_point.get_device_path()

        if source and resolve_device(source) == target_real_path:
            matching_sources.add(source)

    return matching_sources


def is_drive_automounted(dev_path):
    try:
        return bool(get_matching_fstab_sources(dev_path))
    except OSError:
        return False


def set_automounted(dev_path, state):
    writer = os.path.join(os.path.dirname(os.path.abspath(__file__)), "FstabWriter.py")

    try:
        # The helper repeats these checks, this only avoids a needless password prompt.
        if not FstabWriter.is_valid_device(dev_path):
            print(f"Not a block device, fstab is not changed: {dev_path}")
            return

        if state:
            if get_matching_fstab_sources(dev_path):
                return
        elif not FstabWriter.has_removable_entry(dev_path):
            return

        operation = "add" if state else "remove"
        subprocess.run(["/usr/bin/pkexec", writer, operation, dev_path], stdout=subprocess.DEVNULL, check=True)

    except (OSError, subprocess.CalledProcessError) as e:
        print(f"Error updating fstab: {e}")

def get_filesystem_of_partition(partition_path):

    result = subprocess.run(["lsblk", "-o", "TYPE,PATH,FSTYPE", "-r"], capture_output=True, text=True)
    if result.returncode != 0:
        return "-"
    for line in result.stdout.splitlines():
        parts = line.strip().split()
        if len(parts) >= 3 and parts[1] == partition_path:
            return parts[2]

    return "-"

# import subprocess, threading
#
# class Command(object):
#     def __init__(self, cmd):
#         self.cmd = cmd
#         self.process = None
#         print(self.cmd)
#
#     def run(self, timeout):
#         def target():
#             print('Thread started')
#             self.process = subprocess.Popen(self.cmd, shell=True)
#             self.process.communicate()
#             print('Thread finished')
#
#         thread = threading.Thread(target=target)
#         thread.start()
#
#         thread.join(timeout)
#         if thread.is_alive():
#             print('Terminating process')
#             self.process.terminate()
#             thread.join()
#         print(self.process.returncode)

# command = Command("xdg-open {} &".format(path))
# command.run(timeout=1)
