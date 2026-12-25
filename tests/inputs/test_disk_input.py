"""Disk usage on macOS, where APFS volumes share one container's space."""

from types import SimpleNamespace

import pytest

from plugins.inputs import disk_input


@pytest.mark.parametrize("platform,fstype,used,percent", [
    ("darwin", "apfs", 950, 95.0),  # whole container, not the 30 of the system volume
    ("darwin", "hfs", 30, 37.5),
    ("linux", "ext4", 30, 37.5),
])
def test_used_covers_the_apfs_container(monkeypatch, platform, fstype, used, percent):
    monkeypatch.setattr(disk_input, "sys", SimpleNamespace(platform=platform))
    monkeypatch.setattr(disk_input, "psutil", SimpleNamespace(
        disk_partitions=lambda all: [SimpleNamespace(mountpoint="/", device="d", fstype=fstype)],
        disk_usage=lambda path: SimpleNamespace(total=1000, used=30, free=50, percent=37.5)))
    [metric] = disk_input.DiskInputPlugin().gather()
    assert metric.fields == {"total": 1000, "used": used, "free": 50, "used_percent": percent}


def test_container_root_is_reported_once(monkeypatch):
    mounts = [("/", "rootfs"), ("/", "overlay"), ("/proc", "proc"), ("/etc/hosts", "ext4")]
    monkeypatch.setattr(disk_input, "sys", SimpleNamespace(platform="linux"))
    monkeypatch.setattr(disk_input, "psutil", SimpleNamespace(
        disk_partitions=lambda all=False: [
            SimpleNamespace(mountpoint=m, device="d", fstype=f) for m, f in mounts if all or f == "ext4"],
        disk_usage=lambda path: SimpleNamespace(total=1000, used=30, free=50, percent=37.5)))
    assert [m.tags["fstype"] for m in disk_input.DiskInputPlugin().gather()] == ["overlay"]


def test_root_is_the_system_drive_on_windows(monkeypatch):
    monkeypatch.setenv("SystemDrive", "C:")
    monkeypatch.setattr(disk_input, "sys", SimpleNamespace(platform="win32"))
    monkeypatch.setattr(disk_input, "psutil", SimpleNamespace(
        disk_partitions=lambda all: [SimpleNamespace(mountpoint=m, device=m, fstype="NTFS") for m in ("C:\\", "D:\\")],
        disk_usage=lambda path: SimpleNamespace(total=100, used=10, free=90, percent=10.0)))

    def paths(**settings):
        return [m.tags["path"] for m in disk_input.DiskInputPlugin(**settings).gather()]
    assert paths() == paths(mount_points=["/"]) == ["C:\\"]
    assert paths(mount_points=["D:\\"]) == ["D:\\"]
