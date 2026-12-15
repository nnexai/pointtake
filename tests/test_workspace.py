import unittest
from unittest.mock import patch

import workspace


class WorkspaceTests(unittest.TestCase):
    def setUp(self):
        self.marker = "a" * 32
        self.app = dict(id=14, title="Pointtake " + self.marker, is_focused=True,
                        app_id="chrome-127.0.0.1__-Default", workspace_id=8,
                        layout={"pos_in_scrolling_layout": [1, 1]})
        self.other = dict(self.app, id=15, title="Sample", is_focused=False,
                          layout={"pos_in_scrolling_layout": [2, 1]})
        self.windows = [self.app, self.other]
        self.free = dict(id=23, output="A", name=None, is_active=False,
                         active_window_id=None, is_focused=False)
        self.spaces = [dict(self.free, id=8, is_focused=True, is_active=True),
                       dict(self.free, id=9, output="B"), self.free]
        self.focus = self.app
        self.actions = []

    def request(self, query):
        if isinstance(query, dict):
            self.actions.append(query)
            self.windows = [self.other, dict(self.app, workspace_id=23)]
            return "Handled"
        return {"Windows": self.windows, "Workspaces": self.spaces,
                "FocusedWindow": self.focus}[query]

    def test_exact_ids_without_following(self):
        self.assertEqual(workspace.move(self.request, self.marker, "127.0.0.1:1234"), "")
        self.assertEqual(self.actions, [{"Action": {"MoveWindowToWorkspace": {
            "window_id": 14, "reference": {"Id": 23}, "focus": False}}}])

    def refused(self):
        self.assertTrue(workspace.move(self.request, self.marker, "127.0.0.1:1234"))
        self.assertEqual(self.actions, [])

    def test_browser_missing_id_lost_focus_and_wrong_title(self):
        for change in (dict(app_id="google-chrome"), dict(id=None), dict(is_focused=False),
                       dict(title="Pointtake")):
            with patch.dict(self.app, change), patch("workspace.time.sleep"):
                self.refused()
        self.focus = self.other
        self.refused()
        self.windows.append(dict(self.app, id=99))
        self.refused()

    def test_reserved_busy_or_unsafe_workspace(self):
        for change in (dict(name="work"), dict(is_active=True), dict(active_window_id=22)):
            with patch.dict(self.free, change):
                self.refused()
        self.windows.append(dict(self.other, workspace_id=23, id=22))
        self.refused()
        self.windows.pop()
        self.other["layout"] = self.app["layout"]
        self.refused()
        self.windows.pop()
        self.refused()

    def test_chrome_sharing_indicator_can_hold_focus_but_never_moves(self):
        self.app.update(pid=77, is_focused=False)
        indicator = dict(self.app, id=22, app_id="", is_floating=True, is_focused=True,
                         title="http://127.0.0.1:1234 is sharing a window.")
        self.focus = indicator
        self.windows.append(indicator)
        for change in (dict(pid=99), dict(app_id="other"), dict(is_floating=False),
                       dict(workspace_id=9), dict(title="http://127.0.0.1:12345 is sharing")):
            with patch.dict(indicator, change):
                self.refused()
        self.focus = self.other
        self.refused()
        self.focus = indicator
        self.assertEqual(workspace.move(self.request, self.marker, "127.0.0.1:1234"), "")
        self.assertEqual(self.actions, [{"Action": {"MoveWindowToWorkspace": {
            "window_id": 14, "reference": {"Id": 23}, "focus": False}}}])

    def test_unsupported(self):
        with patch.dict("os.environ", {}, clear=True):
            self.assertFalse(workspace.supported())
        self.assertFalse(workspace.compatible(lambda _: "25.11"))
        self.assertTrue(workspace.compatible(lambda _: "26.04"))
