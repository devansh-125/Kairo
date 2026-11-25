"""System tools logic: the plain functions behind system_server's MCP tools.

Layer 1 (plain functions). READ only: they LOOK at this laptop (battery, CPU, memory,
running programs, disks) and never change anything. The numbers come from psutil,
a library that asks Windows for them (the same numbers Task Manager shows).
Privacy: only program NAMES are returned, never command lines (they can hold tokens),
window titles, file names or user names.
Tests: S-BA, S-CM, S-TP and S-DS in TEST_CASES.md.
"""

import time
from typing import Any

import psutil

GB = 1024 ** 3
MB = 1024 ** 2
CPU_SAMPLE_SECONDS = 0.5   # CPU use is measured over a short moment, like a speedometer
MAX_PROGRAMS = 25
SORT_CHOICES = ("memory", "cpu")
# Not real programs: the "Idle" process shows how much CPU is FREE, so it would always look busiest.
NOT_PROGRAMS = {"system idle process", "idle", ""}

# The clock and the pause, as names tests can replace (so tests never really wait).
clock = time.monotonic
wait = time.sleep


class SystemToolError(ValueError):
    """An expected problem, like a bad argument. The message is written for the model."""


def battery() -> dict[str, Any]:
    """Battery level, charger plugged in or not, and minutes left when on battery."""
    info = psutil.sensors_battery()
    if info is None:
        return {"has_battery": False, "note": "This PC has no battery, or Windows does not report one."}
    percent = round(info.percent)
    plugged_in = bool(info.power_plugged)
    result: dict[str, Any] = {
        "has_battery": True,
        "percent": percent,
        "plugged_in": plugged_in,
        "status": _battery_status(percent, plugged_in),
    }
    if not plugged_in and isinstance(info.secsleft, int) and info.secsleft > 0:
        result["minutes_left"] = info.secsleft // 60  # Windows' own estimate; it changes with use
    return result


def cpu_memory_usage() -> dict[str, Any]:
    """How busy the processor is (measured over half a second) and how much memory is in use."""
    cpu = psutil.cpu_percent(interval=CPU_SAMPLE_SECONDS)
    memory = psutil.virtual_memory()
    return {
        "cpu_percent": round(cpu),
        "cpu_threads": psutil.cpu_count(logical=True),
        "memory_percent": round(memory.percent),
        "memory_used_gb": _gb(memory.total - memory.available),
        "memory_free_gb": _gb(memory.available),
        "memory_total_gb": _gb(memory.total),
    }


def top_processes(sort_by: str = "memory", limit: int = 10) -> dict[str, Any]:
    """The programs using the most memory or CPU right now.

    Processes with the same name are added together: Chrome runs as 30 processes
    but is one program. CPU is a share of the WHOLE processor (all threads = 100%).
    One look at all ~400 processes takes about 1 second on Windows, so memory needs
    one look, and CPU needs two looks half a second apart (see DEVLOG: 5 s -> 1 s).
    """
    if sort_by not in SORT_CHOICES:
        raise SystemToolError(f"sort_by must be 'memory' or 'cpu', got '{sort_by}'.")
    if not 1 <= limit <= MAX_PROGRAMS:
        raise SystemToolError(f"limit must be between 1 and {MAX_PROGRAMS}, got {limit}.")

    by_cpu = sort_by == "cpu"
    started = clock()
    processes = [process.info for process in psutil.process_iter(
        ["pid", "name", "memory_info"] + (["cpu_times"] if by_cpu else []), ad_value=None)]
    cpu_share: dict[int, float] = {}
    if by_cpu:
        wait(CPU_SAMPLE_SECONDS)
        cpu_share = _cpu_shares(processes, seconds=clock() - started)

    programs: dict[str, dict[str, Any]] = {}
    for process in processes:
        name = process.get("name") or ""
        if name.lower() in NOT_PROGRAMS:
            continue
        program = programs.setdefault(name, {"name": name, "processes": 0, "memory_mb": 0.0})
        memory = process.get("memory_info")
        program["processes"] += 1
        program["memory_mb"] += memory.rss / MB if memory else 0.0
        if by_cpu:
            program["cpu_percent"] = program.get("cpu_percent", 0.0) + cpu_share.get(process["pid"], 0.0)

    key = "cpu_percent" if by_cpu else "memory_mb"
    ranked = sorted(programs.values(), key=lambda program: program[key], reverse=True)[:limit]
    for program in ranked:
        program["memory_mb"] = round(program["memory_mb"])
        if by_cpu:
            program["cpu_percent"] = round(program["cpu_percent"], 1)
    return {"sort_by": sort_by, "programs": ranked, "programs_running": len(programs),
            "processes_running": len(processes)}


def disk_space() -> dict[str, Any]:
    """Size, used and free space of every drive (C:, D:, a USB stick...). CD drives are skipped."""
    drives = []
    for partition in psutil.disk_partitions(all=False):
        if "cdrom" in partition.opts or not partition.fstype:
            continue
        try:
            usage = psutil.disk_usage(partition.mountpoint)
        except OSError:  # a card reader with no card, a drive that was just removed
            continue
        drives.append({
            "drive": partition.mountpoint,
            "total_gb": _gb(usage.total),
            "used_gb": _gb(usage.used),
            "free_gb": _gb(usage.free),
            "percent_used": round(usage.percent),
        })
    return {"drives": drives}


# ---------- Helpers ----------


def _battery_status(percent: int, plugged_in: bool) -> str:
    if not plugged_in:
        return "on battery"
    return "full" if percent >= 100 else "charging"


def _cpu_shares(before: list[dict[str, Any]], seconds: float) -> dict[int, float]:
    """Each process's share of the whole processor between two looks, in percent.

    Windows counts the CPU seconds each process has used since it started. Look twice:
    0.2 CPU seconds used in 0.5 s = 40% of one thread; with 16 threads, 2.5% of the whole CPU.
    """
    threads = psutil.cpu_count(logical=True) or 1
    used_before = {process["pid"]: _cpu_seconds(process.get("cpu_times")) for process in before}
    shares = {}
    for process in psutil.process_iter(["pid", "cpu_times"], ad_value=None):
        pid = process.info["pid"]
        if pid in used_before:  # a process that started in between has no "before"
            used = _cpu_seconds(process.info.get("cpu_times")) - used_before[pid]
            shares[pid] = max(0.0, used) / max(seconds, 0.001) / threads * 100
    return shares


def _cpu_seconds(times: Any) -> float:
    """CPU seconds a process has used (0 if Windows will not tell, like for antivirus)."""
    return times.user + times.system if times else 0.0


def _gb(size_bytes: float) -> float:
    return round(size_bytes / GB, 1)
