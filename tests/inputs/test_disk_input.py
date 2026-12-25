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
