import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from unipus_helper import window_guard as G

ON_SCREEN = (50, 10, 1650, 1010)


class FakeUser32:
    def __init__(self, foreground, iconic):
        self.foreground = foreground
        self.iconic = dict(iconic)
        self.SetForegroundWindow = Mock(return_value=True)

    def GetForegroundWindow(self):
        return self.foreground

    def IsIconic(self, hwnd):
        return self.iconic.get(hwnd, False)

    def IsWindow(self, hwnd):
        return True


class KeepInBackgroundTests(unittest.TestCase):
    def _run(self, user32, windows_before, windows_after=None, operation=None):
        placements = []
        restored = []
        windows = [list(windows_before)]

        def set_placement(hwnd, show_cmd, rect):
            placements.append((hwnd, show_cmd, rect))
            return True

        with patch.object(G, '_api', return_value=SimpleNamespace(user32=user32)), \
                patch.object(G, '_browser_pid', return_value=123), \
                patch.object(G, '_browser_windows', side_effect=lambda pid: list(windows[0])), \
                patch.object(G, '_placement',
                             return_value=SimpleNamespace(rcNormalPosition=SimpleNamespace(
                                 left=ON_SCREEN[0], top=ON_SCREEN[1], right=ON_SCREEN[2], bottom=ON_SCREEN[3]))), \
                patch.object(G, '_set_placement', side_effect=set_placement), \
                patch.object(G, '_make_transparent', return_value=0x100) as transparent, \
                patch.object(G, '_restore_style', side_effect=lambda h, s: restored.append((h, s))):
            with G.keep_in_background(object()) as guard:
                if operation:
                    operation(user32)
                if windows_after is not None:
                    windows[0] = list(windows_after)
        return guard, placements, transparent, restored

    def test_does_nothing_while_user_is_looking_at_browser(self):
        user32 = FakeUser32(foreground=1, iconic={1: False})
        guard, placements, transparent, restored = self._run(user32, [1])
        self.assertFalse(guard.active)
        self.assertEqual(placements, [])
        transparent.assert_not_called()

    def test_activation_is_hidden_and_window_reminimized(self):
        user32 = FakeUser32(foreground=99, iconic={1: True})

        def activate(u):  # chromedriver 切换标签页时 Chrome 还原并激活窗口
            u.iconic[1] = False
            u.foreground = 1

        guard, placements, transparent, restored = self._run(user32, [1], operation=activate)
        self.assertTrue(guard.active)
        hwnd, show_cmd, rect = placements[0]
        self.assertEqual((hwnd, show_cmd), (1, G.SW_SHOWMINNOACTIVE))
        self.assertTrue(G._is_off_screen(rect))
        transparent.assert_called_once_with(1)
        self.assertEqual(placements[-1], (1, G.SW_MINIMIZE, ON_SCREEN))
        self.assertEqual(restored, [(1, 0x100)])
        user32.SetForegroundWindow.assert_called_once_with(99)

    def test_untouched_window_only_gets_its_position_back(self):
        user32 = FakeUser32(foreground=99, iconic={1: True})
        guard, placements, transparent, restored = self._run(user32, [1])
        self.assertEqual(placements[-1], (1, G.SW_SHOWMINNOACTIVE, ON_SCREEN))
        self.assertEqual(restored, [(1, 0x100)])
        user32.SetForegroundWindow.assert_not_called()

    def test_minimized_browser_still_foreground_is_not_treated_as_watching(self):
        user32 = FakeUser32(foreground=1, iconic={1: True})
        guard, placements, transparent, restored = self._run(user32, [1])
        self.assertTrue(guard.active)
        transparent.assert_called_once_with(1)

    def test_new_popup_window_is_minimized_too(self):
        user32 = FakeUser32(foreground=99, iconic={1: True, 2: False})
        guard, placements, transparent, restored = self._run(user32, [1], windows_after=[1, 2])
        self.assertIn((2, G.SW_MINIMIZE, ON_SCREEN), placements)

    def test_no_op_without_windows_api(self):
        driver = Mock()
        with patch.object(G, '_api', return_value=None):
            G.switch_to_window(driver, 'h1')
            G.new_tab(driver)
        driver.switch_to.window.assert_called_once_with('h1')
        driver.switch_to.new_window.assert_called_once_with('tab')


class AllowCaptureTests(unittest.TestCase):
    def _run(self, user32, windows, rect=ON_SCREEN, operation=None):
        calls = []

        def set_placement(hwnd, show_cmd, target):
            calls.append(('placement', hwnd, show_cmd, target))
            return True

        def transparent(hwnd, click_through=False):
            calls.append(('transparent', hwnd, click_through))
            return 0x100

        with patch.object(G, '_api', return_value=SimpleNamespace(user32=user32)), \
                patch.object(G, '_browser_pid', return_value=123), \
                patch.object(G, '_browser_windows', return_value=list(windows)), \
                patch.object(G, '_placement',
                             return_value=SimpleNamespace(rcNormalPosition=SimpleNamespace(
                                 left=rect[0], top=rect[1], right=rect[2], bottom=rect[3]))), \
                patch.object(G, '_set_placement', side_effect=set_placement), \
                patch.object(G, '_make_transparent', side_effect=transparent), \
                patch.object(G, '_send_to_bottom', side_effect=lambda h: calls.append(('bottom', h))), \
                patch.object(G, '_restore_style', side_effect=lambda h, s: calls.append(('restore', h, s))), \
                patch.object(G, '_work_area', return_value=(0, 0, 1920, 1040)), \
                patch.object(G.time, 'sleep'):
            with G.allow_capture(object()) as guard:
                calls.append(('capture',))
                if operation:
                    operation(user32)
        return guard, calls

    def test_does_nothing_when_window_is_not_minimized(self):
        for foreground in (1, 99):
            user32 = FakeUser32(foreground=foreground, iconic={1: False})
            guard, calls = self._run(user32, [1])
            self.assertFalse(guard.active)
            self.assertEqual(calls, [('capture',)])
            user32.SetForegroundWindow.assert_not_called()

    def test_minimized_window_is_hidden_restored_for_capture_and_reminimized(self):
        user32 = FakeUser32(foreground=99, iconic={1: True})
        guard, calls = self._run(user32, [1])
        self.assertTrue(guard.active)
        self.assertEqual(calls, [
            ('transparent', 1, True),
            ('placement', 1, G.SW_SHOWNOACTIVATE, ON_SCREEN),
            ('bottom', 1),
            ('capture',),
            ('placement', 1, G.SW_SHOWMINNOACTIVE, ON_SCREEN),
            ('restore', 1, 0x100),
        ])
        user32.SetForegroundWindow.assert_not_called()

    def test_off_screen_restore_position_is_moved_on_screen(self):
        user32 = FakeUser32(foreground=99, iconic={1: True})
        guard, calls = self._run(user32, [1], rect=G._offscreen(ON_SCREEN))
        restore = [c for c in calls if c[0] == 'placement' and c[2] == G.SW_SHOWNOACTIVATE][0]
        self.assertFalse(G._is_off_screen(restore[3]))

    def test_window_activated_during_capture_gives_focus_back(self):
        user32 = FakeUser32(foreground=99, iconic={1: True})

        def activate(u):
            u.foreground = 1

        guard, calls = self._run(user32, [1], operation=activate)
        self.assertIn(('placement', 1, G.SW_MINIMIZE, ON_SCREEN), calls)
        user32.SetForegroundWindow.assert_called_once_with(99)

    def test_no_op_without_windows_api(self):
        with patch.object(G, '_api', return_value=None), patch.object(G, '_browser_windows') as windows:
            with G.allow_capture(object()) as guard:
                pass
        self.assertFalse(guard.active)
        windows.assert_not_called()

    def test_click_through_style_adds_transparent_flag(self):
        user32 = Mock()
        user32.GetWindowLongPtrW.return_value = 0x10
        with patch.object(G, '_api', return_value=SimpleNamespace(user32=user32)):
            original = G._make_transparent(5, click_through=True)
            G._make_transparent(6)
        self.assertEqual(original, 0x10)
        self.assertEqual(user32.SetWindowLongPtrW.call_args_list[0].args,
                         (5, G.GWL_EXSTYLE, 0x10 | G.WS_EX_LAYERED | G.WS_EX_TRANSPARENT))
        self.assertEqual(user32.SetWindowLongPtrW.call_args_list[1].args,
                         (6, G.GWL_EXSTYLE, 0x10 | G.WS_EX_LAYERED))


class GeometryTests(unittest.TestCase):
    def test_offscreen_keeps_size(self):
        rect = G._offscreen(ON_SCREEN)
        self.assertEqual((rect[2] - rect[0], rect[3] - rect[1]), (1600, 1000))
        self.assertTrue(G._is_off_screen(rect))
        self.assertFalse(G._is_off_screen(ON_SCREEN))

    def test_on_screen_rect_fits_work_area(self):
        with patch.object(G, '_work_area', return_value=(0, 0, 1280, 720)):
            rect = G._on_screen_rect((1600, 1000))
        self.assertEqual(rect, (0, 0, 1280, 720))


if __name__ == '__main__':
    unittest.main()
