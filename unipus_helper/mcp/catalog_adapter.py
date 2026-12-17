"""无 GUI 复用 ``CourseCatalogMixin.scan_tasks()``：按 WorkbenchController.__init__ 实际提供的属性注入。

course_catalog.py 以后新增 ``self.xxx`` 依赖时，tests/test_mcp_session_and_jobs.py 里的 mock 扫描会先失败。
"""
import threading

from selenium.common.exceptions import NoSuchElementException
from selenium.webdriver.common.by import By
from selenium.webdriver.support import expected_conditions as EC
from selenium.webdriver.support.ui import WebDriverWait

from unipus_helper.app_runtime import gui_log_queue, logger
from unipus_helper.course_catalog import CourseCatalogMixin
from unipus_helper.web_helper import WebDriverHelper


class McpCatalogAdapter(CourseCatalogMixin):
    By = By
    EC = EC
    WebDriverWait = WebDriverWait
    NoSuchElementException = NoSuchElementException
    WebDriverHelper = WebDriverHelper

    def __init__(self, driver, solver, stop_event: threading.Event = None, log_queue=None):
        self.driver = driver
        self.solver = solver
        self.logger = logger
        self.gui_log_queue = log_queue if log_queue is not None else gui_log_queue
        self._stop_requested = stop_event if stop_event is not None else threading.Event()
