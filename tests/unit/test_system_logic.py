"""Unit tests for servers/system_logic.py. Cases S-BA, S-CM, S-TP and S-DS in docs/TEST_CASES.md.

Most tests replace psutil's answers with fake ones, so the results are always the same.
One test reads the REAL laptop and only checks the numbers make sense (it only looks).
"""

from collections import namedtuple
from typing import Any

import psutil
import pytest

from servers import system_logic
from servers.system_logic import (
    GB,
    MB,
    SystemToolError,
    battery,
    cpu_memory_usage,
    disk_space,
    top_processes,
)

Battery = namedtuple("Battery", "percent secsleft power_plugged")
Memory = namedtuple("Memory", "total available percent")
MemoryInfo = namedtuple("MemoryInfo", "rss")
Partition = namedtuple("Partition", "device mountpoint fstype opts")
Usage = namedtuple("Usage", "total used free percent")


# ---------- battery ----------


@pytest.mark.parametrize(("fake", "expected"), [
    (Battery(100, psutil.POWER_TIME_UNLIMITED, True),
     {"has_battery": True, "percent": 100, "plugged_in": True, "status": "full"}),
    (Battery(64.6, psutil.POWER_TIME_UNLIMITED, True),
     {"has_battery": True, "percent": 65, "plugged_in": True, "status": "charging"}),
    (Battery(42, 5400, False),
     {"has_battery": True, "percent": 42, "plugged_in": False, "status": "on battery", "minutes_left": 90}),
    (Battery(42, psutil.POWER_TIME_UNKNOWN, False),  # Windows has no estimate yet: no made-up number
     {"has_battery": True, "percent": 42, "plugged_in": False, "status": "on battery"}),
])
def test_battery(monkeypatch: pytest.MonkeyPatch, fake: Battery, expected: dict) -> None:
    """S-BA-01 to S-BA-04: full, charging, on battery with an estimate, on battery without one."""
    monkeypatch.setattr(system_logic.psutil, "sensors_battery", lambda: fake)
    assert battery() == expected


def test_no_battery(monkeypatch: pytest.MonkeyPatch) -> None:
    """S-BA-05: a desktop PC has no battery. Say so, do not crash."""
    monkeypatch.setattr(system_logic.psutil, "sensors_battery", lambda: None)
    result = battery()
    assert result["has_battery"] is False and "no battery" in result["note"]


# ---------- cpu_memory_usage ----------


def test_cpu_and_memory(monkeypatch: pytest.MonkeyPatch) -> None:
    """S-CM-01: percentages rounded, memory in GB (used = total - available, like Task Manager)."""
    monkeypatch.setattr(system_logic.psutil, "cpu_percent", lambda interval: 12.4)
    monkeypatch.setattr(system_logic.psutil, "cpu_count", lambda logical=True: 16)
    monkeypatch.setattr(system_logic.psutil, "virtual_memory", lambda: Memory(16 * GB, 4 * GB, 75.0))
    assert cpu_memory_usage() == {
        "cpu_percent": 12, "cpu_threads": 16, "memory_percent": 75,
        "memory_used_gb": 12.0, "memory_free_gb": 4.0, "memory_total_gb": 16.0,
    }


# ---------- top_processes ----------

CpuTimes = namedtuple("CpuTimes", "user system")

# (pid, name, memory in MB, CPU seconds used during the half-second between the two looks).
# None = Windows will not tell (like for the antivirus).
FAKE_PROCESSES = [
    (11, "chrome.exe", 500, 0.04), (12, "chrome.exe", 500, 0.04), (13, "chrome.exe", 500, 0.04),
    (20, "Code.exe", 900, 0.2),
    (0, "System Idle Process", 0, 7.0),
    (30, "MsMpEng.exe", None, None),
]


class FakeLook:
    """One process, as psutil.process_iter returns it: only the asked-for values, in .info."""

    def __init__(self, info: dict[str, Any]) -> None:
        self.info = info


@pytest.fixture
def fake_processes(monkeypatch: pytest.MonkeyPatch) -> list[list[str]]:
    """Chrome as 3 processes, VS Code, Windows' Idle process and the antivirus, with a fake clock.
    Returns what each look asked for, to check the number of looks and that no command line is read."""
    looks: list[list[str]] = []
    now = [0.0]

    def process_iter(attrs: list[str], ad_value: object) -> list[FakeLook]:
        second_look = len(looks) == 1
        looks.append(attrs)
        result = []
        for pid, name, memory_mb, cpu_seconds in FAKE_PROCESSES:
            used = 100.0 + (cpu_seconds or 0.0) if second_look else 100.0  # CPU seconds since it started
            info = {"pid": pid, "name": name,
                    "memory_info": None if memory_mb is None else MemoryInfo(memory_mb * MB),
                    "cpu_times": None if cpu_seconds is None else CpuTimes(used, 0.0)}
            result.append(FakeLook({key: info[key] for key in attrs}))
        return result

    monkeypatch.setattr(system_logic.psutil, "process_iter", process_iter)
    monkeypatch.setattr(system_logic.psutil, "cpu_count", lambda logical=True: 16)
    monkeypatch.setattr(system_logic, "clock", lambda: now[0])
    monkeypatch.setattr(system_logic, "wait", lambda seconds: now.__setitem__(0, now[0] + seconds))
    return looks


def test_top_by_memory_adds_up_same_named_processes(fake_processes: list) -> None:
    """S-TP-01: Chrome's 3 processes are one program with 1,500 MB, so it comes before VS Code.
    Memory needs only ONE look at the processes (each look takes ~1 s on Windows)."""
    result = top_processes(sort_by="memory", limit=10)
    first, second = result["programs"][:2]
    assert (first["name"], first["processes"], first["memory_mb"]) == ("chrome.exe", 3, 1500)
    assert (second["name"], second["memory_mb"]) == ("Code.exe", 900)
    assert result["processes_running"] == 6
    assert len(fake_processes) == 1


def test_top_by_cpu_ignores_the_idle_process(fake_processes: list) -> None:
    """S-TP-02: two looks 0.5 s apart. Code used 0.2 CPU seconds = 40% of one thread = 2.5% of
    16 threads. 'System Idle Process' shows FREE CPU, so it must never look like the busiest program."""
    result = top_processes(sort_by="cpu", limit=2)
    assert [(program["name"], program["cpu_percent"]) for program in result["programs"]] == [
        ("Code.exe", 2.5), ("chrome.exe", 1.5)]
    assert "System Idle Process" not in str(result)
    assert len(fake_processes) == 2


@pytest.mark.parametrize("sort_by", ["memory", "cpu"])
def test_protected_processes_do_not_crash(fake_processes: list, sort_by: str) -> None:
    """S-TP-03: Windows hides some processes' numbers (antivirus). They count as 0, never crash."""
    names = [program["name"] for program in top_processes(sort_by=sort_by, limit=25)["programs"]]
    assert "MsMpEng.exe" in names


def test_only_names_never_command_lines(fake_processes: list) -> None:
    """S-TP-04 (privacy): a command line can hold a password or token, so it is never even read."""
    top_processes(sort_by="cpu")
    for attrs in fake_processes:
        assert set(attrs) <= {"pid", "name", "memory_info", "cpu_times"}


@pytest.mark.parametrize(("arguments", "reason"), [
    ({"sort_by": "speed"}, "sort_by must be 'memory' or 'cpu'"),
    ({"limit": 0}, "between 1 and 25"),
    ({"limit": 26}, "between 1 and 25"),
])
def test_top_bad_arguments(arguments: dict, reason: str) -> None:
    """S-TP-05"""
    with pytest.raises(SystemToolError, match=reason):
        top_processes(**arguments)


# ---------- disk_space ----------


def test_disk_space_skips_cd_drives_and_empty_card_readers(monkeypatch: pytest.MonkeyPatch) -> None:
    """S-DS-01 and S-DS-02"""
    partitions = [
        Partition("C:\\", "C:\\", "NTFS", "rw,fixed"),
        Partition("E:\\", "E:\\", "", "cdrom"),
        Partition("F:\\", "F:\\", "FAT32", "rw,removable"),  # a card reader with no card in it
    ]

    def disk_usage(mountpoint: str) -> Usage:
        if mountpoint == "F:\\":
            raise OSError("The device is not ready")
        return Usage(500 * GB, 380 * GB, 120 * GB, 76.0)

    monkeypatch.setattr(system_logic.psutil, "disk_partitions", lambda all=False: partitions)
    monkeypatch.setattr(system_logic.psutil, "disk_usage", disk_usage)
    assert disk_space() == {"drives": [
        {"drive": "C:\\", "total_gb": 500.0, "used_gb": 380.0, "free_gb": 120.0, "percent_used": 76}]}


# ---------- The real laptop (only looks) ----------


def test_real_laptop_numbers_make_sense() -> None:
    """S-REAL: the real numbers from this laptop are in sensible ranges."""
    usage = cpu_memory_usage()
    assert 0 <= usage["cpu_percent"] <= 100 and usage["memory_total_gb"] > 1
    assert any(drive["drive"].upper().startswith("C:") for drive in disk_space()["drives"])
    top = top_processes(limit=5)
    assert 1 <= len(top["programs"]) <= 5 and top["processes_running"] > 10
