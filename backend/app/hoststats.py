"""Local device stats: CPU, memory, GPUs and temperatures.

Reads /proc, /sys and (when available) nvidia-smi. Values are live samples
only and are never stored. The functions are split into pure parsers so
tests can use fixture files and strings.
"""
from __future__ import annotations

import glob
import os
import signal
import subprocess
import threading
import time
from pathlib import Path

_cpu_lock = threading.Lock()
_prev_cpu: tuple[float, float] | None = None

_CPU_HWMON_NAMES = {"k10temp", "coretemp", "zenpower", "cpu_thermal", "cpu-thermal"}
_GPU_DRIVER_NAMES = {
    "amdgpu": "AMD Radeon GPU",
    "radeon": "AMD Radeon GPU",
    "i915": "Intel GPU",
    "xe": "Intel GPU",
    "nouveau": "NVIDIA GPU (nouveau)",
}


# ---------------------------------------------------------------------------
# CPU
# ---------------------------------------------------------------------------


def parse_proc_stat_line(text: str) -> tuple[float, float] | None:
    """Parse the aggregate 'cpu' line into (total, idle) jiffies."""
    for line in text.splitlines():
        parts = line.split()
        if not parts or parts[0] != "cpu":
            continue
        try:
            values = [float(v) for v in parts[1:]]
        except ValueError:
            return None
        if len(values) < 4:
            return None
        idle = values[3] + (values[4] if len(values) > 4 else 0.0)
        return sum(values), idle
    return None


def cpu_percent(prev: tuple[float, float] | None, cur: tuple[float, float] | None) -> float | None:
    """Return busy percent between two samples, or None if not measurable."""
    if prev is None or cur is None:
        return None
    total_delta = cur[0] - prev[0]
    idle_delta = cur[1] - prev[1]
    if total_delta <= 0:
        return None
    busy = max(0.0, min(100.0, 100.0 * (total_delta - idle_delta) / total_delta))
    return round(busy, 1)


def _proc_stat_sample() -> tuple[float, float] | None:
    try:
        return parse_proc_stat_line(Path("/proc/stat").read_text(encoding="utf-8"))
    except OSError:
        return None


def cpu_usage_percent() -> float | None:
    """Return current CPU busy percent using samples from the previous call."""
    global _prev_cpu
    with _cpu_lock:
        current = _proc_stat_sample()
        if current is None:
            return None
        if _prev_cpu is None:
            time.sleep(0.1)
            previous = current
            current = _proc_stat_sample()
        else:
            previous = _prev_cpu
        _prev_cpu = current
        return cpu_percent(previous, current)


def cpu_temperature_c(hwmon_root: str | os.PathLike[str] = "/sys/class/hwmon") -> float | None:
    """Return the highest CPU package temperature in Celsius, if readable."""
    readings: list[float] = []
    for hwmon in sorted(glob.glob(str(Path(hwmon_root) / "hwmon*"))):
        try:
            name = (Path(hwmon) / "name").read_text(encoding="utf-8").strip().lower()
        except OSError:
            continue
        if name not in _CPU_HWMON_NAMES:
            continue
        for temp_file in sorted(Path(hwmon).glob("temp*_input")):
            try:
                raw = float(temp_file.read_text(encoding="utf-8").strip())
            except (OSError, ValueError):
                continue
            readings.append(raw / 1000.0)
    if not readings:
        return None
    return round(max(readings), 1)


# ---------------------------------------------------------------------------
# Memory
# ---------------------------------------------------------------------------


def parse_meminfo(text: str) -> dict[str, float]:
    """Parse /proc/meminfo into kB values for MemTotal and MemAvailable."""
    values: dict[str, float] = {}
    for line in text.splitlines():
        if ":" not in line:
            continue
        key, rest = line.split(":", 1)
        if key not in ("MemTotal", "MemAvailable", "MemFree"):
            continue
        parts = rest.split()
        if not parts:
            continue
        try:
            values[key] = float(parts[0])
        except ValueError:
            continue
    return values


def memory_usage(prev_text: str | None = None) -> dict[str, float | None]:
    """Return memory totals, available memory and percent from /proc/meminfo-style text."""
    empty = {"total_mb": None, "used_mb": None, "available_mb": None, "usage_percent": None}
    if prev_text is None:
        try:
            prev_text = Path("/proc/meminfo").read_text(encoding="utf-8")
        except OSError:
            return empty
    info = parse_meminfo(prev_text)
    total_kb = info.get("MemTotal")
    available_kb = info.get("MemAvailable")
    if total_kb is None or available_kb is None or total_kb <= 0:
        return empty
    used_kb = max(0.0, total_kb - available_kb)
    return {
        "total_mb": round(total_kb / 1024.0, 1),
        "used_mb": round(used_kb / 1024.0, 1),
        "available_mb": round(available_kb / 1024.0, 1),
        "usage_percent": round(100.0 * used_kb / total_kb, 1),
    }


# ---------------------------------------------------------------------------
# GPUs
# ---------------------------------------------------------------------------


def _to_float(value: str) -> float | None:
    text = value.strip()
    if not text or "N/A" in text or "[" in text:
        return None
    try:
        return float(text)
    except ValueError:
        return None


def parse_nvidia_smi(text: str) -> list[dict[str, object]]:
    """Parse `nvidia-smi --query-gpu=... --format=csv,noheader,nounits` output."""
    gpus: list[dict[str, object]] = []
    for line in text.splitlines():
        line = line.strip()
        if not line:
            continue
        parts = [p.strip() for p in line.split(",")]
        if len(parts) < 6:
            continue
        try:
            index = int(parts[0])
        except ValueError:
            continue
        gpus.append(
            {
                "source_index": index,
                "name": parts[1] or "NVIDIA GPU",
                "utilization_percent": _to_float(parts[2]),
                "memory_used_mb": _to_float(parts[3]),
                "memory_total_mb": _to_float(parts[4]),
                "temperature_c": (
                    round(value, 1)
                    if (value := _to_float(parts[5])) is not None
                    else None
                ),
            }
        )
    return gpus


def _run_in_new_process_group(
    args: list[str], timeout: float
) -> subprocess.CompletedProcess[str] | None:
    """Run a command in its own process group with a hard timeout.

    Return None when the command times out. Kill the whole group so child
    processes cannot keep pipes open and block the caller.
    """
    proc = subprocess.Popen(
        args,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        start_new_session=True,
    )
    try:
        stdout, stderr = proc.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except OSError:
            try:
                proc.kill()
            except OSError:
                pass
        try:
            proc.wait(timeout=0.2)
        except subprocess.TimeoutExpired:
            pass
        for stream in (proc.stdout, proc.stderr):
            if stream is not None:
                try:
                    stream.close()
                except OSError:
                    pass
        return None
    return subprocess.CompletedProcess(args, proc.returncode, stdout, stderr)


def read_nvidia_gpus(timeout: float = 1.5) -> list[dict[str, object]]:
    args = [
        "nvidia-smi",
        "--query-gpu=index,name,utilization.gpu,memory.used,memory.total,temperature.gpu",
        "--format=csv,noheader,nounits",
    ]
    try:
        proc = _run_in_new_process_group(args, timeout)
    except OSError:
        return []
    if proc is None or proc.returncode != 0 or not proc.stdout.strip():
        return []
    return parse_nvidia_smi(proc.stdout)


def _read_text(path: Path) -> str | None:
    try:
        return path.read_text(encoding="utf-8").strip()
    except OSError:
        return None


def read_amd_gpus(drm_root: str | os.PathLike[str] = "/sys/class/drm") -> list[dict[str, object]]:
    """Read GPU usage, VRAM and temperature from /sys/class/drm cards."""
    gpus: list[dict[str, object]] = []
    for card in sorted(glob.glob(str(Path(drm_root) / "card*"))):
        # Skip connector entries such as card0-eDP-1.
        name = Path(card).name
        if "-" in name:
            continue
        device = Path(card) / "device"
        busy_text = _read_text(device / "gpu_busy_percent")
        if busy_text is None:
            continue
        driver = ""
        uevent = _read_text(device / "uevent") or ""
        for line in uevent.splitlines():
            if line.startswith("DRIVER="):
                driver = line.split("=", 1)[1].strip().lower()
                break
        util = _to_float(busy_text)
        temp_c: float | None = None
        temp_files = sorted(glob.glob(str(device / "hwmon" / "hwmon*" / "temp1_input")))
        if temp_files:
            raw_temp = _read_text(Path(temp_files[0]))
            if raw_temp is not None:
                try:
                    temp_c = round(float(raw_temp) / 1000.0, 1)
                except ValueError:
                    temp_c = None
        vram_total_bytes = _to_float(_read_text(device / "mem_info_vram_total") or "")
        vram_used_bytes = _to_float(_read_text(device / "mem_info_vram_used") or "")
        gpus.append(
            {
                "name": _GPU_DRIVER_NAMES.get(driver, driver.upper() if driver else "GPU"),
                "driver": driver or "unknown",
                "utilization_percent": util,
                "memory_used_mb": round(vram_used_bytes / (1024 * 1024), 1) if vram_used_bytes is not None else None,
                "memory_total_mb": round(vram_total_bytes / (1024 * 1024), 1) if vram_total_bytes is not None else None,
                "temperature_c": temp_c,
            }
        )
    return gpus


def collect_host_stats() -> dict[str, object]:
    """Collect one snapshot of device stats. Never raises for missing sensors."""
    gpus: list[dict[str, object]] = []
    for gpu in read_nvidia_gpus():
        gpus.append(
            {
                "index": len(gpus),
                "name": gpu["name"],
                "vendor": "nvidia",
                "utilization_percent": gpu["utilization_percent"],
                "memory_used_mb": gpu["memory_used_mb"],
                "memory_total_mb": gpu["memory_total_mb"],
                "temperature_c": gpu["temperature_c"],
            }
        )
    for gpu in read_amd_gpus():
        gpus.append(
            {
                "index": len(gpus),
                "name": gpu["name"],
                "vendor": gpu["driver"],
                "utilization_percent": gpu["utilization_percent"],
                "memory_used_mb": gpu["memory_used_mb"],
                "memory_total_mb": gpu["memory_total_mb"],
                "temperature_c": gpu["temperature_c"],
            }
        )
    memory = memory_usage()
    return {
        "generated_at": time.time(),
        "cpu": {
            "usage_percent": cpu_usage_percent(),
            "temperature_c": cpu_temperature_c(),
        },
        "memory": memory,
        "gpus": gpus,
    }
