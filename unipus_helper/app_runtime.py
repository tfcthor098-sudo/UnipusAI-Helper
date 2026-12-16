"""公共运行时：程序目录、临时目录、日志、全局日志队列与配置读取。

从 UnipusAI_Helper.py 拆出（拆分第 1 步），主模块保留同名转发导入。
DEBUG_MODE 由 Config.from_json 改写，读取时要用 ``app_runtime.DEBUG_MODE``；
``from ... import DEBUG_MODE`` 拿到的只是导入那一刻的值。
"""
import contextlib
import json
import logging
import os
import queue
import sys
import tempfile
import threading
from dataclasses import dataclass
from datetime import datetime
from glob import glob
from logging.handlers import RotatingFileHandler
from typing import Any, Dict, Optional, Tuple

from unipus_helper.browser import DEFAULT_BROWSER, normalize_browser
from unipus_helper.paths import PROJECT_ROOT
from unipus_helper.record_skip import normalize_skip_record_mode

BASE_DIR = str(PROJECT_ROOT)


def _prepare_frozen_stdio() -> None:
    global _FROZEN_NULL_STREAMS
    _FROZEN_NULL_STREAMS = ()
    if not getattr(sys, "frozen", False):
        return
    null_streams = []
    for name in ("stdout", "stderr"):
        if getattr(sys, name, None) is None:
            stream = open(os.devnull, "w", encoding="utf-8")
            setattr(sys, name, stream)
            null_streams.append(stream)
    _FROZEN_NULL_STREAMS = tuple(null_streams)


_FROZEN_NULL_STREAMS = ()
_prepare_frozen_stdio()


def ensure_writable_temp_dir() -> str:
    candidates = []
    for name in ('TEMP', 'TMP'):
        value = os.environ.get(name)
        if value and value not in candidates:
            candidates.append(value)
    local_appdata = os.environ.get('LOCALAPPDATA')
    if local_appdata:
        app_temp = os.path.join(local_appdata, 'UnipusAI-Helper', 'tmp')
        if app_temp not in candidates:
            candidates.append(app_temp)
    program_temp = os.path.join(BASE_DIR, 'logs', 'tmp')
    if program_temp not in candidates:
        candidates.append(program_temp)
    workspace_temp = os.path.join(BASE_DIR, '.tmp')
    if workspace_temp not in candidates:
        candidates.append(workspace_temp)

    original_temp = os.environ.get('TEMP', '')
    for candidate in candidates:
        try:
            os.makedirs(candidate, exist_ok=True)
            probe = os.path.join(candidate, f'.ucampus_write_probe_{os.getpid()}')
            with open(probe, 'w', encoding='utf-8') as handle:
                handle.write('ok')
            os.remove(probe)
        except Exception:
            continue
        os.environ['TEMP'] = candidate
        os.environ['TMP'] = candidate
        try:
            tempfile.tempdir = candidate
        except Exception:
            pass
        if original_temp and os.path.abspath(original_temp) != os.path.abspath(candidate):
            print(f" 系统临时目录不可写，已切换到: {candidate}")
        return candidate
    return ''


def _writable_data_dir(*candidates: str) -> Optional[str]:
    """按顺序创建候选目录，返回第一个可用的；都不可用时返回 None。"""
    for candidate in dict.fromkeys(c for c in candidates if c):
        try:
            os.makedirs(candidate, exist_ok=True)
            return candidate
        except OSError:
            continue
    return None


_SELENIUM_ENV_LOCK = threading.Lock()


@contextlib.contextmanager
def _selenium_offline_env():
    """临时让 Selenium Manager 只用本地缓存解析 driver（SE_OFFLINE），退出时恢复原环境变量。"""
    with _SELENIUM_ENV_LOCK:
        previous = os.environ.get('SE_OFFLINE')
        os.environ['SE_OFFLINE'] = 'true'
        try:
            yield
        finally:
            if previous is None:
                os.environ.pop('SE_OFFLINE', None)
            else:
                os.environ['SE_OFFLINE'] = previous


gui_log_queue = queue.Queue()

DEBUG_MODE = False

APP_VERSION = "3.9.20"

DEFAULT_LOGIN_URL = "https://uai.unipus.cn/sso/index.html?service=https%3A%2F%2Fucloud.unipus.cn%2Fhome"
UCLOUD_HOME_URL = "https://ucloud.unipus.cn/home"

logger = logging.getLogger('UCampusBot')


def setup_logging():

    def clean_all_logs(log_dir):
        try:
            log_pattern = os.path.join(log_dir, 'ucampus_*.log')
            log_files = glob(log_pattern)
            for old_file in log_files:
                try:
                    os.remove(old_file)
                except:
                    pass
        except Exception:
            pass

    logger = logging.getLogger('UCampusBot')
    if logger.handlers:
        # 已经初始化过：重复调用会把 sys.stdout（此时已被 PrintRedirector 接管）
        # 再包一层 StreamHandler，日志会自我递归直到 RecursionError
        return logger
    logger.setLevel(logging.DEBUG)
    logger.handlers = []
    log_dir = os.path.join(BASE_DIR, 'logs')
    os.makedirs(log_dir, exist_ok=True)
    clean_all_logs(log_dir)
    log_file = os.path.join(log_dir, f'ucampus_{datetime.now().strftime("%Y-%m-%d_%H-%M-%S")}.log')

    file_handler = logging.FileHandler(log_file, encoding='utf-8')
    file_handler.setLevel(logging.DEBUG)
    file_formatter = logging.Formatter(
        '[%(asctime)s] [%(levelname)s] [%(funcName)s:%(lineno)d]\n%(message)s\n',
        datefmt='%H:%M:%S'
    )
    file_handler.setFormatter(file_formatter)
    logger.addHandler(file_handler)

    try:
        grade_handler = RotatingFileHandler(os.path.join(log_dir, 'score_diagnostics.log'),
                                            maxBytes=1024 * 1024, backupCount=2, encoding='utf-8')
        grade_handler.setFormatter(file_formatter)
        grade_handler.addFilter(lambda record: getattr(record, 'score_diagnostic', False))
        logger.addHandler(grade_handler)
    except OSError:
        logger.warning('无法打开缺分核查日志，原因仍会写入运行日志。')

    console_handler = logging.StreamHandler(sys.stdout)
    console_handler.setLevel(logging.INFO)

    class ConsoleFilter(logging.Filter):
        def filter(self, record):
            if record.levelno >= logging.ERROR:
                record.msg = f" {record.msg}"
            return True

    console_handler.addFilter(ConsoleFilter())
    console_formatter = logging.Formatter('%(message)s')
    console_handler.setFormatter(console_formatter)
    logger.addHandler(console_handler)

    class PrintRedirector:
        def __init__(self, logger, level=logging.INFO):
            self.logger = logger
            self.level = level
            self.buffer = ""

        def write(self, text):
            if text.strip():
                if any(x in text for x in ['Error', 'Exception', 'Traceback']):
                    self.logger.error(text.strip())
                elif 'Warning' in text:
                    self.logger.warning(text.strip())
                else:
                    self.logger.info(text.strip())
                gui_log_queue.put(text.strip())

        def flush(self):
            pass

    sys.stdout = PrintRedirector(logger)
    return logger


def _as_bool(value: Any, default: bool = False) -> bool:
    """兼容 JSON 布尔与字符串布尔的开关解析。"""
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return bool(value)
    text = str(value).strip().lower()
    if text in ("", "none", "null"):
        return default
    return text not in ("0", "false", "no", "off", "disabled", "disable")


@dataclass(frozen=True)
class Config:
    url: str
    username: str
    password: str
    api_key: str
    token_full: str
    base_url: str
    model: str
    temperature: float
    max_tokens: int
    tts_engine: str = "auto"
    tts_voice: str = ""
    tts_proxy: str = ""
    screenshot: bool = False
    browser: str = DEFAULT_BROWSER
    record_score_threshold: float = 70
    score_threshold: float = 80
    skip_record_mode: str = "off"
    answer_api_enabled: bool = False
    answer_api_cache: bool = True
    answer_api_open_id: str = ""
    answer_api_secret: str = ""
    answer_api_host: str = ""
    answer_api_timeout: float = 30.0
    study_pacing_enabled: bool = False
    reading_speed_wpm: int = 220
    typing_speed_cpm: int = 180

    @property
    def ai_configured(self) -> bool:
        return bool(
            (self.api_key or "").strip()
            and (self.base_url or "").strip()
            and (self.model or "").strip()
        )

    @classmethod
    def from_json(cls, path: str = "config.json") -> "Config":
        with open(path, "r", encoding="UTF-8") as f:
            data = json.load(f)
        return cls.from_dict(data)

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "Config":
        """按 config.json 的原始字典构建 Config；冷启动与保存后热更新共用同一套校验。

        同时刷新 ``app_runtime.DEBUG_MODE``。不修改传入的字典。
        多模型方案：顶层 AI 字段以 ``active_model_id`` 指向的方案为准（手改 config.json 也一致）。"""
        from .model_profiles import normalize_model_profiles
        data = normalize_model_profiles(data)
        for key, default in (("record_score_threshold", 70), ("score_threshold", 80)):
            try:
                data[key] = float(data.get(key, default))
                if not 0 <= data[key] <= 100:
                    raise ValueError
            except (ValueError, TypeError):
                raise ValueError(f"{key} 必须是 0–100 之间的分数") from None
        skip_record_mode = normalize_skip_record_mode(data.get("skip_record_mode", "off"))
        try:
            answer_api_timeout = float(data.get("answer_api_timeout") or 30)
        except (ValueError, TypeError):
            answer_api_timeout = 30.0
        answer_api_timeout = min(120.0, max(5.0, answer_api_timeout))
        try:
            reading_speed_wpm = int(data.get("reading_speed_wpm", 220))
            typing_speed_cpm = int(data.get("typing_speed_cpm", 180))
        except (ValueError, TypeError):
            raise ValueError("阅读速度和输入速度必须是 30–600 之间的整数") from None
        if not 30 <= reading_speed_wpm <= 600 or not 30 <= typing_speed_cpm <= 600:
            raise ValueError("阅读速度和输入速度必须是 30–600 之间的整数")
        global DEBUG_MODE
        DEBUG_MODE = data.get("debug_mode", False)
        return cls(
            url=data.get("url") or DEFAULT_LOGIN_URL,
            username=(data.get("username") or "").strip(),
            password=data.get("password") or "",
            token_full=data.get("token_full") or "",
            api_key=(data.get("api_key") or "").strip(),
            base_url=(data.get("base_url") or "").strip(),
            model=(data.get("model") or "").strip(),
            temperature=data.get("temperature", 0.3),
            max_tokens=data.get("max_tokens", 32768),
            tts_engine=(data.get("tts_engine") or "auto").strip(),
            tts_voice=(data.get("tts_voice") or "").strip(),
            tts_proxy=(data.get("tts_proxy") or "").strip(),
            screenshot=bool(data.get("screenshot", False)),
            browser=normalize_browser(data.get("browser")),
            record_score_threshold=data["record_score_threshold"],
            score_threshold=data["score_threshold"],
            skip_record_mode=skip_record_mode,
            answer_api_enabled=_as_bool(data.get("answer_api_enabled")),
            answer_api_cache=_as_bool(data.get("answer_api_cache"), True),
            answer_api_open_id=(data.get("answer_api_open_id") or "").strip(),
            answer_api_secret=(data.get("answer_api_secret") or "").strip(),
            answer_api_host=(data.get("answer_api_host") or "").strip(),
            answer_api_timeout=answer_api_timeout,
            study_pacing_enabled=_as_bool(data.get("study_pacing_enabled"), False),
            reading_speed_wpm=reading_speed_wpm,
            typing_speed_cpm=typing_speed_cpm,
        )


def _parse_auth_token(raw: Any) -> Tuple[Optional[str], Optional[str]]:
    parsed = raw if isinstance(raw, dict) else None
    token = "" if parsed is not None else str(raw or "").strip()

    for _ in range(2):
        if parsed is not None or not token:
            break
        try:
            decoded = json.loads(token)
        except (TypeError, ValueError):
            if len(token) >= 2 and token[0] == token[-1] and token[0] in "'\"":
                token = token[1:-1].strip()
                continue
            break
        if isinstance(decoded, str):
            token = decoded.strip()
        else:
            parsed = decoded

    if isinstance(parsed, dict):
        token_info = parsed.get("tokenInfo")
        jwt = parsed.get("jwt") or parsed.get("Authorization")
        if not jwt and isinstance(token_info, dict):
            jwt = token_info.get("jwt")
        if isinstance(jwt, str) and jwt.lower().startswith("bearer "):
            jwt = jwt[7:].strip()
        if not isinstance(jwt, str) or jwt.count(".") != 2:
            return None, None

        legacy_keys = {"rt", "jwt", "rtExpire", "jwtExpire"}
        legacy = json.dumps(parsed, ensure_ascii=False, separators=(",", ":")) \
            if legacy_keys.issubset(parsed) else None
        return legacy, jwt

    if token.lower().startswith("bearer "):
        token = token[7:].strip()
    if token.count(".") == 2 and all(token.split(".")):
        return None, token
    return None, None
