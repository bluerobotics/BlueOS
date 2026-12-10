import json
import os
import subprocess
import sys
from pathlib import Path, PurePosixPath

import pytest
from fastapi import HTTPException

sys.path.insert(0, str(Path(__file__).resolve().parent))
_saved = sys.modules.pop("main", None)

import main as removable_storage

if _saved is not None:
    sys.modules["main"] = _saved
else:
    sys.modules.pop("main", None)


def lsblk_payload() -> str:
    return json.dumps(
        {
            "blockdevices": [
                {
                    "name": "/dev/mmcblk0",
                    "kname": "/dev/mmcblk0",
                    "path": "/dev/mmcblk0",
                    "type": "disk",
                    "tran": None,
                    "children": [
                        {
                            "name": "/dev/mmcblk0p2",
                            "kname": "/dev/mmcblk0p2",
                            "path": "/dev/mmcblk0p2",
                            "type": "part",
                            "fstype": "ext4",
                            "size": 1000,
                            "mountpoints": ["/"],
                        }
                    ],
                },
                {
                    "name": "/dev/sda",
                    "kname": "/dev/sda",
                    "path": "/dev/sda",
                    "type": "disk",
                    "tran": "usb",
                    "children": [
                        {
                            "name": "/dev/sda1",
                            "kname": "/dev/sda1",
                            "path": "/dev/sda1",
                            "type": "part",
                            "fstype": "vfat",
                            "label": "Dive Logs",
                            "uuid": "ABCD",
                            "size": 4096,
                            "mountpoints": [None],
                            "ro": False,
                        },
                        {
                            "name": "/dev/sda2",
                            "kname": "/dev/sda2",
                            "path": "/dev/sda2",
                            "type": "part",
                            "fstype": "ext4",
                            "label": "Dive Logs",
                            "uuid": "EFGH",
                            "size": 8192,
                            "mountpoints": ["/media/pi/logs"],
                            "ro": False,
                        },
                    ],
                },
            ]
        }
    )


def completed(returncode: int = 0, stdout: str = "", stderr: str = "") -> subprocess.CompletedProcess[str]:
    return subprocess.CompletedProcess(args="", returncode=returncode, stdout=stdout, stderr=stderr)


def device(mounted: bool = False, managed: bool = False) -> removable_storage.StorageDevice:
    mount_point = "/usr/blueos/userdata/removable/Dive-Logs-ABCD" if mounted else None
    return removable_storage.StorageDevice(
        path="/dev/sda1",
        name="Dive-Logs-ABCD",
        label="Dive Logs",
        uuid="ABCD",
        filesystem="vfat",
        size_bytes=4096,
        mount_point=mount_point,
        mounted=mounted,
        managed=managed,
        read_only=False,
        writable=mounted and managed,
    )


def test_parse_lsblk_only_returns_safe_usb_filesystems() -> None:
    devices = removable_storage.parse_lsblk(lsblk_payload())
    assert [item.path for item in devices] == ["/dev/sda1", "/dev/sda2"]
    assert [item.name for item in devices] == ["Dive-Logs-ABCD", "Dive-Logs-EFGH"]
    assert devices[0].mount_point is None
    assert devices[1].mount_point == "/media/pi/logs"
    assert not devices[1].managed


def test_parse_lsblk_rejects_entire_usb_system_disk() -> None:
    payload = json.loads(lsblk_payload())
    payload["blockdevices"][1]["children"][0]["mountpoints"] = ["/boot"]
    assert not removable_storage.parse_lsblk(json.dumps(payload))


@pytest.mark.parametrize("filesystem", sorted(removable_storage.NON_MOUNTABLE_FILESYSTEMS))
def test_parse_lsblk_skips_filesystems_holding_no_data(filesystem: str) -> None:
    payload = json.loads(lsblk_payload())
    for partition in payload["blockdevices"][1]["children"]:
        partition["fstype"] = filesystem
    assert not removable_storage.parse_lsblk(json.dumps(payload))


def test_parse_lsblk_names_unlabeled_device_after_its_kname() -> None:
    payload = json.loads(lsblk_payload())
    partition = payload["blockdevices"][1]["children"][0]
    del partition["label"]
    del partition["uuid"]
    assert removable_storage.parse_lsblk(json.dumps(payload))[0].name == "sda1"


@pytest.mark.parametrize(
    "value, expected",
    [
        (" Dive Logs ", "Dive-Logs"),
        ("../../bad name", "bad-name"),
        ("", "usb-storage"),
        ("a" * 80, "a" * 64),
    ],
)
def test_safe_name(value: str, expected: str) -> None:
    assert removable_storage.safe_name(value) == expected


@pytest.mark.parametrize(
    "path, expected",
    [
        ("/usr/blueos/userdata/removable/disk", True),
        ("/usr/blueos/userdata/removable", False),
        ("/usr/blueos/userdata/removable-disk", False),
        ("/media/disk", False),
    ],
)
def test_is_managed_mount(path: str, expected: bool) -> None:
    assert removable_storage.is_managed_mount(path) is expected


@pytest.mark.asyncio
async def test_discover_devices_handles_host_and_json_errors(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def host_error(_command: str) -> subprocess.CompletedProcess[str]:
        return completed(1, stderr="lsblk failed")

    monkeypatch.setattr(removable_storage, "run_host", host_error)
    with pytest.raises(HTTPException, match="lsblk failed") as error:
        await removable_storage.discover_devices()
    assert error.value.status_code == 503

    async def invalid_json(_command: str) -> subprocess.CompletedProcess[str]:
        return completed(stdout="not json")

    monkeypatch.setattr(removable_storage, "run_host", invalid_json)
    with pytest.raises(HTTPException, match="invalid block-device") as error:
        await removable_storage.discover_devices()
    assert error.value.status_code == 503


@pytest.mark.asyncio
async def test_cleanup_orphaned_mounts_unmounts_stale_mount_point(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Device unplugged while mounted: lsblk no longer reports it, but the OS mount still exists.
    commands: list[str] = []

    async def run(command: str) -> subprocess.CompletedProcess[str]:
        commands.append(command)
        return completed()

    def fake_isdir(path: object) -> bool:
        return str(path).startswith(str(removable_storage.MOUNT_ROOT))

    def fake_listdir(path: object) -> list[str]:
        assert str(path) == str(removable_storage.MOUNT_ROOT)
        return ["Dive-Logs-ABCD", "Orphan-EFGH"]

    monkeypatch.setattr(os.path, "isdir", fake_isdir)
    monkeypatch.setattr(os, "listdir", fake_listdir)
    monkeypatch.setattr(os.path, "ismount", lambda path: str(path).endswith("Orphan-EFGH"))
    monkeypatch.setattr(removable_storage, "run_host", run)

    await removable_storage.cleanup_orphaned_mounts([device(mounted=True, managed=True)])
    assert len(commands) == 1
    assert "umount" in commands[0]
    assert "Orphan-EFGH" in commands[0]


def test_mount_is_read_only_falls_back_to_device_flag_for_unreachable_mounts() -> None:
    assert removable_storage.mount_is_read_only("/nonexistent/host/mount", True)
    assert not removable_storage.mount_is_read_only("/nonexistent/host/mount", False)


@pytest.mark.asyncio
async def test_cleanup_orphaned_mounts_only_removes_directory_after_successful_umount(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    commands: list[str] = []

    async def run(command: str) -> subprocess.CompletedProcess[str]:
        commands.append(command)
        return completed(returncode=32, stderr="target is busy")

    monkeypatch.setattr(os.path, "isdir", lambda path: str(path).startswith(str(removable_storage.MOUNT_ROOT)))
    monkeypatch.setattr(os, "listdir", lambda _path: ["Orphan-EFGH"])
    monkeypatch.setattr(os.path, "ismount", lambda _path: True)
    monkeypatch.setattr(removable_storage, "run_host", run)

    await removable_storage.cleanup_orphaned_mounts([])
    assert "umount -- " in commands[0]
    assert "&& sudo rmdir" in commands[0]
    assert "|| true" not in commands[0]


def test_device_name_keeps_kname_suffix_for_long_duplicate_names() -> None:
    node = {"kname": "/dev/sdb1", "label": "a" * 80}
    first = removable_storage.device_name(node, "/dev/sdb1", set())
    second = removable_storage.device_name(node, "/dev/sdb1", {first})
    assert second != first
    assert second.endswith("-sdb1")
    assert len(second) <= 64


@pytest.mark.asyncio
async def test_cleanup_orphaned_mounts_removes_empty_leftover_directory(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Leftover directory from a previous mount, not currently mounted (e.g. before a device reconnects).
    commands: list[str] = []

    async def run(command: str) -> subprocess.CompletedProcess[str]:
        commands.append(command)
        return completed()

    def fake_listdir(path: object) -> list[str]:
        return ["Orphan-EFGH"] if str(path) == str(removable_storage.MOUNT_ROOT) else []

    monkeypatch.setattr(os.path, "isdir", lambda path: str(path).startswith(str(removable_storage.MOUNT_ROOT)))
    monkeypatch.setattr(os, "listdir", fake_listdir)
    monkeypatch.setattr(os.path, "ismount", lambda _path: False)
    monkeypatch.setattr(removable_storage, "run_host", run)

    await removable_storage.cleanup_orphaned_mounts([])
    assert len(commands) == 1
    assert "rmdir" in commands[0]
    assert "umount" not in commands[0]


@pytest.mark.asyncio
async def test_cleanup_orphaned_mounts_preserves_nonempty_directory(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Safety net: never delete a directory that unexpectedly still holds data.
    commands: list[str] = []

    async def run(command: str) -> subprocess.CompletedProcess[str]:
        commands.append(command)
        return completed()

    def fake_listdir(path: object) -> list[str]:
        return ["Orphan-EFGH"] if str(path) == str(removable_storage.MOUNT_ROOT) else ["leftover.bin"]

    monkeypatch.setattr(os.path, "isdir", lambda path: str(path).startswith(str(removable_storage.MOUNT_ROOT)))
    monkeypatch.setattr(os, "listdir", fake_listdir)
    monkeypatch.setattr(os.path, "ismount", lambda _path: False)
    monkeypatch.setattr(removable_storage, "run_host", run)

    await removable_storage.cleanup_orphaned_mounts([])
    assert not commands


@pytest.mark.asyncio
async def test_cleanup_orphaned_mounts_ignores_currently_managed_devices(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    commands: list[str] = []

    async def run(command: str) -> subprocess.CompletedProcess[str]:
        commands.append(command)
        return completed()

    def fake_listdir(path: object) -> list[str]:
        assert str(path) == str(removable_storage.MOUNT_ROOT)
        return ["Dive-Logs-ABCD"]

    monkeypatch.setattr(os.path, "isdir", lambda path: str(path).startswith(str(removable_storage.MOUNT_ROOT)))
    monkeypatch.setattr(os, "listdir", fake_listdir)
    monkeypatch.setattr(removable_storage, "run_host", run)

    await removable_storage.cleanup_orphaned_mounts([device(mounted=True, managed=True)])
    assert not commands


@pytest.mark.asyncio
async def test_mount_device_uses_fixed_options_and_managed_target(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    discoveries = iter([[device()], [device(mounted=True, managed=True)]])
    commands: list[str] = []

    async def discover() -> list[removable_storage.StorageDevice]:
        return next(discoveries)

    async def run(command: str) -> subprocess.CompletedProcess[str]:
        commands.append(command)
        return completed()

    monkeypatch.setattr(removable_storage, "discover_devices", discover)
    monkeypatch.setattr(removable_storage, "run_host", run)
    result = await removable_storage.mount_device(removable_storage.DeviceRequest(path="/dev/sda1"))
    assert result.writable
    assert "rw,nosuid,nodev,noexec" in commands[0]
    assert "/usr/blueos/userdata/removable/Dive-Logs-ABCD" in commands[0]


@pytest.mark.asyncio
async def test_mount_device_cleans_up_when_mount_command_fails(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Race: the device is unplugged between discovery and the mount syscall itself, e.g.
    # "mount: ...: special device /dev/sda1 does not exist." (exit code 32) observed on real hardware.
    commands: list[str] = []

    async def discover() -> list[removable_storage.StorageDevice]:
        return [device()]

    async def run(command: str) -> subprocess.CompletedProcess[str]:
        commands.append(command)
        return completed(32, stderr="mount: special device /dev/sda1 does not exist.")

    monkeypatch.setattr(removable_storage, "discover_devices", discover)
    monkeypatch.setattr(removable_storage, "run_host", run)
    with pytest.raises(HTTPException, match="does not exist") as error:
        await removable_storage.mount_device(removable_storage.DeviceRequest(path="/dev/sda1"))
    assert error.value.status_code == 409
    assert "mount" in commands[0]
    assert "rmdir" in commands[1]
    assert "Dive-Logs-ABCD" in commands[1]


@pytest.mark.asyncio
async def test_mount_device_rejects_unknown_or_external_mount(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def missing() -> list[removable_storage.StorageDevice]:
        return []

    monkeypatch.setattr(removable_storage, "discover_devices", missing)
    with pytest.raises(HTTPException) as error:
        await removable_storage.mount_device(removable_storage.DeviceRequest(path="/dev/root"))
    assert error.value.status_code == 404

    external = device(mounted=True)
    external.mount_point = "/media/pi/disk"

    async def outside() -> list[removable_storage.StorageDevice]:
        return [external]

    monkeypatch.setattr(removable_storage, "discover_devices", outside)
    with pytest.raises(HTTPException) as error:
        await removable_storage.mount_device(removable_storage.DeviceRequest(path="/dev/sda1"))
    assert error.value.status_code == 409


@pytest.mark.asyncio
async def test_unmount_device_device_disappeared_entirely(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Simulates a device that was unplugged while mounted: lsblk no longer reports it at all, so there
    # is no API path left to unmount it directly; cleanup_orphaned_mounts() is what reclaims it instead.
    async def missing() -> list[removable_storage.StorageDevice]:
        return []

    monkeypatch.setattr(removable_storage, "discover_devices", missing)
    with pytest.raises(HTTPException) as error:
        await removable_storage.unmount_device(removable_storage.DeviceRequest(path="/dev/sda1"))
    assert error.value.status_code == 404


@pytest.mark.asyncio
async def test_unmount_device_reports_busy_device(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def discover() -> list[removable_storage.StorageDevice]:
        return [device(mounted=True, managed=True)]

    async def run(_command: str) -> subprocess.CompletedProcess[str]:
        return completed(32, stderr="target is busy")

    monkeypatch.setattr(removable_storage, "discover_devices", discover)
    monkeypatch.setattr(removable_storage, "run_host", run)
    with pytest.raises(HTTPException, match="target is busy") as error:
        await removable_storage.unmount_device(removable_storage.DeviceRequest(path="/dev/sda1"))
    assert error.value.status_code == 409


@pytest.mark.asyncio
async def test_unmount_succeeds_if_device_disappears_after_command(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def discover() -> list[removable_storage.StorageDevice]:
        return [device(mounted=True, managed=True)]

    async def run(_command: str) -> subprocess.CompletedProcess[str]:
        return completed()

    monkeypatch.setattr(removable_storage, "discover_devices", discover)
    monkeypatch.setattr(removable_storage, "run_host", run)
    result = await removable_storage.unmount_device(removable_storage.DeviceRequest(path="/dev/sda1"))
    assert not result.mounted
    assert result.mount_point is None


@pytest.mark.parametrize(
    "node, expected",
    [
        ({"mountpoints": ["/a", None, "/b"]}, ["/a", "/b"]),
        ({"mountpoint": "/legacy"}, ["/legacy"]),
        ({"mountpoint": ""}, []),
        ({"mountpoint": None}, []),
        ({}, []),
    ],
)
def test_mount_points_supports_old_and_new_lsblk_formats(node: dict[str, object], expected: list[str]) -> None:
    assert removable_storage.mount_points(node) == expected


def test_find_orphaned_mounts_skips_files_and_unreadable_entries(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    (tmp_path / "dropped-by-user.txt").write_text("hi")
    (tmp_path / "broken-link").symlink_to(tmp_path / "missing")
    (tmp_path / "empty").mkdir()
    monkeypatch.setattr(removable_storage, "MOUNT_ROOT", tmp_path)

    assert removable_storage.find_orphaned_mounts([]) == [(PurePosixPath(tmp_path / "empty"), False)]


def test_parse_lsblk_does_not_stat_mounts_outside_blueos(monkeypatch: pytest.MonkeyPatch) -> None:
    def fail(_path: str) -> None:
        raise AssertionError("statvfs must only run for managed mounts")

    monkeypatch.setattr(os, "statvfs", fail)
    devices = removable_storage.parse_lsblk(lsblk_payload())
    assert devices[1].mount_point == "/media/pi/logs"
