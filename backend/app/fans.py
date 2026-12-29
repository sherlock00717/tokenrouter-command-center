"""Fan discovery and control through Linux hwmon sysfs.

Fans are read from /sys/class/hwmon (override with TRCC_HWMON_ROOT for tests).
Manual mode writes pwmN_enable=1 and pwmN (0-255). Automatic mode writes
pwmN_enable=2. Writes only work when the app user has write permission on the
sysfs files. Read-only fans are listed with their speed and temperature.
"""
from __future__ import annotations

import glob
import os
import re
import time
from pathlib import Path
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field

from .deps import AuthContext, require_api_auth, require_mutation_auth

router = APIRouter()

_ID_RE = re.compile(r"^(hwmon\d+):(pwm|fan)(\d+)$")


class FanError(Exception):
    pass


class FanNotFoundError(FanError):
    pass


class FanInvalidError(FanError):
    pass


class FanPermissionError(FanError):
    pass


class FanWriteError(FanError):
    pass


class FanControlPayload(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)

    mode: Literal["auto", "manual"]
    percent: int | None = Field(default=None, ge=0, le=100)


def hwmon_root() -> Path:
    return Path(os.environ.get("TRCC_HWMON_ROOT", "/sys/class/hwmon"))


def _read_text(path: Path) -> str | None:
    try:
        return path.read_text(encoding="utf-8").strip()
    except OSError:
        return None


def _read_int(path: Path) -> int | None:
    text = _read_text(path)
    if text is None or text == "":
        return None
    try:
        return int(text)
    except ValueError:
        return None


def _read_temp_c(path: Path | None) -> float | None:
    if path is None:
        return None
    text = _read_text(path)
    if text is None or text == "":
        return None
    try:
        return round(float(text) / 1000.0, 1)
    except ValueError:
        return None


def _temp_for_channel(base: Path, index: int) -> float | None:
    preferred = base / f"temp{index}_input"
    if preferred.exists():
        return _read_temp_c(preferred)
    temps = sorted(glob.glob(str(base / "temp*_input")))
    if temps:
        return _read_temp_c(Path(temps[0]))
    return None


def _mode_from_enable(enable: int | None, has_pwm: bool) -> str:
    if enable == 1:
        return "manual"
    if enable == 0:
        return "off"
    if enable is not None and enable >= 2:
        return "auto"
    return "manual" if has_pwm else "auto"


def _writable(path: Path | None) -> bool:
    return bool(path is not None and os.access(path, os.W_OK))


def _channel(
    hwmon_dir: Path,
    chip: str,
    index: int,
    pwm_path: Path | None,
    rpm_path: Path | None,
) -> dict[str, Any]:
    enable_path = hwmon_dir / f"pwm{index}_enable"
    if not enable_path.exists():
        enable_path = None
    pwm = _read_int(pwm_path) if pwm_path is not None else None
    enable = _read_int(enable_path) if enable_path is not None else None
    rpm = _read_int(rpm_path) if rpm_path is not None else None
    label = None
    for candidate in (hwmon_dir / f"pwm{index}_label", hwmon_dir / f"fan{index}_label"):
        text = _read_text(candidate)
        if text:
            label = text
            break
    mode = _mode_from_enable(enable, pwm is not None)
    controllable = _writable(pwm_path) or (enable_path is not None and _writable(enable_path))
    if pwm_path is None and enable_path is None:
        controllable = False
    return {
        "id": f"{hwmon_dir.name}:pwm{index}" if pwm_path is not None else f"{hwmon_dir.name}:fan{index}",
        "name": label or f"{chip} fan {index}",
        "chip": chip,
        "label": label,
        "mode": mode,
        "percent": round(pwm * 100.0 / 255.0) if pwm is not None else None,
        "rpm": rpm,
        "temperature_c": _temp_for_channel(hwmon_dir, index),
        "controllable": controllable,
        "auto_supported": bool(enable_path is not None and _writable(enable_path)),
        "has_pwm": pwm_path is not None,
        "source": "hwmon",
    }


def discover_fans(root: Path | None = None) -> list[dict[str, Any]]:
    """List readable/controllable hwmon fans and read-only fan tachometers."""
    base_root = Path(root) if root is not None else hwmon_root()
    fans: list[dict[str, Any]] = []
    if not base_root.is_dir():
        return fans
    for hwmon in sorted(glob.glob(str(base_root / "hwmon*"))):
        hwmon_dir = Path(hwmon)
        if not hwmon_dir.is_dir():
            continue
        chip = _read_text(hwmon_dir / "name") or hwmon_dir.name
        try:
            entries = sorted(hwmon_dir.iterdir())
        except OSError:
            continue
        pwm_paths: dict[int, Path] = {}
        fan_paths: dict[int, Path] = {}
        for entry in entries:
            match = re.fullmatch(r"pwm(\d+)", entry.name)
            if match:
                pwm_paths[int(match.group(1))] = entry
                continue
            match = re.fullmatch(r"fan(\d+)_input", entry.name)
            if match:
                fan_paths[int(match.group(1))] = entry
        used: set[int] = set()
        for index in sorted(pwm_paths):
            used.add(index)
            fans.append(
                _channel(
                    hwmon_dir,
                    chip,
                    index,
                    pwm_paths[index],
                    fan_paths.get(index),
                )
            )
        for index in sorted(fan_paths):
            if index in used:
                continue
            fans.append(_channel(hwmon_dir, chip, index, None, fan_paths[index]))
    return fans


def _write_file(path: Path, value: str) -> None:
    try:
        path.write_text(value, encoding="utf-8")
    except PermissionError as exc:
        raise FanPermissionError(
            "This fan is read-only. The app user cannot write to its hwmon controls."
        ) from exc
    except OSError as exc:
        raise FanWriteError(f"The fan control write failed: {exc.strerror or type(exc).__name__}.") from exc


def set_fan(
    fan_id: str,
    *,
    mode: str,
    percent: int | None = None,
    root: Path | None = None,
) -> dict[str, Any]:
    """Set one fan to automatic or manual mode."""
    base_root = Path(root) if root is not None else hwmon_root()
    match = _ID_RE.fullmatch(str(fan_id or ""))
    if not match:
        raise FanNotFoundError("Fan not found.")
    hwmon_name, kind, index_text = match.group(1), match.group(2), match.group(3)
    index = int(index_text)
    hwmon_dir = base_root / hwmon_name
    if not hwmon_dir.is_dir():
        raise FanNotFoundError("Fan not found.")
    pwm_path: Path | None = hwmon_dir / f"pwm{index}"
    enable_path: Path | None = hwmon_dir / f"pwm{index}_enable"
    if kind == "fan" or not pwm_path.exists():
        pwm_path = None
    if enable_path is not None and not enable_path.exists():
        enable_path = None
    if pwm_path is None and enable_path is None:
        raise FanInvalidError("This fan has no speed control, only a speed sensor.")

    current = next(
        (fan for fan in discover_fans(base_root) if fan["id"] == fan_id),
        None,
    )
    if current is None:
        raise FanNotFoundError("Fan not found.")
    if mode not in ("auto", "manual"):
        raise FanInvalidError("mode must be 'auto' or 'manual'.")
    if mode == "manual":
        if (
            isinstance(percent, bool)
            or not isinstance(percent, int)
            or percent < 0
            or percent > 100
        ):
            raise FanInvalidError("percent must be an integer from 0 to 100.")
    if not current.get("controllable"):
        raise FanPermissionError(
            "This fan is read-only. The app user cannot write to its hwmon controls."
        )

    if mode == "auto":
        if enable_path is None:
            raise FanInvalidError("This fan has no automatic mode control.")
        _write_file(enable_path, "2")
    else:
        if enable_path is not None:
            _write_file(enable_path, "1")
        if pwm_path is None:
            raise FanInvalidError("This fan has no manual speed control.")
        _write_file(pwm_path, str(round(int(percent or 0) * 255 / 100)))

    refreshed = next(
        (fan for fan in discover_fans(base_root) if fan["id"] == fan_id),
        None,
    )
    if refreshed is None:
        raise FanNotFoundError("Fan not found after update.")
    return refreshed


def fan_setup_command() -> str:
    """Path of the one-time root helper that grants pwm write access."""
    return str(Path(__file__).resolve().parents[2] / "scripts" / "install-fan-permissions")


@router.get("/api/fans")
def fans_list(_: AuthContext = Depends(require_api_auth)) -> dict[str, Any]:
    fans = discover_fans()
    setup_command = fan_setup_command()
    read_only = [fan for fan in fans if fan.get("has_pwm") and not fan.get("controllable")]
    permission_hint = None
    if read_only:
        permission_hint = (
            "Some fan controls are read-only because hwmon pwm files are root-owned. "
            f"Run '{setup_command}' once as root to let the service user write pwm controls, "
            "then refresh this page."
        )
    return {
        "generated_at": time.time(),
        "fans": fans,
        "controllable": any(fan["controllable"] for fan in fans),
        "setup_command": setup_command,
        "permission_hint": permission_hint,
        "notes": (
            "Fan control uses Linux hwmon sysfs. Fans without write permission are shown "
            "read-only. Missing fan sensors mean this device does not expose them to the operating system."
        ),
    }


@router.put("/api/fans/{fan_id}")
def fan_update(
    fan_id: str,
    payload: FanControlPayload,
    _: AuthContext = Depends(require_mutation_auth),
) -> dict[str, Any]:
    try:
        fan = set_fan(fan_id, mode=payload.mode, percent=payload.percent)
    except FanNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    except FanInvalidError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except FanPermissionError as exc:
        raise HTTPException(status_code=409, detail=str(exc))
    except FanWriteError as exc:
        raise HTTPException(status_code=500, detail=str(exc))
    return {"ok": True, "fan": fan}
