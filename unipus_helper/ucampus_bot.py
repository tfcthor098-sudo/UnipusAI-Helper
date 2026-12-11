"""登录与课程浏览器：UCampusBot（启动、登录、会话保存与恢复、浏览器管理）和 PopupWatcher。"""
import base64
import contextlib
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from dataclasses import replace as dataclass_replace
from typing import Any, Dict, Optional
from urllib.parse import parse_qs, quote, urlsplit

from selenium.common.exceptions import (InvalidSessionIdException, JavascriptException, NoSuchDriverException,
                                        NoSuchElementException, NoSuchWindowException,
                                        TimeoutException, StaleElementReferenceException,
                                        SessionNotCreatedException, UnexpectedAlertPresentException,
                                        WebDriverException)
from selenium.webdriver.common.by import By
from selenium.webdriver.common.keys import Keys
from selenium.webdriver.support import expected_conditions as EC
from selenium.webdriver.support.ui import WebDriverWait

from unipus_helper import sso_scripts, window_guard
from unipus_helper.app_runtime import (BASE_DIR, DEFAULT_LOGIN_URL, UCLOUD_HOME_URL, Config, _parse_auth_token,
                                       _selenium_offline_env, _writable_data_dir, ensure_writable_temp_dir,
                                       gui_log_queue, logger)
from unipus_helper.browser import driver_api, get_spec, quit_driver
from unipus_helper.environment_checker import EnvironmentChecker
from unipus_helper.page_scripts import BACKGROUND_GUARD_JS, RECORD_MIC_BOOTSTRAP_JS
from unipus_helper.paths import app_data_dir
from unipus_helper.web_helper import is_driver_timeout_error
from unipus_helper.solver import AISolver


class UCampusBot:
    solver_cls = AISolver
    # 主模块的 globals()，传给 NativeModernGUI → WorkbenchController（取 APP_VERSION、WebDriverHelper 等）。
    app_globals = None

    def __init__(self, config_path: str = 'config.json', skip_check: bool = False):
        config = Config.from_json(config_path)
        # 账号改由「账号管理」页选择后再登录；旧版 config.json 中的账号只用于首次导入。
        self._legacy_credentials = (config.username, config.password)
        self.config = dataclass_replace(config, username='', password='')
        self.account_store = None
        self.browser = get_spec(self.config.browser)
        self._shutdown_event = threading.Event()
        self._background_threads = []
        self.driver = None
        self.popup_watcher = None
        self._browser_starting = False
        self._browser_start_cancel = threading.Event()
        self._browser_start_worker = None

        if not skip_check:
            self._ensure_environment()

    def _ensure_environment(self):
        checker = EnvironmentChecker(self.browser.key)

        if not checker.check_all():
            while True:
                choice = checker.show_fix_guide()

                if choice == '1':
                    installed = checker.auto_install_browser()
                    if getattr(sys, "frozen", False):
                        message = (f"{self.browser.display_name} 安装程序已启动。安装完成后请重新打开 UnipusAI-Helper。"
                                   if installed else f"请先安装 {self.browser.display_name}，再重新打开 UnipusAI-Helper。")
                        checker.show_windows_fix_result(message, error=not installed)
                    sys.exit(0)

                elif choice == '2':
                    if checker.auto_install_ffmpeg():
                        if getattr(sys, "frozen", False):
                            checker.show_windows_fix_result("FFmpeg 已安装。请重新打开 UnipusAI-Helper。")
                        sys.exit(0)
                    if getattr(sys, "frozen", False):
                        checker.show_windows_fix_result("FFmpeg 自动安装失败。请检查网络后重试，或从安装说明手动安装。", error=True)
                        sys.exit(1)

                elif choice == '3':
                    if checker.add_ffmpeg_to_path():
                        sys.exit(0)

                elif choice == '4':
                    ffmpeg_path = checker.manual_specify_path()
                    if ffmpeg_path:
                        bin_dir = os.path.dirname(ffmpeg_path)
                        checker._add_to_system_path(bin_dir)
                        print(f" FFmpeg 已添加到 PATH: {bin_dir}")
                        print("请重新运行程序")
                        if getattr(sys, "frozen", False):
                            checker.show_windows_fix_result("FFmpeg 已添加到 PATH。请重新打开 UnipusAI-Helper。")
                        else:
                            input("按回车键退出...")
                        sys.exit(0)

                elif choice == '5':
                    if getattr(sys, "frozen", False):
                        from unipus_helper.native_ui import show_environment_help
                        show_environment_help(
                            f"浏览器：如需手动安装 {self.browser.display_name}，请访问\n"
                            f"{' / '.join(self.browser.manual_install_hint)}\n\n"
                            "FFmpeg：请访问 https://ffmpeg.org/download.html，下载 Windows 版并解压。\n"
                            "然后在修复窗口中点击「选择已安装的 FFmpeg」，选择 bin 目录中的 ffmpeg.exe。")
                        continue
                    else:
                        self._show_detailed_help()
                        input("\n按回车键退出...")
                    sys.exit(1)

                elif choice == 'Q':
                    sys.exit(1)

                else:
                    print("无效选项，请重新选择")

    def _show_detailed_help(self):
        name = self.browser.display_name
        hints = " / ".join(self.browser.manual_install_hint)
        if self.browser.supports_auto_install:
            browser_fix = f"       解决：选择 [1] 自动安装，或手动访问 {hints}"
        else:
            browser_fix = f"       解决：这个浏览器不提供自动安装，请手动下载：{hints}"

        print(f"""
    【问题诊断】

    1. {name} 浏览器问题
       原因：{name} 未安装，或安装在非默认位置
{browser_fix}
       如需改用另一种浏览器：在 config.json 里修改 "browser"（edge / chrome）后重启

    2. FFmpeg 问题（语音识别必需）
       原因：未安装 FFmpeg 或未添加到系统 PATH
       解决：
          - 方法A（推荐）：选择 [2] 自动下载安装（约130MB）
          - 方法B：选择 [3] 将已安装的 FFmpeg 添加到 PATH
          - 方法C：手动下载 https://ffmpeg.org/download.html
            解压后将 bin 目录添加到系统环境变量 PATH

    3. 验证 FFmpeg 安装
       打开 CMD 输入: ffmpeg -version
       应显示版本信息，如 "ffmpeg version 6.0"

    【手动安装 FFmpeg 步骤】

    1. 访问 https://ffmpeg.org/download.html
    2. 点击 Windows 图标，选择 "Windows builds from gyan.dev"
    3. 下载 "ffmpeg-release-essentials.zip"
    4. 解压到 C:\ffmpeg
    5. 将 C:\ffmpeg\bin 添加到系统环境变量 PATH
    6. 重启终端，输入 ffmpeg -version 验证
    """)

    COMPAT_BROWSER_ARGS = ('--no-sandbox', '--disable-gpu', '--disable-dev-shm-usage',
                           '--disable-extensions')

    MIC_BROWSER_ARGS = ('--use-fake-ui-for-media-stream',
                        '--autoplay-policy=no-user-gesture-required')

    KEEPALIVE_BROWSER_ARGS = (
        '--disable-background-timer-throttling',
        '--disable-backgrounding-occluded-windows',
        '--disable-renderer-backgrounding',
        '--disable-features=CalculateNativeWinOcclusion,IntensiveWakeUpThrottling,msSleepingTabs',
    )

    def _persistent_profile_dir(self) -> Optional[str]:
        """按浏览器和账号区分的固定配置目录，用来保留登录会话；不可写时返回 None 退回临时目录。"""
        account = (getattr(self.config, 'username', '') or '').strip().lower()
        account_key = hashlib.sha256(account.encode('utf-8')).hexdigest()[:12] if account else 'default'
        name = f"{self.browser.key}-{account_key}"
        path = _writable_data_dir(str(app_data_dir('browser_profile', name)),
                                  os.path.join(BASE_DIR, 'browser_profile', name))
        if not path:
            logger.warning("浏览器配置目录不可用，改用临时目录")
        return path

    _BROWSER_PROCESS_NAMES = ('chrome.exe', 'msedge.exe')
    _DRIVER_PROCESS_NAMES = ('chromedriver.exe', 'msedgedriver.exe')

    def _release_stale_profile(self, profile_dir: Optional[str]) -> None:
        """结束仍占用本程序浏览器配置目录的残留浏览器。

        课程浏览器平时最小化在后台（调试脚本还会用无头模式），程序崩溃或被强制结束后残留的浏览器不容易被发现，
        会一直锁住配置目录；无头模式下 Chrome 不报「目录被占用」，只报启动崩溃，后面的重试判断不出来。
        配置目录只归本程序使用，占用者只能是本程序之前留下的浏览器。
        """
        if sys.platform != 'win32' or not profile_dir:
            return
        lock = os.path.join(profile_dir, 'lockfile')
        if not os.path.exists(lock):
            return
        try:
            os.remove(lock)
            return  # 上次异常退出留下的锁文件，没有进程占用
        except OSError:
            pass
        script = (
            "[Console]::OutputEncoding = [Text.Encoding]::UTF8; "
            "Get-CimInstance Win32_Process | ForEach-Object { [Console]::Out.WriteLine("
            "\"$($_.ProcessId)`t$($_.ParentProcessId)`t$($_.Name)`t$($_.CommandLine)\") }"
        )
        try:
            result = subprocess.run(
                ['powershell', '-NoProfile', '-NonInteractive', '-Command', script],
                capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=20,
                creationflags=subprocess.CREATE_NO_WINDOW)
            listing = result.stdout or ''
        except Exception as exc:
            logger.debug(f"枚举残留浏览器进程失败: {str(exc)[:120]}")
            return
        processes = {}
        for line in listing.splitlines():
            parts = line.split('\t', 3)
            if len(parts) == 4 and parts[0].isdigit():
                processes[parts[0]] = (parts[1], parts[2].lower(), parts[3])
        marker = re.compile(r'--user-data-dir="?' + re.escape(os.path.normpath(profile_dir)) + r'"?(?:\s|$)',
                            re.IGNORECASE)
        targets = []
        for pid, (parent, name, command) in processes.items():
            if name in self._BROWSER_PROCESS_NAMES and '--type=' not in command and marker.search(command):
                targets.append(pid)
                parent_info = processes.get(parent)
                if parent_info and parent_info[1] in self._DRIVER_PROCESS_NAMES:
                    targets.append(parent)
        if not targets:
            return
        print(" 发现上次残留的后台浏览器仍占用配置目录，正在结束...")
        logger.info(f"结束占用配置目录的残留浏览器进程: {targets}")
        for pid in targets:
            try:
                subprocess.run(['taskkill', '/PID', pid, '/T', '/F'], capture_output=True, timeout=10,
                               creationflags=subprocess.CREATE_NO_WINDOW)
            except Exception as exc:
                logger.debug(f"结束进程 {pid} 失败: {str(exc)[:100]}")
        deadline = time.monotonic() + 5
        while os.path.exists(lock) and time.monotonic() < deadline:
            try:
                os.remove(lock)
            except OSError:
                time.sleep(0.2)

    @staticmethod
    def _is_profile_in_use_error(exc: BaseException) -> bool:
        message = str(exc).lower()
        return 'user data directory is already in use' in message

    def _start_browser(self, temp_dir: str, extra_args=(), profile_dir: Optional[str] = None):
        options_cls, webdriver_cls, service_cls = driver_api(self.browser)
        options = options_cls()

        install_path = self.browser.detect_install_path()
        if install_path:
            options.binary_location = install_path

        options.add_argument('--disable-blink-features=AutomationControlled')
        options.add_argument('--window-size=1600,1000')
        options.add_argument('--no-first-run')
        options.add_argument('--no-default-browser-check')
        options.add_argument('--hide-crash-restore-bubble')
        headless = os.environ.get('UNIPUS_HEADLESS', '').strip().lower() in ('1', 'true', 'yes', 'on')
        if headless:
            options.add_argument('--headless=new')
            options.add_argument('--disable-gpu')
            options.add_argument('--no-sandbox')
        elif window_guard.supported():
            # 启动在屏幕外，随后最小化到任务栏：浏览器静默启动，需要时从任务栏点开。
            options.add_argument(window_guard.LAUNCH_POSITION_ARG)
        options.add_experimental_option("excludeSwitches", ["enable-automation"])
        prefs = {'credentials_enable_service': False, 'profile.password_manager_enabled': False}
        if getattr(self.browser, 'key', '') == 'edge':
            prefs['edge.sleeping_tabs.enabled'] = False
        try:
            options.add_experimental_option('prefs', prefs)
        except Exception:
            pass
        for argument in self.MIC_BROWSER_ARGS:
            options.add_argument(argument)
        for argument in self.KEEPALIVE_BROWSER_ARGS:
            options.add_argument(argument)
        for argument in extra_args:
            options.add_argument(argument)

        owns_profile = not profile_dir
        if profile_dir:
            user_data_dir = profile_dir
        else:
            try:
                user_data_dir = tempfile.mkdtemp(prefix='ucampus_', dir=temp_dir or None)
            except Exception:
                user_data_dir = tempfile.mkdtemp(prefix='ucampus_')
        options.add_argument(f'--user-data-dir={user_data_dir}')
        if temp_dir:
            cache_dir = os.path.join(temp_dir, self.browser.profile_dir_name)
            options.add_argument(f'--disk-cache-dir={cache_dir}')
            options.add_argument(f'--crash-dumps-dir={temp_dir}')

        service_options = {}
        if sys.platform == 'win32':
            service_options['popen_kw'] = {'creation_flags': subprocess.CREATE_NEW_PROCESS_GROUP}
        try:
            try:
                driver = webdriver_cls(options=options, service=service_cls(**service_options))
            except NoSuchDriverException:
                if not install_path:
                    raise
                print(f" 按 {install_path} 取不到 driver，改由自动解析重试...")
                options.binary_location = ""
                driver = webdriver_cls(options=options, service=service_cls(**service_options))
        except BaseException:
            if owns_profile:
                shutil.rmtree(user_data_dir, ignore_errors=True)
            raise
        if owns_profile:
            driver._unipus_profile_dir = user_data_dir
        else:
            driver._unipus_session_dir = user_data_dir
        try:
            driver.set_page_load_timeout(45)
            driver.set_script_timeout(60)
        except Exception:
            pass
        try:
            driver.execute_cdp_cmd("Page.addScriptToEvaluateOnNewDocument", {
                "source": "Object.defineProperty(navigator, 'webdriver', {get: () => false});"
            })
        except BaseException:
            try:
                quit_driver(driver)
            except Exception:
                pass
            raise
        try:
            driver.execute_cdp_cmd("Page.addScriptToEvaluateOnNewDocument", {
                "source": RECORD_MIC_BOOTSTRAP_JS
            })
        except Exception as exc:
            logger.warning(f"录音注入脚本安装失败: {str(exc)[:100]}")
        self._apply_background_keepalive(driver)
        if not headless:
            window_guard.minimize_on_launch(driver)
        return driver

    @staticmethod
    def _apply_background_keepalive(driver) -> None:
        for cmd, params, label in (
            ("Emulation.setFocusEmulationEnabled", {"enabled": True}, "焦点保活"),
            ("Page.setWebLifecycleState", {"state": "active"}, "活跃生命周期"),
            ("Page.addScriptToEvaluateOnNewDocument", {"source": BACKGROUND_GUARD_JS}, "后台可见性守卫"),
        ):
            try:
                driver.execute_cdp_cmd(cmd, params)
            except Exception as exc:
                logger.debug(f"{label}设置跳过: {str(exc)[:100]}")

    def _create_driver(self):
        temp_dir = ensure_writable_temp_dir()

        # 驱动缓存放在用户数据目录：重新打包会清空程序文件夹，放在 logs 里每次都要重新下载。
        selenium_cache = _writable_data_dir(str(app_data_dir('selenium_cache')),
                                            os.path.join(BASE_DIR, 'logs', 'selenium_cache'))
        if selenium_cache:
            os.environ.setdefault('SE_CACHE_PATH', selenium_cache)

        profile_dir = self._persistent_profile_dir()
        try:
            self._release_stale_profile(profile_dir)
        except Exception as exc:
            logger.debug(f"清理残留浏览器失败: {str(exc)[:120]}")

        # Selenium Manager 联网核对驱动版本在国内网络下可能要二十多秒；先只用本地缓存的 driver，
        # 缓存缺失或浏览器升级导致版本不匹配时再走下面的联网解析。
        try:
            with _selenium_offline_env():
                return self._start_browser(temp_dir, profile_dir=profile_dir)
        except Exception as exc:
            offline_error = exc
        if profile_dir and self._is_profile_in_use_error(offline_error):
            print(" 浏览器配置目录正被其他浏览器窗口占用，本次改用临时配置（需要重新登录）...")
            profile_dir = None
            try:
                with _selenium_offline_env():
                    return self._start_browser(temp_dir)
            except Exception as exc:
                offline_error = exc
        logger.info(f"离线驱动启动失败，改为联网解析 driver: {str(offline_error)[:200]}")
        print(f" 本地缓存的 {self.browser.display_name} driver 不可用，正在联网获取匹配版本（首次运行或浏览器升级后会慢一些）...")

        try:
            return self._start_browser(temp_dir, profile_dir=profile_dir)
        except NoSuchDriverException as exc:
            print(f"\n 找不到 {self.browser.display_name} 的 driver：{str(exc)[:120]}")
            print(f"   请确认已安装 {self.browser.display_name}，或在 config.json 里改 \"browser\"（edge / chrome）")
            for hint in self.browser.manual_install_hint:
                print(f"   下载：{hint}")
            raise
        except (SessionNotCreatedException, WebDriverException) as exc:
            print(f" 启动 {self.browser.display_name} 失败（{str(exc)[:120]}），尝试兼容模式重试...")
            return self._start_browser(temp_dir, extra_args=self.COMPAT_BROWSER_ARGS)
        except Exception as exc:
            print(f" 启动 {self.browser.display_name} 超时（{str(exc)[:120]}），尝试兼容模式重试...")
            return self._start_browser(temp_dir, extra_args=self.COMPAT_BROWSER_ARGS)

    def _open_account_store(self):
        from unipus_helper.accounts import AccountStore, default_accounts_path
        store = AccountStore(default_accounts_path())
        try:
            username, password = getattr(self, '_legacy_credentials', ('', ''))
            if store.import_legacy(username, password):
                logger.info("已把 config.json 中的账号导入账号管理")
        except Exception as exc:
            logger.warning(f"导入旧版账号失败: {str(exc)[:120]}")
        return store

    def start(self, on_ui_ready=None):
        from unipus_helper.native_ui import NativeModernGUI
        if self.account_store is None:
            self.account_store = self._open_account_store()
        self.gui = NativeModernGUI(None, None, self, self.app_globals or globals())
        self.gui.account_store = self.account_store

        try:
            # 不再自动登录：用户在「账号管理」页选择账号后，才启动浏览器并登录。
            self.gui.mainloop(on_ready=on_ui_ready)
        finally:
            self.request_shutdown()

        return True

    def apply_config(self, new_config: Config) -> dict:
        """保存配置后热更新浏览器类型、登录地址、Token 等，返回变更摘要。

        config.json 不保存账号密码（由「账号管理」维护），当前已登录账号的凭据由
        activate_account 注入 self.config，这里必须保留，否则后续 SSO 自动重登会拿到空账号。
        已启动的浏览器不会被动到：换浏览器类型要等「重启浏览器」或下次登录。"""
        current = getattr(self, 'config', None)
        if current is not None:
            merged = dataclass_replace(new_config, username=getattr(current, 'username', ''),
                                       password=getattr(current, 'password', ''))
        else:
            merged = new_config

        def pick(config, *names):
            return tuple(getattr(config, name, None) for name in names)

        browser_changed = pick(current, 'browser') != pick(merged, 'browser')
        browser_running = getattr(self, 'driver', None) is not None
        info = {
            'browser_changed': browser_changed,
            'browser_running': browser_running,
            'needs_browser_restart': browser_changed and browser_running,
            'auth_changed': pick(current, 'url', 'token_full') != pick(merged, 'url', 'token_full'),
            'ai_changed': (pick(current, 'api_key', 'base_url', 'model')
                           != pick(merged, 'api_key', 'base_url', 'model')),
        }
        self.config = merged
        self.browser = get_spec(merged.browser)
        return info

    def activate_account(self, username: str, password: str):
        """切换到指定账号：按账号重建课程浏览器（各账号使用独立的浏览器配置目录），返回 (driver, solver)。

        调用方随后调用 _login() 完成登录。"""
        if self._shutdown_event.is_set():
            raise RuntimeError("程序正在退出")
        self.config = dataclass_replace(self.config, username=str(username or '').strip(),
                                        password=str(password or ''))
        self._browser_starting = True
        try:
            driver = self.restart_browser()
        finally:
            self._browser_starting = False
        if self._shutdown_event.is_set():
            self.driver = None
            if self.popup_watcher is not None:
                self.popup_watcher.stop()
            try:
                quit_driver(driver)
            except Exception:
                pass
            raise RuntimeError("程序正在退出")
        solver = self.solver_cls(driver, self.config)
        solver.on_login_refreshed = self._save_login_cookies
        return driver, solver

    def request_shutdown(self):
        self._shutdown_event.set()
        self._browser_start_cancel.set()
        if self.popup_watcher is not None:
            self.popup_watcher.stop()

    def wait_for_shutdown(self):
        worker = self._browser_start_worker
        if worker and worker is not threading.current_thread():
            worker.join(timeout=0.6)

    def restart_browser(self):
        old, self.driver = self.driver, None
        if self.popup_watcher is not None:
            self.popup_watcher.stop()
        if old is not None:
            def quit_old():
                try:
                    quit_driver(old)
                except Exception:
                    pass
            worker = threading.Thread(target=quit_old, daemon=True, name="browser-quit")
            worker.start()
            worker.join(timeout=6)
            if worker.is_alive():
                service = getattr(old, "service", None)
                process = getattr(service, "process", None)
                if process and process.poll() is None:
                    try:
                        if sys.platform == 'win32':
                            subprocess.run(["taskkill", "/PID", str(process.pid), "/T", "/F"],
                                           capture_output=True, timeout=3,
                                           creationflags=subprocess.CREATE_NO_WINDOW)
                        else:
                            process.terminate()
                    except (OSError, subprocess.TimeoutExpired):
                        pass
        self.driver = self._create_driver()
        self.popup_watcher = PopupWatcher(self.driver)
        try:
            # 截图等关键操作通过 web_helper.pause_popup_watcher(driver) 找到它并暂停轮询。
            self.driver._unipus_popup_watcher = self.popup_watcher
        except Exception:
            pass
        threading.Thread(target=self.popup_watcher.run, daemon=True, name="popup-watcher").start()
        return self.driver

    def _login(self) -> bool:
        try:
            login_url = self.config.url or DEFAULT_LOGIN_URL
            entry = None
            if self._restore_login_cookies():
                # SSO 页面不会凭 cookie 自动跳转，直接打开首页验证保存的会话。
                gui_log_queue.put(" 正在尝试复用上次保存的 U校园 登录会话...")
                self.driver.get(self._UCLOUD_HOME)
                entry = self._wait_login_entry(timeout=15)
                if entry == 'session' and not self._confirm_session_alive():
                    entry = 'expired'
                if entry != 'session':
                    gui_log_queue.put(" 保存的登录会话已失效，改用账号密码登录...")
                    self._reset_login_state()
                    entry = None
            elif getattr(self, '_session_file_discarded', False) is True:
                # 保存的会话已作废（过期或损坏）：浏览器配置目录里可能还留着旧 Cookie，先清掉再打开登录页。
                self._reset_login_state()
            if entry is None:
                entry = self._open_login_entry(login_url)
            if entry == 'session':
                gui_log_queue.put(" 检测到已有 U校园 登录会话，继续使用当前会话。")
            else:
                self._submit_login_form(entry)
                WebDriverWait(self.driver, 120).until(
                    lambda driver: driver.current_url.startswith("https://ucloud.unipus.cn/"))

            self.anti_anti_cheat()
            self._dismiss_login_notices()
            self._save_login_cookies()

            gui_log_queue.put(" 登录验证握手成功！")
            return True

        except Exception as e:
            if self._shutdown_event.is_set():
                return False
            error_msg = str(e)
            gui_log_queue.put(f" 登录执行流阻断: {error_msg[:50]}")
            logger.error(f"详细错误: {error_msg}", exc_info=True)
            return False

    # uai.unipus.cn 的脚本加载失败时会自己降级到这个旧版 CAS 登录页（账号框只有 name="username"，没有 id）。
    LEGACY_CAS_LOGIN_URL = "https://sso.unipus.cn/sso/login?service=https%3A%2F%2Fucloud.unipus.cn%2Fhome"
    LOGIN_PAGE_ATTEMPTS = 3
    LOGIN_ENTRY_ROUND_SECONDS = 12.0
    LOGIN_FALLBACK_ROUND_SECONDS = 20.0
    # 损坏页加载完就能判定，不设间隔会在一秒内把刷新次数用完；CDN 抖动需要一点时间恢复。
    LOGIN_RELOAD_MIN_INTERVAL = 5.0
    LOGIN_AUTOFILL_RETRY_SECONDS = 10.0
    LOGIN_TAB_SWITCH_ATTEMPTS = 2
    LOGIN_TAB_SWITCH_DELAY = 3.0
    _LOGIN_USERNAME_LOCATORS = (
        (By.ID, 'username'),                            # 新版 uai.unipus.cn
        (By.CSS_SELECTOR, 'input[name="username"]'),    # 旧版 sso.unipus.cn/sso/login
    )

    @classmethod
    def _legacy_cas_login_url(cls, login_url: str) -> str:
        """把登录地址里的 service 参数拼到旧版 CAS 登录页上；取不到时回到 ucloud 首页。"""
        try:
            service = parse_qs(urlsplit(login_url or '').query).get('service', [''])[0]
        except Exception:
            service = ''
        if not service:
            return cls.LEGACY_CAS_LOGIN_URL
        return "https://sso.unipus.cn/sso/login?service=" + quote(service, safe='')

    @staticmethod
    def _is_legacy_cas_url(url: str) -> bool:
        if not isinstance(url, str) or not url:
            return False
        parts = urlsplit(url)
        return (parts.hostname or '').lower() == 'sso.unipus.cn' and (parts.path or '').startswith('/sso/login')

    def _open_login_entry(self, login_url: str):
        """打开登录页并等到账号输入框（或已有会话）出现；页面没加载完整时自动刷新，仍不行就换备用登录入口。"""
        self._last_login_alert = ''
        fallbacks = []
        if login_url != DEFAULT_LOGIN_URL:
            fallbacks.append((DEFAULT_LOGIN_URL, " 登录地址未显示账号表单，正在使用兼容登录入口..."))
        fallbacks.append((self._legacy_cas_login_url(login_url),
                          " 新版登录页一直没有显示账号表单，正在改用旧版 U校园 登录页..."))
        target = login_url
        rounds_left = self.LOGIN_PAGE_ATTEMPTS
        timeout = self.LOGIN_ENTRY_ROUND_SECONDS
        resets = reloads = 0
        self.driver.get(target)
        while not self._shutdown_event.is_set():
            round_started = time.monotonic()
            entry = self._wait_login_entry(timeout=timeout)
            if entry == 'session':
                if self._confirm_session_alive():
                    return 'session'
                entry = 'expired'
            if entry not in (None, 'broken', 'expired'):
                return entry
            if self._shutdown_event.is_set():
                break
            current = self._current_url_or_empty()
            if entry == 'expired' or (entry is None and current.startswith(self._UCLOUD_PREFIX)):
                # SSO 凭残留会话直接跳回了首页，但会话其实已失效：清掉后重新打开登录页。
                if resets >= 2:
                    break
                resets += 1
                gui_log_queue.put(" 保存的 U校园 登录会话已失效，正在重新登录...")
                self._reset_login_state()
                if target == login_url:
                    target = DEFAULT_LOGIN_URL
                self.driver.get(target)
                continue
            rounds_left -= 1
            if rounds_left > 0:
                reloads += 1
                gui_log_queue.put(f" 登录页未加载完整，正在刷新重试（第 {reloads} 次）…")
                logger.warning("登录页未显示账号表单（%s），刷新重试 %s 次", entry or '超时', reloads)
                pause = self.LOGIN_RELOAD_MIN_INTERVAL - (time.monotonic() - round_started)
                if pause > 0 and self._shutdown_event.wait(pause):
                    break
                self._reload_login_page(target)
                continue
            fallback = None
            while fallbacks:
                url, message = fallbacks.pop(0)
                if url == target or (self._is_legacy_cas_url(url) and self._is_legacy_cas_url(current)):
                    continue
                fallback = (url, message)
                break
            if fallback is None:
                break
            target, message = fallback
            gui_log_queue.put(message)
            logger.warning("登录页一直没有显示账号表单，改用备用入口: %s", urlsplit(target).hostname)
            self.driver.get(target)
            rounds_left = 1
            timeout = self.LOGIN_FALLBACK_ROUND_SECONDS
        if self._shutdown_event.is_set():
            raise TimeoutException("登录已停止")
        diagnostics = self._collect_login_page_diagnostics()
        logger.error("登录页没有显示账号表单，页面现场: %s", diagnostics)
        host = urlsplit(str(diagnostics.get('url') or '')).hostname or '未知页面'
        state = '页面未加载完整' if diagnostics.get('broken') is True else diagnostics.get('readyState') or '状态未知'
        raise TimeoutException(f"登录页没有显示账号表单（{host}，{state}）")

    def _current_url_or_empty(self) -> str:
        try:
            url = self.driver.current_url
        except UnexpectedAlertPresentException as exc:
            self._note_login_alert(exc)
            return ''
        except Exception:
            return ''
        return url if isinstance(url, str) else ''

    def _reload_login_page(self, target: str) -> None:
        current = self._current_url_or_empty()
        try:
            if not current or current.startswith(('chrome-error://', 'about:', 'data:')):
                self.driver.get(target)
            else:
                self.driver.refresh()
        except UnexpectedAlertPresentException as exc:
            self._note_login_alert(exc)
            self.driver.get(target)

    def _note_login_alert(self, exc: Optional[BaseException] = None) -> str:
        """登录页脚本出错时会弹原生 alert：记下文案（截断）并关掉，避免后续操作全部被弹窗挡住。"""
        text = getattr(exc, 'alert_text', None)
        try:
            alert = self.driver.switch_to.alert
            if not isinstance(text, str) or not text:
                text = alert.text
            alert.dismiss()
        except Exception:
            pass
        text = re.sub(r'\s+', ' ', text).strip()[:80] if isinstance(text, str) else ''
        self._last_login_alert = text or '（无文案）'
        logger.warning("登录页弹出脚本错误提示: %s", self._last_login_alert)
        return self._last_login_alert

    def _login_page_broken(self) -> bool:
        try:
            return self.driver.execute_script(sso_scripts.SSO_PAGE_BROKEN_JS) is True
        except UnexpectedAlertPresentException:
            raise
        except Exception:
            return False

    # 登录页停在「验证码登录 / 扫码登录」时切回「密码登录」；已有可见密码框时不动。
    _SWITCH_PASSWORD_TAB_JS = r"""
        if (document.readyState !== 'complete') return false;
        const shown = el => (el.offsetParent !== null || el.getClientRects().length)
            && getComputedStyle(el).visibility !== 'hidden';
        if (Array.from(document.querySelectorAll('input[type="password"]')).some(shown)) return false;
        const compact = el => (el.innerText || el.textContent || '').replace(/\s+/g, '');
        const tabs = Array.from(document.querySelectorAll(
            '[role="tab"], [class*="tab"], li, a, span, div, button, p'))
            .filter(el => shown(el) && /^(?:账号)?密码登录$|^账号登录$/.test(compact(el)));
        const target = tabs.find(el => !tabs.some(other => other !== el && el.contains(other)));
        if (!target) return false;
        target.click();
        return true;
    """

    def _switch_to_password_login(self) -> bool:
        try:
            switched = self.driver.execute_script(self._SWITCH_PASSWORD_TAB_JS) is True
        except UnexpectedAlertPresentException:
            raise
        except Exception:
            return False
        if switched:
            gui_log_queue.put(" 登录页没有停在「密码登录」，已自动切换")
        return switched

    _LOGIN_DIAGNOSTICS_JS = r"""
        const shown = el => (el.offsetParent !== null || el.getClientRects().length)
            && getComputedStyle(el).visibility !== 'hidden';
        const counts = {};
        for (const el of document.querySelectorAll('input')) {
            const key = (el.type || 'text') + (el.id ? '#' + el.id : '')
                + (el.name ? '[name=' + el.name + ']' : '') + (shown(el) ? '' : '(hidden)');
            counts[key] = (counts[key] || 0) + 1;
        }
        return {
            title: String(document.title || '').slice(0, 60),
            readyState: document.readyState,
            has_usso: typeof window.usso,
            has_jquery: typeof window.jQuery,
            inputs: Object.keys(counts).slice(0, 12)
                .map(key => counts[key] > 1 ? key + ' x' + counts[key] : key).join(', '),
            body_head: String((document.body && document.body.innerText) || '')
                .replace(/\s+/g, ' ').trim().slice(0, 120),
        };
    """

    def _collect_login_page_diagnostics(self) -> Dict[str, Any]:
        """登录失败时记录页面现场（只记域名和路径，不读输入框的值，不记 query 里的 ticket 等参数）。"""
        info: Dict[str, Any] = {}
        url = self._current_url_or_empty()
        parts = urlsplit(url)
        if parts.scheme in ('http', 'https'):
            port = f":{parts.port}" if parts.port else ''
            info['url'] = f"{parts.scheme}://{parts.hostname or ''}{port}{parts.path or ''}"
        else:
            info['url'] = f"{parts.scheme}:" if parts.scheme else ''
        try:
            info['broken'] = self._login_page_broken()
        except UnexpectedAlertPresentException as exc:
            self._note_login_alert(exc)
            info['broken'] = True
        alert = getattr(self, '_last_login_alert', '')
        if isinstance(alert, str) and alert:
            info['alert'] = alert
        try:
            page = self.driver.execute_script(self._LOGIN_DIAGNOSTICS_JS)
        except Exception as exc:
            page = None
            info['page_error'] = type(exc).__name__
        if isinstance(page, dict):
            for key in ('title', 'readyState', 'has_usso', 'has_jquery', 'inputs', 'body_head'):
                value = page.get(key)
                if isinstance(value, str):
                    info[key] = value
        return info

    @staticmethod
    def _element_attr(element, name: str) -> str:
        try:
            value = element.get_attribute(name)
        except Exception:
            return ''
        return value if isinstance(value, str) else ''

    def _submit_login_form(self, username) -> bool:
        """填写账号密码并提交：新版登录页逐项操作，其他页面（旧版 CAS 等）用通用填表脚本。返回是否已提交。"""
        if self._element_attr(username, 'id') == 'username':
            self._submit_uai_login_form(username)
            submitted = True
        else:
            self._fill_login_input(username, self.config.username, '账号')
            result = self._submit_login_form_by_script()
            submitted = result == 'submitted'
            logger.info("登录页自动填写结果: %s", result)
            if not submitted:
                logger.warning("无法自动填写登录表单，页面现场: %s", self._collect_login_page_diagnostics())
                gui_log_queue.put(" 无法自动填写登录表单，请在任务栏点开课程浏览器，手动登录 U校园（120 秒内）...")
        if submitted:
            gui_log_queue.put(" 如果遇到验证码，请在任务栏点开课程浏览器，手动完成人机验证。")
        gui_log_queue.put("【等待】正在智能轮询登录状态...")
        return submitted

    def _submit_uai_login_form(self, username) -> None:
        password = WebDriverWait(self.driver, 20).until(
            EC.element_to_be_clickable((By.ID, 'password')))
        agreement_check = self.driver.find_element(By.ID, 'agreement')
        self._fill_login_input(username, self.config.username, '账号')
        self._fill_login_input(password, self.config.password, '密码')
        if not agreement_check.is_selected():
            agreement_control = WebDriverWait(self.driver, 20).until(
                EC.element_to_be_clickable((
                    By.CSS_SELECTOR,
                    'label.usso-agreements-checkbox .usso-checkbox'
                )))
            agreement_control.click()
            try:
                for agree_button in self.driver.find_elements(
                        By.CSS_SELECTOR, '.usso-modal-agreement .usso-btn-primary'):
                    if agree_button.is_displayed():
                        agree_button.click()
                        gui_log_queue.put(" 已确认服务协议与隐私政策")
                        break
            except Exception:
                pass

        login_btn = WebDriverWait(self.driver, 20).until(
            EC.element_to_be_clickable((
                By.CSS_SELECTOR,
                '[id^="rc-tabs-"][id$="-panel-1"] form button'
            )))
        login_btn.click()

    def _submit_login_form_by_script(self) -> str:
        """用通用填表脚本填写并提交（兼容新版和旧版 CAS 页）；表单或按钮没就绪时短暂重试。"""
        username = str(self.config.username or '')
        password = str(getattr(self.config, 'password', '') or '')
        result = 'no_form'
        switches = 0
        deadline = time.monotonic() + self.LOGIN_AUTOFILL_RETRY_SECONDS
        while not self._shutdown_event.is_set():
            try:
                raw = self.driver.execute_script(sso_scripts.SSO_AUTOFILL_JS, username, password)
                result = raw if isinstance(raw, str) else 'no_form'
            except UnexpectedAlertPresentException as exc:
                self._note_login_alert(exc)
                result = 'alert'
            except Exception as exc:
                result = f'error:{type(exc).__name__}'
            if result == 'submitted' or time.monotonic() >= deadline:
                return result
            if (result == 'no_form' and switches < self.LOGIN_TAB_SWITCH_ATTEMPTS
                    and self._switch_to_password_login()):
                switches += 1
            time.sleep(0.5)
        return result

    _UCLOUD_PREFIX = "https://ucloud.unipus.cn/"
    _UCLOUD_HOME = "https://ucloud.unipus.cn/home"

    # 登录后可能出现的「知道了」与防作弊公告；其余常见弹窗由 PopupWatcher 持续兜底。
    _LOGIN_NOTICE_XPATHS = (
        '/html/body/div[3]/div/div[2]/div/div[2]/div/div/div/div[4]/button',
        '/html/body/div[4]/div/div/div/div[2]/div/div/div[4]/div[5]',
    )

    def _dismiss_login_notices(self, initial_wait: float = 2.5, settle: float = 1.5) -> int:
        """同时轮询两个登录公告，出现就点；都没出现时最多只等 initial_wait 秒。"""
        pending = list(self._LOGIN_NOTICE_XPATHS)
        clicked = 0
        deadline = time.monotonic() + initial_wait
        while pending and time.monotonic() < deadline and not self._shutdown_event.is_set():
            for xpath in list(pending):
                try:
                    for element in self.driver.find_elements(By.XPATH, xpath):
                        if element.is_displayed():
                            element.click()
                            pending.remove(xpath)
                            clicked += 1
                            # 点掉一个后，下一个公告可能紧接着弹出，再给一点时间。
                            deadline = max(deadline, time.monotonic() + settle)
                            break
                except Exception:
                    pass
            if pending:
                time.sleep(0.2)
        return clicked

    @staticmethod
    def _read_live_jwt(driver) -> str:
        cookie = driver.get_cookie("jwt") or {}
        if cookie.get("value"):
            return cookie["value"]
        try:
            return driver.execute_script("""
                let legacy = null;
                let portal = null;
                try { legacy = JSON.parse(localStorage.getItem('__token') || 'null'); } catch (_) {}
                try { portal = JSON.parse(localStorage.getItem('PORTAL_STATE_PERSISTENT') || 'null'); } catch (_) {}
                return (legacy && legacy.jwt) ||
                    (portal && (portal.Authorization || (portal.tokenInfo && portal.tokenInfo.jwt))) || '';
            """) or ''
        except JavascriptException:
            return ''

    @staticmethod
    def _jwt_expired(token: str, leeway: float = 60.0) -> bool:
        """解析 JWT 的 exp；解析不了时按未过期处理，交给后续流程判断。"""
        try:
            payload = str(token).replace('Bearer ', '').split('.')[1]
            payload += '=' * (-len(payload) % 4)
            exp = json.loads(base64.urlsafe_b64decode(payload)).get('exp')
            return bool(exp) and float(exp) < time.time() + leeway
        except Exception:
            return False

    _SSO_EXPIRE_COOKIE = 'SSOExpireTime'

    @classmethod
    def _sso_cookie_expired(cls, cookies, leeway: float = 120.0) -> bool:
        """读取 SSO 写在 .unipus.cn 上的 SSOExpireTime（Unix 秒）；没有或解析不了时按未过期处理。"""
        for cookie in cookies or ():
            if not isinstance(cookie, dict) or cookie.get('name') != cls._SSO_EXPIRE_COOKIE:
                continue
            try:
                expire_at = float(str(cookie.get('value') or '').strip())
            except ValueError:
                return False
            if expire_at > 1e12:
                expire_at /= 1000.0
            return 0 < expire_at < time.time() + leeway
        return False

    def sso_session_expired(self, leeway: float = 300.0) -> bool:
        """当前浏览器里的 SSO 登录态是否已过期（或即将过期）。"""
        try:
            cookies = self.driver.execute_cdp_cmd('Network.getAllCookies', {}).get('cookies') or []
        except Exception:
            return False
        return self._sso_cookie_expired(cookies, leeway=leeway)

    def refresh_sso_login(self) -> bool:
        """SSO 过期时在开始任务前主动重新登录，完成后回到原来的页面。"""
        try:
            return_url = self.driver.current_url or ''
        except Exception:
            return_url = ''
        # 清掉过期的 TGC/jwt，否则 SSO 页可能凭残留会话直接跳回首页而不显示账号表单。
        self._reset_login_state()
        if not self._login():
            return False
        if return_url.startswith(self._UCLOUD_PREFIX) and return_url.rstrip('/') != self._UCLOUD_HOME:
            try:
                self.driver.get(return_url)
            except Exception as exc:
                logger.debug(f"重新登录后返回原页面失败: {str(exc)[:120]}")
        return True

    def _wait_login_entry(self, timeout: float = 30.0):
        """等到登录入口状态明确：返回账号输入框元素、'session'（已有有效会话）、'expired'（保存的会话已过期）、
        'broken'（登录页没加载完整或弹出了脚本错误，应刷新）；超时返回 None。"""
        deadline = time.monotonic() + timeout
        tab_switches = 0
        next_tab_switch = time.monotonic() + self.LOGIN_TAB_SWITCH_DELAY
        while time.monotonic() < deadline and not self._shutdown_event.is_set():
            try:
                if self.driver.current_url.startswith(self._UCLOUD_PREFIX):
                    token = self._read_live_jwt(self.driver)
                    if token:
                        return 'expired' if self._jwt_expired(token) else 'session'
                else:
                    # 损坏页里的输入框提交了也没反应，不当成可用表单，交给调用方立刻刷新。
                    if self._login_page_broken():
                        return 'broken'
                    for locator in self._LOGIN_USERNAME_LOCATORS:
                        element = self._find_clickable(locator)
                        if element:
                            return element
                    if (tab_switches < self.LOGIN_TAB_SWITCH_ATTEMPTS
                            and time.monotonic() >= next_tab_switch):
                        next_tab_switch = time.monotonic() + self.LOGIN_TAB_SWITCH_DELAY
                        if self._switch_to_password_login():
                            tab_switches += 1
            except UnexpectedAlertPresentException as exc:
                self._note_login_alert(exc)
                return 'broken'
            except (NoSuchElementException, StaleElementReferenceException, JavascriptException):
                pass
            time.sleep(0.3)
        return None

    def _find_clickable(self, locator):
        try:
            return EC.element_to_be_clickable(locator)(self.driver) or None
        except (NoSuchElementException, StaleElementReferenceException):
            return None

    def _confirm_session_alive(self, timeout: float = 15.0) -> bool:
        """jwt 未过期也可能已被服务器作废：首页渲染完成算有效，被踢回 SSO 算失效；判断不了时按有效处理。"""
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline and not self._shutdown_event.is_set():
            try:
                if not self.driver.current_url.startswith(self._UCLOUD_PREFIX):
                    return False
            except WebDriverException:
                return True
            if self._home_ready(self.driver):
                return True
            time.sleep(0.3)
        return True

    def _reset_login_state(self) -> None:
        """清掉失效的登录残留（本站存储与全部 cookie），让 SSO 重新显示账号表单。"""
        try:
            self.driver.execute_script("try { localStorage.clear(); sessionStorage.clear(); } catch (e) {}")
        except Exception:
            pass
        try:
            self.driver.execute_cdp_cmd('Network.clearBrowserCookies', {})
        except Exception:
            try:
                self.driver.delete_all_cookies()
            except Exception:
                pass
        path = self._login_cookie_file()
        if path:
            try:
                os.remove(path)
            except OSError:
                pass

    _LOGIN_COOKIE_FILE = 'unipus_session.json'

    def _login_cookie_file(self) -> Optional[str]:
        # 只在固定配置目录下保存；临时配置目录（兜底启动）不落盘。
        session_dir = getattr(self.driver, '_unipus_session_dir', None)
        if not isinstance(session_dir, str) or not session_dir:
            return None
        return os.path.join(session_dir, self._LOGIN_COOKIE_FILE)

    def _save_login_cookies(self) -> bool:
        """U校园的登录 cookie 都是会话 cookie，浏览器一关就丢；登录成功后自行保存一份。"""
        path = self._login_cookie_file()
        if not path:
            return False
        try:
            cookies = self.driver.execute_cdp_cmd('Network.getAllCookies', {}).get('cookies') or []
            kept = []
            for cookie in cookies:
                domain = cookie.get('domain') or ''
                if not domain.lstrip('.').endswith('unipus.cn'):
                    continue
                item = {key: cookie[key] for key in ('name', 'value', 'domain', 'path', 'secure', 'httpOnly')
                        if key in cookie}
                if cookie.get('sameSite'):
                    item['sameSite'] = cookie['sameSite']
                if not cookie.get('session') and cookie.get('expires', -1) > 0:
                    item['expires'] = cookie['expires']
                kept.append(item)
            if not any(item.get('name') == 'jwt' for item in kept):
                return False
            temp_path = path + '.tmp'
            with open(temp_path, 'w', encoding='utf-8') as handle:
                json.dump({'saved_at': time.time(), 'cookies': kept}, handle, ensure_ascii=False)
            os.replace(temp_path, path)
            return True
        except Exception as exc:
            logger.debug(f"保存登录会话失败: {str(exc)[:120]}")
            return False

    def _restore_login_cookies(self) -> bool:
        """把上次保存的登录 cookie 注入浏览器；jwt 已过期或文件损坏时删除文件并返回 False。"""
        # 记录这次是否丢弃了保存的会话（过期或损坏），_login 据此清理浏览器里残留的旧 Cookie。
        self._session_file_discarded = False
        path = self._login_cookie_file()
        if not path or not os.path.exists(path):
            return False
        try:
            with open(path, 'r', encoding='utf-8') as handle:
                cookies = json.load(handle).get('cookies') or []
            jwt_value = next((c.get('value') for c in cookies if c.get('name') == 'jwt'), '')
            if not jwt_value or self._jwt_expired(jwt_value):
                self._session_file_discarded = True
                os.remove(path)
                return False
            if self._sso_cookie_expired(cookies):
                # jwt 有效期约 2 天，SSO 登录态（TGC）只有约 2 小时：只恢复 jwt 时 ucloud 正常，
                # 但新版课程页要走 SSO 认证，会在做题时被踢回登录页，所以这里直接改用账号密码登录。
                gui_log_queue.put(" 保存的 U校园 SSO 登录已过期（有效期约 2 小时），改用账号密码重新登录...")
                self._session_file_discarded = True
                os.remove(path)
                return False
            payload = []
            for cookie in cookies:
                item = dict(cookie)
                domain = item.get('domain') or ''
                if not domain.startswith('.'):
                    # 仅限主机的 cookie（如 sso.unipus.cn 的 TGC）用 url 注入，避免变成整域 cookie。
                    item.pop('domain', None)
                    item['url'] = f"https://{domain}{item.get('path') or '/'}"
                payload.append(item)
            self.driver.execute_cdp_cmd('Network.setCookies', {'cookies': payload})
            return True
        except Exception as exc:
            logger.debug(f"恢复登录会话失败: {str(exc)[:120]}")
            self._session_file_discarded = True
            try:
                os.remove(path)
            except OSError:
                pass
            return False

    def _sync_auth_state(self, legacy_token: Optional[str], configured_jwt: Optional[str]) -> Dict[str, Any]:
        cookie = self.driver.get_cookie("jwt") or {}
        cookie_jwt = cookie.get("value") or ""
        return self.driver.execute_script(r"""
            const configuredLegacy = arguments[0];
            const configuredJwt = arguments[1];
            const cookieJwt = arguments[2] || '';
            const jwtExp = token => {
                try {
                    const raw = String(token || '').replace(/^Bearer\s+/i, '');
                    const part = raw.split('.')[1];
                    if (!part) return null;
                    const b64 = part.replace(/-/g, '+').replace(/_/g, '/');
                    const pad = b64 + '='.repeat((4 - b64.length % 4) % 4);
                    const data = JSON.parse(atob(pad));
                    return typeof data.exp === 'number' ? data.exp : null;
                } catch (_) { return null; }
            };
            const nowSec = Date.now() / 1000;
            const isExpired = token => {
                const exp = jwtExp(token);
                return exp !== null && exp < nowSec + 60;
            };

            let legacy = null;
            const legacyRaw = localStorage.getItem('__token');
            if (legacyRaw) {
                try { legacy = JSON.parse(legacyRaw); }
                catch (_) { localStorage.removeItem('__token'); }
            }

            let portal = {};
            try { portal = JSON.parse(localStorage.getItem('PORTAL_STATE_PERSISTENT') || '{}') || {}; }
            catch (_) {}

            const liveJwt = (legacy && legacy.jwt) || '';
            const portalJwt = portal.Authorization || (portal.tokenInfo && portal.tokenInfo.jwt) || '';

            const candidates = [
                {source: 'legacy', token: liveJwt},
                {source: 'portal', token: portalJwt},
                {source: 'cookie', token: cookieJwt},
            ].filter(item => !!item.token);
            const valid = candidates.filter(item => !isExpired(item.token));

            let chosen = null;
            if (valid.length) {
                chosen = valid[0];
                // 持久配置目录里 localStorage 可能残留旧会话的未过期 token，而新登录后 cookie 已更新：
                // 若 cookieJwt 有效且过期时间更新，优先采用 cookieJwt，避免旧 token 触发 401 踢出登录。
                const cookieEntry = valid.find(item => item.source === 'cookie');
                if (cookieEntry && chosen.source !== 'cookie') {
                    const cExp = jwtExp(cookieEntry.token);
                    const chosenExp = jwtExp(chosen.token);
                    if (cExp !== null && chosenExp !== null && cExp > chosenExp) {
                        chosen = cookieEntry;
                    }
                }
            } else if (candidates.length) {
                chosen = candidates[0];
            }

            let jwt = (chosen && chosen.token) || configuredJwt || '';
            let source = chosen ? chosen.source : (configuredJwt ? 'configured' : 'none');

            if (!chosen && configuredLegacy) {
                try {
                    legacy = JSON.parse(configuredLegacy);
                    jwt = legacy.jwt || jwt;
                    source = 'configured-legacy';
                    localStorage.setItem('__token', JSON.stringify(legacy));
                } catch (_) {}
            }

            if (jwt) {
                if (!portalJwt || portalJwt !== jwt) {
                    portal.Authorization = jwt;
                    portal.tokenInfo = Object.assign({}, portal.tokenInfo || {}, {jwt});
                    localStorage.setItem('PORTAL_STATE_PERSISTENT', JSON.stringify(portal));
                }
                if (legacy && legacy.jwt && legacy.jwt !== jwt) {
                    const legacyExp = jwtExp(legacy.jwt);
                    const jwtExpVal = jwtExp(jwt);
                    if (isExpired(legacy.jwt) || (jwtExpVal !== null && legacyExp !== null && jwtExpVal > legacyExp)) {
                        legacy.jwt = jwt;
                        localStorage.setItem('__token', JSON.stringify(legacy));
                    }
                }
                if (!cookieJwt || (cookieJwt !== jwt && isExpired(cookieJwt))) {
                    document.cookie = 'jwt=' + jwt + '; domain=.unipus.cn; path=/; Secure; SameSite=None';
                }
            }

            return {
                source,
                hasLegacy: !!(legacy && legacy.jwt),
                hasPortal: !!(portal.Authorization || (portal.tokenInfo && portal.tokenInfo.jwt))
            };
        """, legacy_token, configured_jwt, cookie_jwt)

    @staticmethod
    def _fill_login_input(element, value: str, label: str = '输入框') -> bool:
        script = """
            const el = arguments[0], value = arguments[1];
            el.focus();
            const proto = Object.getPrototypeOf(el);
            const desc = Object.getOwnPropertyDescriptor(proto, 'value');
            if (desc && desc.set) { desc.set.call(el, value); } else { el.value = value; }
            el.dispatchEvent(new Event('input', {bubbles: true}));
            el.dispatchEvent(new Event('change', {bubbles: true}));
            return el.value;
        """
        try:
            written = element.parent.execute_script(script, element, value)
        except Exception as exc:
            print(f"  {label}写入异常: {type(exc).__name__}")
            written = None
        if written == value:
            return True

        try:
            element.click()
            element.send_keys(Keys.CONTROL, 'a')
            element.send_keys(Keys.DELETE)
            element.send_keys(value)
            written = element.get_attribute('value') or ''
        except Exception as exc:
            print(f"  {label}键盘写入异常: {type(exc).__name__}")
            return False
        if written != value:
            print(f"  {label}写入校验失败")
            return False
        return True

    @staticmethod
    def _has_live_auth(driver) -> bool:
        cookie = driver.get_cookie("jwt") or {}
        if cookie.get("value"):
            return True
        try:
            return bool(driver.execute_script("""
                let legacy = null;
                let portal = null;
                try { legacy = JSON.parse(localStorage.getItem('__token') || 'null'); } catch (_) {}
                try { portal = JSON.parse(localStorage.getItem('PORTAL_STATE_PERSISTENT') || 'null'); } catch (_) {}
                return !!((legacy && legacy.jwt) ||
                    (portal && (portal.Authorization || (portal.tokenInfo && portal.tokenInfo.jwt))));
            """))
        except Exception:
            return False

    @staticmethod
    def _home_ready(driver) -> bool:
        try:
            cookie = driver.get_cookie("jwt") or {}
            return bool(driver.execute_script("""
                if (location.hostname !== 'ucloud.unipus.cn') return false;
                let legacy = null;
                let portal = null;
                try { legacy = JSON.parse(localStorage.getItem('__token') || 'null'); } catch (_) {}
                try { portal = JSON.parse(localStorage.getItem('PORTAL_STATE_PERSISTENT') || 'null'); } catch (_) {}
                const loading = document.querySelector('#root-loading');
                const loadingVisible = loading && getComputedStyle(loading).display !== 'none';
                const root = document.querySelector('#root');
                const rendered = !!(root && (root.innerText || '').trim().length > 20);
                const authenticated = !!((legacy && legacy.jwt) ||
                    (portal && (portal.Authorization || (portal.tokenInfo && portal.tokenInfo.jwt))) || arguments[0]);
                return authenticated && rendered && !loadingVisible;
            """, cookie.get("value") or ""))
        except Exception:
            return False

    def anti_anti_cheat(self):
        legacy_token, configured_jwt = _parse_auth_token(self.config.token_full)
        if self.config.token_full and not configured_jwt:
            print(" 配置的 token_full 格式无效，改用本次登录会话")

        try:
            WebDriverWait(self.driver, 45).until(self._has_live_auth)
        except TimeoutException:
            if not configured_jwt:
                raise
            print(" 未检测到实时登录凭据，使用配置中的 token")

        state = self._sync_auth_state(legacy_token, configured_jwt)
        print(f" 登录认证来源: {state.get('source', 'unknown')}")

        self.driver.get(UCLOUD_HOME_URL)
        WebDriverWait(self.driver, 45).until(self._home_ready)
        self._sync_auth_state(legacy_token, configured_jwt)



class PopupWatcher:
    IS_UNIPUS_POPUP_WATCHER = True
    POLL_INTERVAL = 1.5
    PAUSE_POLL_INTERVAL = 0.3
    TIMEOUT_BACKOFF = 15.0
    MAX_CONSECUTIVE_TIMEOUTS = 2

    def __init__(self, driver):
        self.driver = driver
        self._stop_event = threading.Event()
        self._pause_lock = threading.Lock()
        self._pause_depth = 0
        self.consecutive_timeouts = 0

    def stop(self):
        self._stop_event.set()

    @contextlib.contextmanager
    def paused(self):
        """暂停轮询（可嵌套）；只是不再发起新的检查，不会等待正在进行的那一次。"""
        with self._pause_lock:
            self._pause_depth += 1
        try:
            yield self
        finally:
            with self._pause_lock:
                self._pause_depth = max(0, self._pause_depth - 1)

    def is_paused(self) -> bool:
        return self._pause_depth > 0

    def _is_session_dead(self, exc: Exception) -> bool:
        if isinstance(exc, (InvalidSessionIdException, ConnectionRefusedError)):
            return True
        msg = str(exc).lower()
        if any(token in msg for token in (
            'invalid session id', 'disconnected', 'not connected to devtools',
            'chrome not reachable', 'unable to connect', 'connection refused',
            'session deleted', 'max retries exceeded',
            'failed to establish a new connection', 'newconnectionerror',
            'connection aborted', 'remote end closed connection',
        )):
            return True
        if isinstance(exc, NoSuchWindowException) or any(token in msg for token in (
            'no such window', 'target window already closed', 'web view not found',
        )):
            try:
                return not list(self.driver.window_handles or [])
            except Exception:
                return True
        return False

    def _handle_timeout(self, exc: Exception) -> bool:
        """浏览器命令超时：主线程会负责熔断和报错，这里只退避；连续超时就停止，返回 False 表示退出循环。"""
        self.consecutive_timeouts += 1
        detail = f"{type(exc).__name__}: {str(exc)[:120]}"
        if self.consecutive_timeouts >= self.MAX_CONSECUTIVE_TIMEOUTS:
            logger.warning(f"弹窗监控连续响应超时，已自动停止，请重启浏览器: {detail}")
            return False
        logger.warning(f"弹窗监控响应超时，暂停轮询等待浏览器恢复: {detail}")
        self._stop_event.wait(self.TIMEOUT_BACKOFF)
        return True

    def run(self):
        while not self._stop_event.is_set():
            if self.is_paused():
                self._stop_event.wait(self.PAUSE_POLL_INTERVAL)
                continue
            try:
                self._click_known_buttons()
                self.consecutive_timeouts = 0
            except Exception as e:
                if self._stop_event.is_set():
                    break
                if is_driver_timeout_error(e):
                    if not self._handle_timeout(e):
                        break
                    continue
                self.consecutive_timeouts = 0
                if self._is_session_dead(e):
                    logger.warning(f"弹窗监控已停止，浏览器会话不可用: {str(e)[:120]}")
                    break
                if isinstance(e, WebDriverException):
                    logger.warning(f"弹窗监控瞬态异常，稍后重试: {str(e)[:120]}")
                    self._stop_event.wait(3.0)
                    continue
                error_msg = f"{type(e).__name__}: {str(e)}"
                print(f"操作失败: {error_msg[:120]}")
                logger.warning(f"弹窗监控操作失败: {error_msg[:200]}")
                self._stop_event.wait(5.0)
                continue
            self._stop_event.wait(self.POLL_INTERVAL)

    def _click_known_buttons(self):
        js = r"""
        const host = (location && location.hostname) || '';
        if (host === 'sso.unipus.cn' || host === 'uai.unipus.cn') return false;
        const blockedModal = /退出|登出|注销|重新登录|登录已|登录失效|登录过期|其他地方|其他设备|异地|提交|交卷|重置|删除|离开|取消作答/;
        function isVisible(w, el) {
            if (!el || !el.getClientRects || !el.getClientRects().length) return false;
            try {
                const st = w.getComputedStyle ? w.getComputedStyle(el) : null;
                if (st && (st.display === 'none' || st.visibility === 'hidden' || st.opacity === '0')) return false;
            } catch (e) {}
            return !el.disabled && el.getAttribute('aria-disabled') !== 'true';
        }
        function findBtn(w) {
            const selectors = [
                '.know-box .iKnow',
                '.ant-modal-confirm-btns .ant-btn-primary',
                '.system-info-cloud-ok-button'
            ];
            for (let sel of selectors) {
                const nodes = w.document.querySelectorAll(sel);
                for (let b of nodes) {
                    if (!isVisible(w, b)) continue;
                    if (sel === '.ant-modal-confirm-btns .ant-btn-primary') {
                        const modal = b.closest('.ant-modal-confirm, .ant-modal-content, .ant-modal');
                        const text = ((modal && modal.innerText) || '').replace(/\s+/g, '');
                        if (blockedModal.test(text)) continue;
                    }
                    return b;
                }
            }
            return null;
        }
        function clickBtn(btn) {
            ['mouseover','mousedown','mouseup'].forEach(ev => {
                btn.dispatchEvent(new MouseEvent(ev, {bubbles:true}));
            });
            btn.click();
        }
        let btn = findBtn(window);
        if (btn) { clickBtn(btn); return true; }
        for (let i=0; i<window.frames.length; i++) {
            try {
                btn = findBtn(window.frames[i]);
                if (btn) { clickBtn(btn); return true; }
            } catch(e) {}
        }
        return false;
        """
        self.driver.execute_script(js)
