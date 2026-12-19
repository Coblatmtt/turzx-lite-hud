"""In-process Windows telemetry. Optional probes report missing values as None."""

from __future__ import annotations

import ctypes
import logging
import os
import re
import struct
import winreg
from ctypes import wintypes
from pathlib import Path
from typing import Any

import psutil

LOG = logging.getLogger(__name__)


class _GUID(ctypes.Structure):
    _fields_ = [
        ("Data1", ctypes.c_uint32),
        ("Data2", ctypes.c_uint16),
        ("Data3", ctypes.c_uint16),
        ("Data4", ctypes.c_uint8 * 8),
    ]

    @classmethod
    def from_str(cls, text: str) -> _GUID:
        p = text.strip("{}").split("-")
        return cls(
            int(p[0], 16),
            int(p[1], 16),
            int(p[2], 16),
            (ctypes.c_uint8 * 8)(*bytes.fromhex(p[3] + p[4])),
        )


def _vtbl_fn(ptr: ctypes.c_void_p, idx: int, restype: Any, *argtypes: Any) -> Any:
    vtbl = ctypes.cast(ptr, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p))).contents
    return ctypes.WINFUNCTYPE(restype, ctypes.c_void_p, *argtypes)(vtbl[idx])


# SM2 uses packed fields. The timestamp is the only 64-bit header field.
SM2_HEADER = struct.Struct("<IIIqIIIIII")


def reading_layout(data):
    if len(data) < SM2_HEADER.size:
        raise ValueError("Short SM2 header")
    signature, version, _, _, _, _, _, offset, size, count = SM2_HEADER.unpack_from(data)
    total = offset + size * count
    if (
        signature != 0x53695748
        or version not in (1, 2)
        or offset < SM2_HEADER.size
        or not 316 <= size <= 4096
        or not 1 <= count <= 8192
        or total > 16 * 1024 * 1024
    ):
        raise ValueError("Unsupported SM2 layout")
    return offset, size, total


def parse_hwinfo(data):
    offset, size, total = reading_layout(data)
    if len(data) < total:
        raise ValueError("Truncated SM2 mapping")
    for pos in range(offset, total, size):
        if struct.unpack_from("<I", data, pos)[0] != 1:
            continue
        label = data[pos + 12 : pos + 140].split(bytes(1), 1)[0].lower()
        if any(key in label for key in (b"tctl", b"tdie", b"cpu package")):
            value = struct.unpack_from("<d", data, pos + 284)[0]
            if 0 < value < 130:
                return round(value, 1)
    return None


class CpuTempProbe:
    """读取 CPU 实时封装温度（优先 HWiNFO64 共享内存，可选自定义 CLR 桥接）。"""

    _CLSID_META = _GUID.from_str("{9280188D-0E8E-4867-B30C-7FA83884E8DE}")
    _IID_META = _GUID.from_str("{D332DB9E-B9B3-4125-8207-A14884F53216}")
    _IID_RT_INFO = _GUID.from_str("{BD39D1D2-BA2F-486A-89B0-B4B0CB466891}")
    _CLSID_RT_HOST = _GUID.from_str("{90F1A06E-7712-4762-86B5-7A5EBA6BDB02}")
    _IID_RT_HOST = _GUID.from_str("{90F1A06C-7712-4762-86B5-7A5EBA6BDB02}")

    def __init__(self) -> None:
        dll_env = os.environ.get("TURZX_CPU_TEMP_DLL", "").strip()
        self._dll_path: Path | None = Path(dll_env) if dll_env else None
        self._clr_type = os.environ.get("TURZX_CPU_TEMP_TYPE", "").strip()
        self._clr_method = os.environ.get("TURZX_CPU_TEMP_METHOD", "QueryCpuTempDeciC").strip()
        self._rt_host = ctypes.c_void_p()
        self._exec_fn: Any = None
        self._clr_disabled = not (
            os.environ.get("TURZX_CPU_TEMP_ENABLE") == "1"
            and self._dll_path
            and self._dll_path.is_absolute()
            and not str(self._dll_path).startswith("\\\\")
            and self._dll_path.suffix.lower() == ".dll"
            and self._clr_type
            and self._clr_method
        )

    def _init_clr(self) -> bool:
        if self._clr_disabled:
            return False
        if self._exec_fn is not None and self._rt_host.value:
            return True
        if self._dll_path is None or not self._dll_path.is_file():
            self._clr_disabled = True
            return False

        meta = ctypes.c_void_p()
        info = ctypes.c_void_p()
        host = ctypes.c_void_p()
        try:
            mscoree = ctypes.WinDLL("mscoree.dll")
            mscoree.CLRCreateInstance.argtypes = [
                ctypes.POINTER(_GUID),
                ctypes.POINTER(_GUID),
                ctypes.POINTER(ctypes.c_void_p),
            ]
            mscoree.CLRCreateInstance.restype = ctypes.c_int32
            if (
                mscoree.CLRCreateInstance(
                    ctypes.byref(self._CLSID_META), ctypes.byref(self._IID_META), ctypes.byref(meta)
                )
                < 0
            ):
                raise RuntimeError("CLRCreateInstance failed")

            get_rt = _vtbl_fn(
                meta,
                3,
                ctypes.c_int32,
                ctypes.c_wchar_p,
                ctypes.POINTER(_GUID),
                ctypes.POINTER(ctypes.c_void_p),
            )
            if get_rt(meta, "v4.0.30319", ctypes.byref(self._IID_RT_INFO), ctypes.byref(info)) < 0:
                raise RuntimeError("GetRuntime failed")

            get_if = _vtbl_fn(
                info,
                9,
                ctypes.c_int32,
                ctypes.POINTER(_GUID),
                ctypes.POINTER(_GUID),
                ctypes.POINTER(ctypes.c_void_p),
            )
            if (
                get_if(
                    info,
                    ctypes.byref(self._CLSID_RT_HOST),
                    ctypes.byref(self._IID_RT_HOST),
                    ctypes.byref(host),
                )
                < 0
            ):
                raise RuntimeError("GetInterface failed")

            if _vtbl_fn(host, 3, ctypes.c_int32)(host) < 0:
                raise RuntimeError("CLR Start failed")

            self._exec_fn = _vtbl_fn(
                host,
                11,
                ctypes.c_int32,
                ctypes.c_wchar_p,
                ctypes.c_wchar_p,
                ctypes.c_wchar_p,
                ctypes.c_wchar_p,
                ctypes.POINTER(ctypes.c_uint32),
            )
            self._rt_host = host
            return True
        except (OSError, ValueError, RuntimeError, AttributeError, ctypes.ArgumentError):
            self._clr_disabled = True
            return False
        finally:
            for p in (info, meta, host if not self._exec_fn else None):
                if p is not None and p.value:
                    try:
                        _vtbl_fn(p, 2, ctypes.c_uint32)(p)
                    except (
                        OSError,
                        ValueError,
                        RuntimeError,
                        AttributeError,
                        ctypes.ArgumentError,
                    ):
                        LOG.debug("Unable to release CLR interface")

    def close(self):
        if self._rt_host.value:
            _vtbl_fn(self._rt_host, 2, ctypes.c_uint32)(self._rt_host)
            self._rt_host = ctypes.c_void_p()
            self._exec_fn = None

    def read_celsius(self) -> float | None:
        temp = self._read_hwinfo_shm()
        if temp is not None:
            return temp
        if self._init_clr() and self._dll_path is not None:
            ret = ctypes.c_uint32()
            hr = self._exec_fn(
                self._rt_host,
                str(self._dll_path),
                self._clr_type,
                self._clr_method,
                "",
                ctypes.byref(ret),
            )
            if hr >= 0:
                deci = ctypes.c_int32(ret.value).value
                if 0 < deci < 1300:
                    return round(deci / 10.0, 1)
        return None

    @staticmethod
    def _read_hwinfo_shm() -> float | None:
        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        k32.OpenFileMappingW.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.LPCWSTR]
        k32.OpenFileMappingW.restype = wintypes.HANDLE
        k32.MapViewOfFile.argtypes = [
            wintypes.HANDLE,
            wintypes.DWORD,
            wintypes.DWORD,
            wintypes.DWORD,
            ctypes.c_size_t,
        ]
        k32.MapViewOfFile.restype = ctypes.c_void_p
        k32.UnmapViewOfFile.argtypes = [ctypes.c_void_p]
        k32.CloseHandle.argtypes = [wintypes.HANDLE]

        for name in ("Global\\HWiNFO_SENS_SM2", "Local\\HWiNFO_SENS_SM2"):
            h = k32.OpenFileMappingW(0x0004, False, name)
            if not h:
                continue
            view = k32.MapViewOfFile(h, 0x0004, 0, 0, SM2_HEADER.size)
            try:
                if view:
                    header = ctypes.string_at(view, SM2_HEADER.size)
                    _, _, total = reading_layout(header)
                    k32.UnmapViewOfFile(ctypes.c_void_p(view))
                    view = None
                    view = k32.MapViewOfFile(h, 0x0004, 0, 0, total)
                    if view:
                        value = parse_hwinfo(ctypes.string_at(view, total))
                        if value is not None:
                            return value
            except (ValueError, OSError, struct.error):
                continue
            finally:
                if view:
                    k32.UnmapViewOfFile(ctypes.c_void_p(view))
                k32.CloseHandle(h)
        return None


# ============================================================================
# 2. CPU 动态睿频读取器 (Windows PDH 性能计数器)
# ============================================================================


class _PDH_FMT_COUNTERVALUE_DOUBLE(ctypes.Structure):
    _fields_ = [("CStatus", wintypes.DWORD), ("doubleValue", ctypes.c_double)]


class CpuDynamicFreqReader:
    """利用 Windows 原生 `pdh.dll` 计算 AMD/Intel 实时动态加速频率 (GHz)。"""

    def __init__(self) -> None:
        freq_info = optional(psutil.cpu_freq)
        self._base_ghz = (freq_info.max or freq_info.current or 0) / 1000.0 if freq_info else 0.0
        self._pdh: Any = None
        self._query = ctypes.c_void_p()
        self._counter = ctypes.c_void_p()
        self._ok = False
        self._init_pdh()

    def _init_pdh(self) -> None:
        try:
            pdh = ctypes.WinDLL("pdh.dll")
            self._pdh = pdh
            if pdh.PdhOpenQueryW(None, None, ctypes.byref(self._query)) != 0:
                return
            path = "\\Processor Information(_Total)\\% Processor Performance"
            if pdh.PdhAddEnglishCounterW(self._query, path, None, ctypes.byref(self._counter)) != 0:
                return
            pdh.PdhCollectQueryData(self._query)
            self._ok = True
        except (OSError, ValueError, RuntimeError, AttributeError, ctypes.ArgumentError):
            self._ok = False

    def close(self):
        if self._pdh and self._query.value:
            self._pdh.PdhCloseQuery(self._query)
            self._query = ctypes.c_void_p()
            self._ok = False

    def read_ghz(self) -> float | None:
        if self._ok and self._pdh is not None:
            try:
                if self._pdh.PdhCollectQueryData(self._query) == 0:
                    val = _PDH_FMT_COUNTERVALUE_DOUBLE()
                    if (
                        self._pdh.PdhGetFormattedCounterValue(
                            self._counter, 0x00000200 | 0x00008000, None, ctypes.byref(val)
                        )
                        == 0
                    ):
                        if (
                            self._base_ghz
                            and val.CStatus in (0, 1)
                            and 10.0 < val.doubleValue < 250.0
                        ):
                            return round(self._base_ghz * (val.doubleValue / 100.0), 2)
            except (OSError, ValueError, RuntimeError, AttributeError, ctypes.ArgumentError):
                LOG.debug("Optional telemetry API unavailable")
        f = optional(psutil.cpu_freq)
        return round(f.current / 1000, 2) if f and f.current else None


# ============================================================================
# 3. NVIDIA NVML 显卡全指标直采器
# ============================================================================


class _NvmlUtil(ctypes.Structure):
    _fields_ = [("gpu", ctypes.c_uint32), ("memory", ctypes.c_uint32)]


class _NvmlMem(ctypes.Structure):
    _fields_ = [("total", ctypes.c_uint64), ("free", ctypes.c_uint64), ("used", ctypes.c_uint64)]


class NvmlGpuProbe:
    """进程内 `nvml.dll` 采集 NVIDIA 显卡温度、负载、显存、功耗、频率与风扇转速。"""

    def __init__(self) -> None:
        self._nvml: Any = None
        self._handle = ctypes.c_void_p()
        self.gpu_name = "GPU"
        self._ready = False
        self._init_nvml()

    def _init_nvml(self) -> None:
        dll_path = Path(os.environ.get("WINDIR", r"C:\Windows")) / "System32" / "nvml.dll"
        if not dll_path.is_file():
            return
        try:
            lib = ctypes.WinDLL(str(dll_path))
            if lib.nvmlInit_v2() != 0:
                return
            self._nvml = lib
            h = ctypes.c_void_p()
            if lib.nvmlDeviceGetHandleByIndex_v2(0, ctypes.byref(h)) != 0:
                self.close()
                return
            nbuf = ctypes.create_string_buffer(96)
            if lib.nvmlDeviceGetName(h, nbuf, 96) == 0:
                raw = nbuf.value.decode("utf-8", errors="replace").strip()
                self.gpu_name = raw.replace("NVIDIA ", "").strip()
            self._nvml = lib
            self._handle = h
            self._ready = True
        except (OSError, ValueError, RuntimeError, AttributeError, ctypes.ArgumentError):
            self.close()

    def sample(self) -> dict[str, Any]:
        out = {
            "name": self.gpu_name,
            "temp_c": None,
            "load_pct": None,
            "vram_used_gb": None,
            "vram_total_gb": None,
            "vram_pct": None,
            "power_w": None,
            "clock_mhz": None,
            "fan_pct": None,
        }
        if not self._ready or self._nvml is None:
            return out

        u = _NvmlUtil()
        if self._nvml.nvmlDeviceGetUtilizationRates(self._handle, ctypes.byref(u)) == 0:
            out["load_pct"] = float(min(100, max(0, u.gpu)))

        t = ctypes.c_uint32()
        if self._nvml.nvmlDeviceGetTemperature(self._handle, 0, ctypes.byref(t)) == 0:
            out["temp_c"] = float(t.value)

        m = _NvmlMem()
        if self._nvml.nvmlDeviceGetMemoryInfo(self._handle, ctypes.byref(m)) == 0 and m.total > 0:
            gib = 1024.0**3
            out["vram_used_gb"] = round(m.used / gib, 1)
            out["vram_total_gb"] = round(m.total / gib, 1)
            out["vram_pct"] = round(m.used * 100.0 / m.total, 1)

        pwr = ctypes.c_uint32()
        if self._nvml.nvmlDeviceGetPowerUsage(self._handle, ctypes.byref(pwr)) == 0:
            out["power_w"] = round(pwr.value / 1000.0, 1)

        clk = ctypes.c_uint32()
        if self._nvml.nvmlDeviceGetClockInfo(self._handle, 0, ctypes.byref(clk)) == 0:
            out["clock_mhz"] = int(clk.value)

        fan = ctypes.c_uint32()
        if self._nvml.nvmlDeviceGetFanSpeed(self._handle, ctypes.byref(fan)) == 0:
            out["fan_pct"] = int(fan.value)

        return out

    def close(self) -> None:
        if self._nvml is not None:
            try:
                self._nvml.nvmlShutdown()
            except (OSError, ValueError, RuntimeError, AttributeError, ctypes.ArgumentError):
                LOG.debug("Optional telemetry API unavailable")
            self._ready = False
            self._nvml = None


def optional(fn):
    try:
        return fn()
    except (OSError, AttributeError, ValueError, psutil.Error, ctypes.ArgumentError):
        LOG.debug("Optional sensor unavailable")
        return None


def _read_cpu_model_short() -> str:
    try:
        with winreg.OpenKey(
            winreg.HKEY_LOCAL_MACHINE,
            r"HARDWARE\DESCRIPTION\System\CentralProcessor\0",
        ) as k:
            raw, _ = winreg.QueryValueEx(k, "ProcessorNameString")
            txt = re.sub(r"\s+\d+-Core\s+Processor.*$", "", str(raw), flags=re.IGNORECASE).strip()
            return txt.upper()
    except OSError:
        return "CPU"


class HardwareMonitor:
    """Only system telemetry. No profile, account or application file access."""

    def __init__(self):
        self.cpu_name = _read_cpu_model_short()
        self._cpu_temp = CpuTempProbe()
        self._cpu_freq = CpuDynamicFreqReader()
        self._gpu = NvmlGpuProbe()
        optional(lambda: psutil.cpu_percent(interval=None))

    def sample_all(self):
        vm = optional(psutil.virtual_memory)
        return {
            "cpu": {
                "name": self.cpu_name,
                "load_pct": optional(lambda: psutil.cpu_percent(interval=None)),
                "temp_c": optional(self._cpu_temp.read_celsius),
                "freq_ghz": optional(self._cpu_freq.read_ghz),
            },
            "gpu": optional(self._gpu.sample) or {"name": "GPU"},
            "ram": {
                "used_gb": round(vm.used / 2**30, 1),
                "total_gb": round(vm.total / 2**30, 1),
                "pct": vm.percent,
            }
            if vm
            else {},
        }

    def close(self):
        for probe in (self._cpu_temp, self._cpu_freq, self._gpu):
            optional(probe.close)
