"""让课程浏览器在后台干活时不弹到前台。

chromedriver 切换标签页（switch_to.window / new_window）时会激活目标页面，页面脚本 window.open 也会，
Chrome 随之把最小化的窗口还原并抢到最前面，挡住用户正在用的程序。

这里的做法和普通程序一样：浏览器始终是任务栏上的一个真实窗口，用户随时可以点开查看；
只在用户没有正在使用浏览器时，把这类会激活窗口的操作包起来——
先把窗口的「还原位置」挪到屏幕外再执行，操作后立刻按原位置重新最小化，用户看不到窗口弹出，焦点也还给原来的程序。
用户正在看浏览器（它是前台窗口）时什么都不做。只在 Windows 上生效，其他系统直接执行原操作。

截图是反过来的情况：最小化窗口不出新帧，CDP Page.captureScreenshot 会一直等下去并卡死 chromedriver。
allow_capture 在截图期间把最小化窗口全透明、鼠标穿透、压到最底层后静默还原，截完再最小化回去。
"""
from __future__ import annotations

import logging
import sys
import time

logger = logging.getLogger('UCampusBot')

BROWSER_EXES = ('chrome.exe', 'msedge.exe')
BROWSER_WINDOW_CLASS = 'Chrome_WidgetWin_1'
OFFSCREEN = -32000
# 启动时先把窗口放在屏幕外，最小化后再把还原位置设回屏幕内，避免启动时闪一下。
LAUNCH_POSITION_ARG = f'--window-position={OFFSCREEN},{OFFSCREEN}'

GWL_EXSTYLE = -20
WS_EX_LAYERED = 0x00080000
WS_EX_TRANSPARENT = 0x00000020
LWA_ALPHA = 0x00000002
SW_SHOWNOACTIVATE = 4
SW_MINIMIZE = 6
SW_SHOWMINNOACTIVE = 7
HWND_BOTTOM = 1
SWP_NOSIZE = 0x0001
SWP_NOMOVE = 0x0002
SWP_NOACTIVATE = 0x0010
SPI_GETWORKAREA = 0x0030
TH32CS_SNAPPROCESS = 0x00000002

_API = None


def supported() -> bool:
    return sys.platform == 'win32'


def _api():
    global _API
    if _API is not None or not supported():
        return _API
    import ctypes
    from ctypes import wintypes

    class PROCESSENTRY32W(ctypes.Structure):
        _fields_ = [('dwSize', wintypes.DWORD), ('cntUsage', wintypes.DWORD),
                    ('th32ProcessID', wintypes.DWORD), ('th32DefaultHeapID', ctypes.c_size_t),
                    ('th32ModuleID', wintypes.DWORD), ('cntThreads', wintypes.DWORD),
                    ('th32ParentProcessID', wintypes.DWORD), ('pcPriClassBase', ctypes.c_long),
                    ('dwFlags', wintypes.DWORD), ('szExeFile', wintypes.WCHAR * 260)]

    class WINDOWPLACEMENT(ctypes.Structure):
        _fields_ = [('length', wintypes.UINT), ('flags', wintypes.UINT), ('showCmd', wintypes.UINT),
                    ('ptMinPosition', wintypes.POINT), ('ptMaxPosition', wintypes.POINT),
                    ('rcNormalPosition', wintypes.RECT)]

    user32 = ctypes.WinDLL('user32', use_last_error=True)
    kernel32 = ctypes.WinDLL('kernel32', use_last_error=True)
    enum_proc = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    user32.EnumWindows.argtypes = [enum_proc, wintypes.LPARAM]
    user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
    user32.GetWindowThreadProcessId.restype = wintypes.DWORD
    for name in ('IsWindowVisible', 'IsIconic', 'IsWindow', 'SetForegroundWindow'):
        getattr(user32, name).argtypes = [wintypes.HWND]
        getattr(user32, name).restype = wintypes.BOOL
    user32.GetForegroundWindow.restype = wintypes.HWND
    user32.GetClassNameW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
    user32.GetWindowTextLengthW.argtypes = [wintypes.HWND]
    user32.GetWindowPlacement.argtypes = [wintypes.HWND, ctypes.POINTER(WINDOWPLACEMENT)]
    user32.SetWindowPlacement.argtypes = [wintypes.HWND, ctypes.POINTER(WINDOWPLACEMENT)]
    user32.GetWindowLongPtrW.argtypes = [wintypes.HWND, ctypes.c_int]
    user32.GetWindowLongPtrW.restype = ctypes.c_ssize_t
    user32.SetWindowLongPtrW.argtypes = [wintypes.HWND, ctypes.c_int, ctypes.c_ssize_t]
    user32.SetWindowLongPtrW.restype = ctypes.c_ssize_t
    user32.SetLayeredWindowAttributes.argtypes = [wintypes.HWND, wintypes.DWORD, ctypes.c_ubyte, wintypes.DWORD]
    user32.SystemParametersInfoW.argtypes = [wintypes.UINT, wintypes.UINT, ctypes.c_void_p, wintypes.UINT]
    user32.SetWindowPos.argtypes = [wintypes.HWND, wintypes.HWND, ctypes.c_int, ctypes.c_int,
                                    ctypes.c_int, ctypes.c_int, wintypes.UINT]
    user32.SetWindowPos.restype = wintypes.BOOL
    kernel32.CreateToolhelp32Snapshot.argtypes = [wintypes.DWORD, wintypes.DWORD]
    kernel32.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
    kernel32.Process32FirstW.argtypes = [wintypes.HANDLE, ctypes.POINTER(PROCESSENTRY32W)]
    kernel32.Process32NextW.argtypes = [wintypes.HANDLE, ctypes.POINTER(PROCESSENTRY32W)]
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]

    class Api:
        pass

    api = Api()
    api.ctypes, api.wintypes = ctypes, wintypes
    api.user32, api.kernel32 = user32, kernel32
    api.enum_proc, api.PROCESSENTRY32W, api.WINDOWPLACEMENT = enum_proc, PROCESSENTRY32W, WINDOWPLACEMENT
    _API = api
    return api


def _browser_pid(driver):
    """chromedriver 直接启动的浏览器主进程 PID；查不到返回 None。"""
    cached = getattr(driver, '_unipus_browser_pid', None)
    if isinstance(cached, int) and cached:
        return cached
    service = getattr(driver, 'service', None)
    process = getattr(service, 'process', None)
    driver_pid = getattr(process, 'pid', None)
    api = _api()
    if not isinstance(driver_pid, int) or not driver_pid or api is None:
        return None
    snapshot = api.kernel32.CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0)
    if not snapshot or snapshot == api.wintypes.HANDLE(-1).value:
        return None
    found = None
    try:
        entry = api.PROCESSENTRY32W()
        entry.dwSize = api.ctypes.sizeof(entry)
        ok = api.kernel32.Process32FirstW(snapshot, api.ctypes.byref(entry))
        while ok:
            if entry.th32ParentProcessID == driver_pid and entry.szExeFile.lower() in BROWSER_EXES:
                found = int(entry.th32ProcessID)
                break
            ok = api.kernel32.Process32NextW(snapshot, api.ctypes.byref(entry))
    finally:
        api.kernel32.CloseHandle(snapshot)
    if found:
        try:
            driver._unipus_browser_pid = found
        except Exception:
            pass
    return found


def _browser_windows(pid):
    """浏览器主进程的可见顶层窗口（最小化的窗口也算可见）。"""
    api = _api()
    if api is None or not pid:
        return []
    windows = []
    buffer = api.ctypes.create_unicode_buffer(64)

    def collect(hwnd, _):
        owner = api.wintypes.DWORD()
        api.user32.GetWindowThreadProcessId(hwnd, api.ctypes.byref(owner))
        if owner.value == pid and api.user32.IsWindowVisible(hwnd):
            api.user32.GetClassNameW(hwnd, buffer, len(buffer))
            if buffer.value == BROWSER_WINDOW_CLASS and api.user32.GetWindowTextLengthW(hwnd) > 0:
                windows.append(int(hwnd))
        return True

    api.user32.EnumWindows(api.enum_proc(collect), 0)
    return windows


def _placement(hwnd):
    api = _api()
    placement = api.WINDOWPLACEMENT()
    placement.length = api.ctypes.sizeof(placement)
    if not api.user32.GetWindowPlacement(hwnd, api.ctypes.byref(placement)):
        return None
    return placement


def _rect_tuple(rect):
    return (rect.left, rect.top, rect.right, rect.bottom)


def _set_placement(hwnd, show_cmd, rect):
    api = _api()
    placement = _placement(hwnd)
    if placement is None:
        return False
    placement.flags = 0
    placement.showCmd = show_cmd
    left, top, right, bottom = rect
    placement.rcNormalPosition = api.wintypes.RECT(left, top, right, bottom)
    return bool(api.user32.SetWindowPlacement(hwnd, api.ctypes.byref(placement)))


def _make_transparent(hwnd, click_through=False):
    """窗口完全透明，返回原扩展样式；Chrome 还原窗口时会把屏幕外的窗口拉回屏幕内，只挪位置会闪一下。

    click_through=True 时再加 WS_EX_TRANSPARENT，透明窗口不拦截鼠标点击。
    """
    user32 = _api().user32
    original = user32.GetWindowLongPtrW(hwnd, GWL_EXSTYLE)
    extra = WS_EX_LAYERED | (WS_EX_TRANSPARENT if click_through else 0)
    user32.SetWindowLongPtrW(hwnd, GWL_EXSTYLE, original | extra)
    user32.SetLayeredWindowAttributes(hwnd, 0, 0, LWA_ALPHA)
    return original


def _restore_style(hwnd, original):
    user32 = _api().user32
    if original & WS_EX_LAYERED:
        user32.SetLayeredWindowAttributes(hwnd, 0, 255, LWA_ALPHA)
    user32.SetWindowLongPtrW(hwnd, GWL_EXSTYLE, original)


def _send_to_bottom(hwnd):
    user32 = _api().user32
    return bool(user32.SetWindowPos(hwnd, HWND_BOTTOM, 0, 0, 0, 0, SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE))


def _work_area():
    api = _api()
    rect = api.wintypes.RECT()
    if api.user32.SystemParametersInfoW(SPI_GETWORKAREA, 0, api.ctypes.byref(rect), 0):
        return _rect_tuple(rect)
    return (0, 0, 1600, 1000)


def _on_screen_rect(size):
    """按窗口大小在主屏工作区居中，超出工作区时缩小。"""
    left, top, right, bottom = _work_area()
    width = max(400, min(size[0], right - left))
    height = max(300, min(size[1], bottom - top))
    x = left + (right - left - width) // 2
    y = top + (bottom - top - height) // 2
    return (x, y, x + width, y + height)


def _is_off_screen(rect):
    return rect[2] <= OFFSCREEN // 2 or rect[3] <= OFFSCREEN // 2


def _offscreen(rect):
    width, height = rect[2] - rect[0], rect[3] - rect[1]
    return (OFFSCREEN, OFFSCREEN, OFFSCREEN + width, OFFSCREEN + height)


def minimize_on_launch(driver) -> bool:
    """刚启动的浏览器最小化到任务栏，点开时出现在屏幕中央。"""
    if _api() is None:
        return False
    try:
        windows = []
        deadline = time.monotonic() + 3
        while not windows and time.monotonic() < deadline:
            windows = _browser_windows(_browser_pid(driver))
            if not windows:
                time.sleep(0.1)
        for hwnd in windows:
            placement = _placement(hwnd)
            if placement is None:
                continue
            rect = _rect_tuple(placement.rcNormalPosition)
            target = _on_screen_rect((rect[2] - rect[0], rect[3] - rect[1])) if _is_off_screen(rect) else rect
            _set_placement(hwnd, SW_MINIMIZE, target)
        return bool(windows)
    except Exception as exc:
        logger.debug(f"启动时最小化浏览器失败: {str(exc)[:120]}")
        return False


class keep_in_background:
    """包住会激活浏览器窗口的操作：用户没在用浏览器时，操作结束后窗口仍最小化、焦点不被抢走。"""

    RESTORE_WAIT = 0.4

    def __init__(self, driver):
        self.driver = driver
        self.active = False

    def __enter__(self):
        if _api() is None:
            return self
        try:
            pid = _browser_pid(self.driver)
            windows = _browser_windows(pid)
            if not windows:
                return self
            user32 = _api().user32
            foreground = int(user32.GetForegroundWindow() or 0)
            if foreground in windows and not user32.IsIconic(foreground):
                return self  # 用户正在看浏览器，照常执行
            if foreground in windows:
                foreground = 0  # 最小化的浏览器窗口仍可能是前台窗口，不算用户在看
            self.pid, self.foreground, self.saved, self.styles = pid, foreground, {}, {}
            for hwnd in windows:
                placement = _placement(hwnd)
                if placement is None:
                    continue
                rect = _rect_tuple(placement.rcNormalPosition)
                if _is_off_screen(rect):
                    rect = _on_screen_rect((rect[2] - rect[0], rect[3] - rect[1]))
                self.saved[hwnd] = rect
                # 先静默最小化、设为全透明，并把还原位置挪到屏幕外：之后就算被激活还原，用户也看不到。
                _set_placement(hwnd, SW_SHOWMINNOACTIVE, _offscreen(rect))
                self.styles[hwnd] = _make_transparent(hwnd)
            self.active = bool(self.saved)
        except Exception as exc:
            logger.debug(f"浏览器窗口后台保护准备失败: {str(exc)[:120]}")
        return self

    def __exit__(self, *exc_info):
        if not self.active:
            return False
        try:
            api = _api()
            deadline = time.monotonic() + self.RESTORE_WAIT
            windows = _browser_windows(self.pid)
            while all(api.user32.IsIconic(h) for h in windows) and time.monotonic() < deadline:
                time.sleep(0.03)
                windows = _browser_windows(self.pid)
            fallback = next(iter(self.saved.values()))
            stolen = False
            for hwnd in windows:
                rect = self.saved.get(hwnd, fallback)
                if api.user32.IsIconic(hwnd):
                    _set_placement(hwnd, SW_SHOWMINNOACTIVE, rect)
                else:
                    # SW_MINIMIZE 会把焦点交还给 Z 序里的下一个窗口，也就是用户原来在用的程序。
                    _set_placement(hwnd, SW_MINIMIZE, rect)
                    stolen = True
            for hwnd, style in self.styles.items():
                if api.user32.IsWindow(hwnd):
                    _restore_style(hwnd, style)
            if stolen and self.foreground and api.user32.IsWindow(self.foreground) \
                    and int(api.user32.GetForegroundWindow() or 0) != self.foreground:
                api.user32.SetForegroundWindow(self.foreground)
        except Exception as exc:
            logger.debug(f"浏览器窗口后台保护恢复失败: {str(exc)[:120]}")
        return False


class allow_capture:
    """包住截图操作：浏览器最小化时，截图期间让窗口脱离最小化（用户看不见、点不到、不抢焦点），结束后再最小化。

    窗口没有最小化（用户正在看，或本来就在后台显示）时什么都不做。
    """

    SETTLE_WAIT = 0.1

    def __init__(self, driver):
        self.driver = driver
        self.active = False
        self.saved = {}
        self.styles = {}
        self.foreground = 0

    def __enter__(self):
        if _api() is None:
            return self
        try:
            windows = _browser_windows(_browser_pid(self.driver))
            if not windows:
                return self
            user32 = _api().user32
            iconic = [hwnd for hwnd in windows if user32.IsIconic(hwnd)]
            if not iconic:
                return self
            foreground = int(user32.GetForegroundWindow() or 0)
            self.foreground = 0 if foreground in windows else foreground
            for hwnd in iconic:
                placement = _placement(hwnd)
                if placement is None:
                    continue
                rect = _rect_tuple(placement.rcNormalPosition)
                if _is_off_screen(rect):
                    rect = _on_screen_rect((rect[2] - rect[0], rect[3] - rect[1]))
                self.saved[hwnd] = rect
                # 先全透明 + 鼠标穿透，再不激活地还原并压到最底层，桌面上看不到任何变化。
                self.styles[hwnd] = _make_transparent(hwnd, click_through=True)
                _set_placement(hwnd, SW_SHOWNOACTIVATE, rect)
                _send_to_bottom(hwnd)
            self.active = bool(self.saved)
            if self.active:
                time.sleep(self.SETTLE_WAIT)
        except Exception as exc:
            logger.debug(f"截图前还原最小化浏览器失败: {str(exc)[:120]}")
            self.active = bool(self.saved)
        return self

    def __exit__(self, *exc_info):
        if not self.active:
            return False
        try:
            user32 = _api().user32
            current = int(user32.GetForegroundWindow() or 0)
            stolen = False
            for hwnd, rect in self.saved.items():
                if not user32.IsWindow(hwnd):
                    continue
                if hwnd == current:
                    # SW_MINIMIZE 会把焦点交还给 Z 序里的下一个窗口。
                    _set_placement(hwnd, SW_MINIMIZE, rect)
                    stolen = True
                else:
                    _set_placement(hwnd, SW_SHOWMINNOACTIVE, rect)
            for hwnd, style in self.styles.items():
                if user32.IsWindow(hwnd):
                    _restore_style(hwnd, style)
            if stolen and self.foreground and user32.IsWindow(self.foreground) \
                    and int(user32.GetForegroundWindow() or 0) != self.foreground:
                user32.SetForegroundWindow(self.foreground)
        except Exception as exc:
            logger.debug(f"截图后重新最小化浏览器失败: {str(exc)[:120]}")
        return False


class allow_interaction(allow_capture):
    """包住需要页面真正出帧的交互（如下拉菜单）：做法与 allow_capture 相同，静默还原、结束再最小化。

    最小化的 Chrome 不出新帧：原生点击一次要等好几秒，AntD 菜单进场动画停在首帧 opacity: 0，
    退场动画也走不完。窗口没有最小化时什么都不做。
    """


def switch_to_window(driver, handle):
    with keep_in_background(driver):
        driver.switch_to.window(handle)


def new_tab(driver):
    with keep_in_background(driver):
        driver.switch_to.new_window('tab')
