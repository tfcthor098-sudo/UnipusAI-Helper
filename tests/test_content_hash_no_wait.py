"""生成内容标识时不再对说明节点逐个等待（原来每个选择器 5 秒，纯讲解页白等 15 秒）。

- 离线：假 driver，确认不构造 WebDriverWait、按选择器优先级取第一个可见节点、取不到时的回退。
- 设置 UNIPUS_TEST_CHROMEDRIVER 后在无头 Chrome 里用真实页面计时：没有说明节点的讲解页要立即返回。
"""
import hashlib
import os
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import UnipusAI_Helper as m

DIRECTION_SELECTORS = ['.abs-direction', '.layout-direction-container', '.direction-container']


def _md5(text):
    return hashlib.md5(text.encode()).hexdigest()[:16]


class FakeElem:
    def __init__(self, text, shown=True):
        self.text = text
        self.shown = shown

    def is_displayed(self):
        return self.shown


class FakeDriver:
    def __init__(self, nodes=None, body=''):
        self.nodes = nodes or {}
        self.body = body
        self.queries = []

    def find_elements(self, by, selector):
        self.queries.append(selector)
        return list(self.nodes.get(selector, []))

    def find_element(self, by, tag):
        return FakeElem(self.body)


def _page(driver, publish=False, questions=None):
    parser = MagicMock()
    parser.parse_all.return_value = (questions or [], None)
    return SimpleNamespace(driver=driver, parser=parser, _is_publish_page=lambda: publish,
                           _publish_current_url=lambda: 'https://ucloud.unipus.cn/publish/page-1')


class DirectionHashNoWaitTests(unittest.TestCase):
    def setUp(self):
        patcher = patch('unipus_helper.web_helper.WebDriverWait')
        self.wait = patcher.start()
        self.addCleanup(patcher.stop)

    def test_learning_page_without_direction_returns_empty_without_waiting(self):
        driver = FakeDriver(body='Structure analysis ...')
        self.assertEqual(m.AISolver._generate_content_hash_from_direction(_page(driver)), 'empty')
        self.wait.assert_not_called()
        self.assertEqual(driver.queries, DIRECTION_SELECTORS)

    def test_first_visible_direction_by_selector_priority(self):
        driver = FakeDriver({
            '.abs-direction': [FakeElem('hidden old direction', shown=False)],
            '.layout-direction-container': [FakeElem('  Read the passage and answer.  ')],
            '.direction-container': [FakeElem('lower priority')],
        })
        result = m.AISolver._generate_content_hash_from_direction(_page(driver))
        self.assertEqual(result, _md5('Read the passage and answer.'))
        self.wait.assert_not_called()

    def test_visible_node_after_hidden_one_with_same_selector_is_used(self):
        driver = FakeDriver({'.abs-direction': [FakeElem('stale', shown=False), FakeElem('Choose the best answer.')]})
        result = m.AISolver._generate_content_hash_from_direction(_page(driver))
        self.assertEqual(result, _md5('Choose the best answer.'))

    def test_blank_direction_text_returns_empty(self):
        driver = FakeDriver({'.abs-direction': [FakeElem('   ')]})
        self.assertEqual(m.AISolver._generate_content_hash_from_direction(_page(driver)), 'empty')

    def test_publish_page_uses_url_and_skips_dom(self):
        driver = FakeDriver()
        result = m.AISolver._generate_content_hash_from_direction(_page(driver, publish=True))
        self.assertEqual(result, _md5('https://ucloud.unipus.cn/publish/page-1'))
        self.assertEqual(driver.queries, [])


class CurrentPageHashNoWaitTests(unittest.TestCase):
    """「处理当前页面」用的 _generate_content_hash 有同样的三连等，一并改为立即查找。"""

    def setUp(self):
        patcher = patch('unipus_helper.web_helper.WebDriverWait')
        self.wait = patcher.start()
        self.addCleanup(patcher.stop)

    def test_direction_found_without_waiting(self):
        driver = FakeDriver({'.discussion-title': [FakeElem('Discuss the topic')]})
        self.assertEqual(m.AISolver._generate_content_hash(_page(driver)), _md5('Discuss the topic'))
        self.wait.assert_not_called()
        self.assertEqual(driver.queries, ['.abs-direction', '.layout-direction-container', '.discussion-title'])

    def test_no_direction_falls_back_to_questions_without_waiting(self):
        questions = [SimpleNamespace(number=1, text='What is the main idea of the passage?')]
        page = _page(FakeDriver(), questions=questions)
        self.assertEqual(m.AISolver._generate_content_hash(page), _md5('1:What is the main idea of the p'))
        self.wait.assert_not_called()

    def test_no_direction_no_questions_falls_back_to_body(self):
        page = _page(FakeDriver(body='Learning page body'))
        self.assertEqual(m.AISolver._generate_content_hash(page), _md5('Learning page body'))
        self.wait.assert_not_called()


@unittest.skipUnless(os.environ.get('UNIPUS_TEST_CHROMEDRIVER'),
                     'Set UNIPUS_TEST_CHROMEDRIVER to run local Chrome fixtures')
class ContentHashBrowserTests(unittest.TestCase):
    """真实 Chrome 计时：改回 safe_find_element 时没有说明节点的页面要等满 15 秒。"""

    @classmethod
    def setUpClass(cls):
        from selenium import webdriver
        from selenium.webdriver.chrome.service import Service

        profile = Path(cls.enterClassContext(tempfile.TemporaryDirectory(prefix='unipus-content-hash-')))
        options = webdriver.ChromeOptions()
        for arg in ('--headless=new', f'--user-data-dir={profile}', '--window-size=1000,700',
                    '--disable-background-networking', '--no-first-run', '--no-default-browser-check'):
            options.add_argument(arg)
        if os.environ.get('UNIPUS_TEST_CHROME'):
            options.binary_location = os.environ['UNIPUS_TEST_CHROME']
        cls.driver = webdriver.Chrome(
            service=Service(os.environ['UNIPUS_TEST_CHROMEDRIVER']), options=options)
        cls.addClassCleanup(cls.driver.quit)

    def load(self, body):
        self.driver.get('data:text/html;charset=utf-8,<html><body>' + body + '</body></html>')

    def timed(self, method, questions=None):
        start = time.monotonic()
        result = method(_page(self.driver, questions=questions))
        return result, time.monotonic() - start

    def test_learning_page_without_direction_returns_immediately(self):
        self.load('<div class="layout-container"><p>Structure analysis: read the sample essay.</p></div>')
        result, elapsed = self.timed(m.AISolver._generate_content_hash_from_direction)
        self.assertEqual(result, 'empty')
        self.assertLess(elapsed, 3, f'没有说明节点时仍在等待（{elapsed:.1f}s）')

    def test_hidden_first_selector_then_visible_container(self):
        self.load('<div class="abs-direction" style="display:none">old</div>'
                  '<div class="layout-direction-container">Read the passage and answer the questions.</div>')
        result, elapsed = self.timed(m.AISolver._generate_content_hash_from_direction)
        self.assertEqual(result, _md5('Read the passage and answer the questions.'))
        self.assertLess(elapsed, 3)

    def test_current_page_hash_without_direction_falls_back_to_body_immediately(self):
        self.load('<p>Learning page body</p>')
        result, elapsed = self.timed(m.AISolver._generate_content_hash)
        self.assertEqual(result, _md5('Learning page body'))
        self.assertLess(elapsed, 3, f'没有说明节点时仍在等待（{elapsed:.1f}s）')


if __name__ == '__main__':
    unittest.main()
