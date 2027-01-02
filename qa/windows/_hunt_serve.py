"""TEMPORARY, never to be merged: the app, and every 5 s where each of its threads stands."""
import ctypes
from ctypes import wintypes
import faulthandler
import os
import subprocess
import sys
import threading
import time


def windows() -> None:
    user32, kernel32 = ctypes.windll.user32, ctypes.windll.kernel32
    print(f"HUNT error mode {kernel32.GetErrorMode():#x}", flush=True)
    kind = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

    def text(hwnd, get) -> str:
        name = ctypes.create_unicode_buffer(300)
        get(hwnd, name, 300)
        return name.value

    def child(hwnd, _):
        print(f"HUNT      child {text(hwnd, user32.GetClassNameW)!r} {text(hwnd, user32.GetWindowTextW)!r}", flush=True)
        return True

    child_call = kind(child)

    def top(hwnd, _):
        pid = wintypes.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        mine = pid.value == kernel32.GetCurrentProcessId()
        shown = bool(user32.IsWindowVisible(hwnd))
        if mine or shown:
            print(f"HUNT   window pid {pid.value} mine {mine} shown {shown} {text(hwnd, user32.GetClassNameW)!r} "
                  f"{text(hwnd, user32.GetWindowTextW)!r}", flush=True)
            if mine or text(hwnd, user32.GetClassNameW) == "#32770":
                user32.EnumChildWindows(hwnd, child_call, 0)
        return True

    user32.EnumWindows(kind(top), 0)


ASK = """Add-Type -AssemblyName UIAutomationClient,UIAutomationTypes
$c = New-Object Windows.Automation.PropertyCondition([Windows.Automation.AutomationElement]::ProcessIdProperty, PID)
foreach ($w in [Windows.Automation.AutomationElement]::RootElement.FindAll('Children', $c)) {
  foreach ($e in $w.FindAll('Descendants', [Windows.Automation.Condition]::TrueCondition)) {
    'HUNT text ' + $e.Current.ControlType.ProgrammaticName + ' id=' + $e.Current.AutomationId + ': ' + $e.Current.Name } }"""


def watch() -> None:
    since = None
    while True:
        time.sleep(1)
        busy = None
        for ident, frame in sys._current_frames().items():
            while frame is not None:
                if frame.f_code.co_name == "execute_decisions":
                    busy = ident
                frame = frame.f_back
        if busy is None:
            since = None
            continue
        since = since or time.monotonic()
        waited = time.monotonic() - since
        if waited > 4 and int(waited) % 15 in (4, 5):
            print(f"HUNT stuck for {waited:.0f} s in thread {busy:#x}", flush=True)
            faulthandler.dump_traceback(sys.stdout, all_threads=True)
            windows()
            done = subprocess.run(["powershell", "-NoProfile", "-Command", ASK.replace("PID", str(os.getpid()))],
                                  capture_output=True, text=True, errors="replace", timeout=60)
            print(done.stdout, done.stderr[:1500], flush=True)


if __name__ == "__main__":
    threading.Thread(target=watch, daemon=True).start()
    from infrastructure import to_bin
    from qa.web.serve import main

    if os.environ.get("HUNT_HOLD") == "1":  # time to read the question before it is answered
        to_bin._LOOK_FOR_A_QUESTION_S = 20.0

    main()
