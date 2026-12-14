import hashlib, json, logging, os, sys, random, re, tempfile, threading, time, base64
try:
    import winsound
except ImportError:
    class _MockWinsound:
        @staticmethod
        def MessageBeep(*args, **kwargs):
            try:
                print('\a', end='', flush=True)
            except Exception:
                pass
    winsound = _MockWinsound()
import contextlib
import shutil
import subprocess
import urllib.request
import queue
import weakref
from abc import ABC, abstractmethod
from dataclasses import dataclass, field, replace as dataclass_replace
from datetime import datetime
from enum import Enum, auto
from glob import glob
from logging.handlers import RotatingFileHandler
from typing import List, Optional, Dict, Any, Tuple, Callable
from urllib.parse import parse_qs, quote, unquote, urlsplit

from unipus_helper.paths import PROJECT_ROOT, app_data_dir
from unipus_helper.question_progress import QuestionProgress
from unipus_helper import window_guard

from unipus_helper import app_runtime, sso_scripts
from unipus_helper.app_runtime import (  # noqa: F401  拆分第 1 步：公共运行时已移到 app_runtime
    BASE_DIR, _FROZEN_NULL_STREAMS, _SELENIUM_ENV_LOCK, _prepare_frozen_stdio, _selenium_offline_env,
    _writable_data_dir, ensure_writable_temp_dir,
)


# 必须先确保临时目录可写，再导入 whisper/torch：
# 系统 temp 不可写时 torch 的 DLL 初始化会直接抛出 WinError 1114。
ensure_writable_temp_dir()

from unipus_helper.true_false import normalize_true_false as _normalize_tf_answer
from unipus_helper.answer_api import OfficialAnswerProvider
from unipus_helper.audio_recognizer import AudioTranscriber
from unipus_helper.browser import DEFAULT_BROWSER, driver_api, get_spec, normalize_browser, quit_driver
from unipus_helper.environment_checker import EnvironmentChecker
from unipus_helper.course_catalog import describe_directory_page_state, select_course_unit
from unipus_helper.record_skip import (normalize_skip_record_mode,
                                       should_skip_publish_group_fast,
                                       should_skip_record_question)
from unipus_helper.study_pacing import estimate_reading_seconds
from unipus_helper.task_grading import confirm_task_score
from unipus_helper.transcript_fill import build_evidence_prompt, requires_media, verify_evidence_response
from openai import OpenAI
from selenium.common.exceptions import (InvalidSessionIdException, JavascriptException, NoSuchDriverException,
                                        NoSuchElementException, NoSuchWindowException,
                                        TimeoutException, StaleElementReferenceException,
                                        SessionNotCreatedException, UnexpectedAlertPresentException,
                                        WebDriverException)
from selenium.webdriver.common.action_chains import ActionChains
from selenium.webdriver.common.by import By
from selenium.webdriver.common.keys import Keys
from selenium.webdriver.support import expected_conditions as EC
from selenium.webdriver.support.ui import WebDriverWait

# DEBUG_MODE 只是导入时的快照；Config.from_json 改的是 app_runtime.DEBUG_MODE，代码里要读后者。
from unipus_helper.app_runtime import (  # noqa: F401
    APP_VERSION, DEBUG_MODE, DEFAULT_LOGIN_URL, UCLOUD_HOME_URL, Config, _as_bool, _parse_auth_token,
    gui_log_queue, logger, setup_logging,
)


from unipus_helper.question_models import QuestionType, Option, Question  # noqa: F401


from unipus_helper.text_rules import (  # noqa: F401
    CJK_HINT_PATTERN, CJK_CHAR_PATTERN, EXPRESSION_BANK_PATTERN, EXPRESSION_FORM_PATTERN,
    EXPRESSION_ONCE_PATTERN, EXPRESSION_BANK_HINTS, is_expression_bank_question,
)

from unipus_helper.page_scripts import (  # noqa: F401
    CLOZE_DROPDOWN_PLACEHOLDER, DROPDOWN_TRIGGER_SELECTOR, DROPDOWN_TRIGGER_JS,
    find_dropdown_triggers, has_visible_dropdown, VISIBLE_DROPDOWN_MENU_SELECTOR,
    DROPDOWN_OPTION_SELECTOR, DROPDOWN_OPEN_WAIT_SECONDS, DROPDOWN_POLL_SECONDS,
    VISIBLE_DROPDOWN_MENUS_JS, NEAREST_DROPDOWN_MENU_JS, DISMISS_DROPDOWN_JS, DISPATCH_CLICK_JS,
    DISPATCH_HOVER_JS, _find_visible_dropdown_menus, _dismiss_open_dropdowns, _wait_new_dropdown_menu,
    _open_dropdown_for_trigger, _normalize_option_text, _visible_dropdown_options,
    _dropdown_option_label, _resolve_dropdown_trigger,
)


from unipus_helper.text_rules import (  # noqa: F401
    PREFIX_STOPWORDS, looks_like_given_prefix, extract_cjk_hints, blank_cjk_hints,
    PARTIAL_TRANSLATION_BLANK_PATTERN, PARTIAL_TRANSLATION_DIRECTION_PATTERN,
    _PARTIAL_WORD_PATTERN, _SENTENCE_END_CHARS, partial_translation_blanks, _find_word_sequence,
    trim_partial_translation_answer,
)
from unipus_helper.text_rules import link_label  # noqa: F401


from unipus_helper.vocabulary import _normalize_vocab_key, VocabularyStore, _similarity  # noqa: F401


from unipus_helper.web_helper import Selectors, WebDriverHelper  # noqa: F401


from unipus_helper.ai_client import OpenAICompatibleClient  # noqa: F401


from unipus_helper.parser_base import QuestionParserStrategy  # noqa: F401


from unipus_helper.question_parser import QuestionParser  # noqa: F401


from unipus_helper.parser_strategies import (  # noqa: F401
    RolePlayStrategy, DiscussionBoardStrategy, SelfCheckStrategy, SortingStrategy,
)


from unipus_helper.page_scripts import (  # noqa: F401
    _SELECTED_NEGATED_CLASS_RE, _SELECTED_STRICT_CLASS_RE, _SELECTED_ACTIVE_CLASS_RE,
    _SELECTED_SELE_TOKEN_RE, _SELECTED_SELECT_TOKEN_RE, _SELECT_WIDGET_CLASS_RE,
    _is_selected_css_classes, _is_element_visible,
)


from unipus_helper.parser_strategies import (  # noqa: F401
    VocabularyTestStrategy, BankedClozeStrategy, StandardChoiceStrategy, MyVoiceTextStrategy,
)


from unipus_helper.page_scripts import (  # noqa: F401
    VOCAB_READ_ALOUD_SELECTOR, VOCAB_CARD_JS, VOCAB_NEXT_JS, RECORD_BUTTON_SELECTOR,
    RECORD_BUTTON_FALLBACKS, record_button_selectors, SKIP_ASR_TITLE_KEYWORDS,
    ANSWER_WIDGET_SELECTORS, find_record_buttons, VOCAB_PAIRS_JS,
)

from unipus_helper.page_scripts import BACKGROUND_GUARD_JS, RECORD_MIC_BOOTSTRAP_JS  # noqa: F401

from unipus_helper.page_scripts import (  # noqa: F401
    RECORD_MIC_JS, RECORD_ITEMS_JS, RECORD_ROW_STATE_JS, ORAL_ALOUD_STATE_JS, RECORD_STATE_JS,
)


from unipus_helper.tts import TTSEngine, SAPI_TTS_SCRIPT  # noqa: F401


from unipus_helper.parser_strategies import (  # noqa: F401
    VocabularyReadAloudStrategy, OralAloudStrategy, RecordStrategy, VideoDubStrategy,
    TextInputStrategy, ListeningFillInStrategy, FillInStrategy, AudioStrategy, VideoStrategy,
    VocabularyFlashcardStrategy, DropdownSelectStrategy, ParagraphMatchingStrategy,
    MatchingStrategy, ChecklistStrategy, GenericReplyStrategy,
)


from unipus_helper.prompt_builder import PromptBuilder  # noqa: F401


from unipus_helper.text_rules import (  # noqa: F401
    REDO_LABELS, _COMPACT_REDO_LABELS, REDO_RESTRICTION_PHRASES, _is_redo_label,
)


from unipus_helper.answer_executor import mark_whole_text_answer, AnswerExecutor  # noqa: F401


from unipus_helper.publish.frame import (  # noqa: F401
    PublishPlayer, _PUBLISH_IFRAME_DEPTHS, _PUBLISH_IFRAME_DEPTH_FALLBACK,
    _get_publish_iframe_depth, _set_publish_iframe_depth, PublishFrameContext, PublishTaskScope,
)


from unipus_helper.publish.parser import PublishQuestionParser  # noqa: F401


from unipus_helper.publish.executor import PublishAnswerExecutor  # noqa: F401


from unipus_helper.content_handlers import (  # noqa: F401
    ContentHandler, DiscussionBoardHandler, AudioHandler, SelfCheckHandler, VideoHandler,
    FlashcardHandler,
)


from unipus_helper.page_scripts import PAGE_SCORE_JS  # noqa: F401


from unipus_helper.answer_prefetch import AnswerPrefetch  # noqa: F401


from unipus_helper.page_waits import (  # noqa: F401
    _format_webdriver_error, _SsoRedirectError, _wait_for_unit_container,
    _dismiss_known_info_overlays, _install_submit_network_hook, _read_submit_network_state,
    _read_submit_progress_toast, _describe_submit_timeout_state,
)


# 拆分第 4 步：AISolver 已按职责拆成 mixin，见 unipus_helper/solver/
from unipus_helper.solver import AISolver  # noqa: F401


from unipus_helper.ucampus_bot import PopupWatcher, UCampusBot  # noqa: F401

# 主模块的 globals() 交给 GUI / WorkbenchController（见 UCampusBot.app_globals 的注释）。
UCampusBot.app_globals = globals()

def start_application(on_ui_ready=None, single_instance_handle=None):
    from unipus_helper.single_instance import acquire_single_instance, release_single_instance
    owns_instance_handle = single_instance_handle is None
    instance_handle = single_instance_handle or acquire_single_instance()
    if instance_handle is None:
        print("程序已在运行，忽略重复启动")
        return 2
    print('*' * 25 + "Unipus-Helper" + '*' * 25)

    ensure_writable_temp_dir()

    if '--smoke-test' in sys.argv and getattr(sys, "frozen", False):
        from scripts.smoke_test_frozen import run_frozen_smoke_test
        return run_frozen_smoke_test()

    skip_check = '--skip-check' in sys.argv

    if not skip_check:
        print("\n 提示：")
        print("   - 首次运行需要检查环境")
        print("   - 语音识别需要 FFmpeg（约130MB，可自动安装）")
        print("   - 如检查通过但无法启动，使用 --skip-check 跳过")

    logger = setup_logging()

    bot = None
    exit_code = 0
    try:
        if not os.path.exists(os.path.join(BASE_DIR, 'config.json')):
            from unipus_helper.native_ui import setup_first_run
            qt_app, configured = setup_first_run()
            if not configured:
                sys.exit(0)
        bot = UCampusBot(os.path.join(BASE_DIR, 'config.json'), skip_check=skip_check)
        bot.start(on_ui_ready=on_ui_ready)
    except KeyboardInterrupt:
        print("\n 正在关闭工作台与课程浏览器...")
    except Exception as e:
        error_msg = str(e)
        print(f"\n 程序运行失败: {error_msg[:100]}")
        logger.error(f"程序异常: {error_msg}", exc_info=True)
        if getattr(sys, "frozen", False):
            import ctypes
            ctypes.windll.user32.MessageBoxW(
                None,
                f"程序启动失败。\n\n{error_msg[:1000]}\n\n详细信息已写入程序目录的 logs 文件夹。",
                "UnipusAI-Helper 启动失败",
                0x00000010,
            )
        exit_code = 1
    finally:
        if bot:
            bot.request_shutdown()
            gui = getattr(bot, 'gui', None)
            if gui and hasattr(gui, 'close'):
                gui.close()
            elif bot.driver:
                try:
                    quit_driver(bot.driver)
                except Exception:
                    pass
        if owns_instance_handle:
            release_single_instance(instance_handle)
    return exit_code


if __name__ == '__main__':
    sys.exit(start_application())





