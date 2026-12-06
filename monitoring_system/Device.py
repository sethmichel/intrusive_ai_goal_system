import ctypes
import os

'''
which kind of machine this is, laptop or desktop PC, decided once when the program starts (Config.py imports
it, so every module sees the same answer). The same branch runs on both; Config.py picks the settings that
differ per machine from this (see "this machine" there, and design_docs/how_laptops_work.md for why they differ).

Decided from Windows' power capabilities (GetPwrCapabilities, no admin, instant):
  laptop  it has a lid, or a battery that isn't a UPS (Windows marks a UPS's battery "short-term", so a
          desktop on a UPS still counts as a PC)
  pc      anything else
ACTIVITY_TRACKER_DEVICE=laptop|pc overrides it (testing one machine's behavior on the other, or a machine
Windows describes oddly). For the tray app, set it with `setx ACTIVITY_TRACKER_DEVICE pc`, then sign out and in.
'''

LAPTOP = "laptop"
PC = "pc"
OVERRIDE_ENV = "ACTIVITY_TRACKER_DEVICE"


class _PowerCapabilities(ctypes.Structure):  # SYSTEM_POWER_CAPABILITIES (winnt.h)
    _fields_ = [(name, ctypes.c_ubyte) for name in (
        "PowerButtonPresent", "SleepButtonPresent", "LidPresent", "SystemS1", "SystemS2", "SystemS3", "SystemS4",
        "SystemS5", "HiberFilePresent", "FullWake", "VideoDimPresent", "ApmPresent", "UpsPresent",
        "ThermalControl", "ProcessorThrottle", "ProcessorMinThrottle", "ProcessorMaxThrottle", "FastSystemS4",
        "Hiberboot", "WakeAlarmPresent", "AoAc", "DiskSpinDown", "HiberFileType", "AoAcConnectivitySupported",
    )] + [
        ("spare3", ctypes.c_ubyte * 6), ("SystemBatteriesPresent", ctypes.c_ubyte),
        ("BatteriesAreShortTerm", ctypes.c_ubyte), ("BatteryScale", ctypes.c_ulong * 6),
        ("AcOnLineWake", ctypes.c_int), ("SoftLidWake", ctypes.c_int), ("RtcWake", ctypes.c_int),
        ("MinDeviceWakeState", ctypes.c_int), ("DefaultLowLatencyWake", ctypes.c_int),
    ]


def detect():
    """(LAPTOP or PC, why) for this machine."""
    override = os.environ.get(OVERRIDE_ENV, "").strip().lower()
    if override in (LAPTOP, PC):
        return override, f"set by {OVERRIDE_ENV}"
    caps = _PowerCapabilities()
    try:
        ok = ctypes.windll.powrprof.GetPwrCapabilities(ctypes.byref(caps))
    except (AttributeError, OSError):
        ok = False
    if not ok:
        return PC, "Windows' power capabilities couldn't be read"
    standby = "Modern Standby" if caps.AoAc else "S3 sleep" if caps.SystemS3 else "no sleep state"
    if caps.LidPresent or (caps.SystemBatteriesPresent and not caps.BatteriesAreShortTerm):
        reason = "it has a lid" if caps.LidPresent else "it has a battery"
        return LAPTOP, f"{reason}; {standby}"
    ups = " (a UPS doesn't count)" if caps.UpsPresent else ""
    return PC, f"no lid or battery{ups}; {standby}"


DEVICE, DEVICE_REASON = detect()
IS_LAPTOP = DEVICE == LAPTOP
