"""Regression checks without moving real windows or writing ~/.aerospace.toml."""
import json
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
HELPER = Path(os.environ.get("HELPER_UNDER_TEST", str(ROOT / "aerospace-ws.sh")))


INSTALL_FILES = ["aerospace-ws.sh","aerospace-layout.py","aerospace-screens.js","aerospace-render.sh","aerospace.template.toml"]


def fake_tools(root):
    for name in ("aerospace", "osascript"):
        binary = root / name
        shutil.copyfile(ROOT / "tests/fake_aerospace.py", binary)
        binary.chmod(0o755)


def install_sources(home):
    for name in INSTALL_FILES:
        shutil.copyfile(ROOT / name, home / ("." + name))


class WorkspaceTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="aerospace-test-")
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        fake_tools(self.root)
        home = self.root / "home"
        home.mkdir()
        install_sources(home)
        self.state_file = self.root / "server.json"
        self.state_dir = self.root / "state/aerospace"
        self.state_dir.mkdir(parents=True)
        self.origins = self.state_dir / "origins"
        self.env = dict(os.environ, HOME=str(home), PATH=str(self.root) + ":/usr/bin:/bin",
                        XDG_STATE_HOME=str(self.root / "state"), AEROSPACE_TEST_STATE=str(self.state_file))
        for key in ("AEROSPACE_WS_LOCKED", "AEROSPACE_WINDOW_ID", "AEROSPACE_WORKSPACE"):
            self.env.pop(key, None)
        self.state = {"mode": "ext", "focused": "usual-top", "focused_window": "10",
                      "visible": {"1": "usual-top", "2": "nerd-bottom"},
                      "windows": {"10": {"workspace": "usual-top", "monitor": "1"},
                                  "20": {"workspace": "nerd-bottom", "monitor": "2"}}}

    def run_helper(self, *args, success=True):
        self.state_file.write_text(json.dumps(self.state))
        result = subprocess.run(["/bin/bash", str(HELPER), *args], env=self.env,
                                capture_output=True, text=True, timeout=10)
        self.state = json.loads(self.state_file.read_text())
        if success:
            self.assertEqual(result.returncode, 0, result.stderr)
        else:
            self.assertNotEqual(result.returncode, 0, result.stdout)
        return result

    def test_cycle_bottom_from_top_focus(self):
        self.run_helper("cycle", "next", "bottom", "personal", "nerd", "usual")
        self.assertEqual(self.state["focused"], "usual-bottom")

    def test_cycle_previous_wraps_on_target_monitor(self):
        self.state["visible"]["2"] = "personal-bottom"
        self.run_helper("cycle", "prev", "bottom", "personal", "nerd", "usual")
        self.assertEqual(self.state["focused"], "usual-bottom")

    def test_move_keeps_original_window_during_sync(self):
        self.state["visible"]["1"] = self.state["focused"] = "1"
        self.state["windows"]["10"]["workspace"] = "1"
        self.run_helper("move", "personal", "bottom")
        self.assertEqual(self.state["windows"]["10"]["workspace"], "personal-bottom")
        self.assertEqual(self.state["windows"]["20"]["workspace"], "nerd-bottom")

    def test_failed_restore_is_retried(self):
        self.origins.write_text("10 bottom\n")
        self.state["windows"]["10"]["workspace"] = "personal-mac"
        self.state["fail_moves"] = ["10"]
        self.run_helper("sync", success=False)
        self.assertEqual(self.origins.read_text(), "10 bottom\n")
        self.assertTrue((self.state_dir / "transition.json").exists())
        self.state["fail_moves"] = []
        self.run_helper("sync")
        self.assertEqual(self.state["windows"]["10"]["workspace"], "personal-bottom")
        self.assertEqual(self.origins.read_text(), "")

    def test_query_failure_preserves_restore_journal(self):
        self.origins.write_text("10 bottom\n")
        self.state["fail_commands"] = ["list-windows"]
        self.run_helper("sync", success=False)
        self.assertEqual(self.origins.read_text(), "10 bottom\n")

    def test_laptop_collapse_remembers_position_after_role_change(self):
        self.state["mode"] = "mac"
        self.state["visible"] = {"1": "usual-top"}
        self.run_helper("sync")
        self.assertEqual(self.state["windows"]["10"]["workspace"], "usual-mac")
        self.assertEqual(self.state["windows"]["20"]["workspace"], "nerd-mac")
        self.state["windows"]["20"]["workspace"] = "personal-mac"
        self.state["mode"] = "ext"
        self.state["visible"] = {"1": "usual-top", "2": "nerd-bottom"}
        self.state["focused"] = "usual-top"
        self.run_helper("sync")
        self.assertEqual(self.state["windows"]["10"]["workspace"], "usual-top")
        self.assertEqual(self.state["windows"]["20"]["workspace"], "personal-bottom")

    def test_new_mac_window_is_drained_even_without_mode_change(self):
        self.state["windows"]["20"]["workspace"] = "personal-mac"
        self.run_helper("sync")
        self.assertEqual(self.state["windows"]["20"]["workspace"], "personal-bottom")
        self.assertEqual(self.origins.read_text(), "20 mac\n")

    def test_callback_context_does_not_override_global_queries(self):
        self.env["AEROSPACE_WINDOW_ID"] = "20"
        self.run_helper("cycle", "next", "top", "personal", "nerd", "usual")
        self.assertEqual(self.state["focused"], "personal-top")
        self.assertTrue(all(not context for context in self.state["contexts"]))

    def test_invalid_arguments_do_not_move_windows(self):
        self.run_helper("cycle", "wrong", "bottom", "usual", success=False)
        self.assertEqual(self.state.get("calls", []), [])

    def test_rotate_and_use_old_binding_without_losing_windows_or_neighbor(self):
        self.state["mode"] = "horizontal"
        self.run_helper("focus", "personal", "bottom")
        self.assertEqual(self.state["visible"], {"1": "usual-left", "2": "personal-right"})
        self.assertEqual(self.state["windows"]["10"]["workspace"], "usual-left")
        self.assertEqual(self.state["windows"]["20"]["workspace"], "nerd-right")
        self.state["mode"] = "ext"
        self.run_helper("focus", "personal", "right")
        self.assertEqual(self.state["visible"], {"1": "usual-top", "2": "personal-bottom"})
        self.assertEqual(self.state["windows"]["20"]["workspace"], "nerd-bottom")
        reloads = self.state["calls"].count(["reload-config", "--no-gui", "--warnings-as-errors"])
        self.run_helper("sync")
        self.assertEqual(self.state["calls"].count(["reload-config", "--no-gui", "--warnings-as-errors"]), reloads)

    def test_single_external_and_laptop_remember_second_window(self):
        self.state["mode"] = "horizontal"
        self.run_helper("sync")
        self.state.update(mode="one", visible={"1": "usual-left"})
        self.run_helper("sync")
        self.assertEqual(self.state["windows"]["20"]["workspace"], "nerd")
        self.run_helper("focus", "usual", "right")
        self.assertEqual(self.state["focused"], "usual")
        self.state.update(mode="mac", visible={"1": "usual"}, focused="usual")
        self.run_helper("sync")
        self.state["windows"]["20"]["workspace"] = "personal-mac"
        self.state.update(mode="horizontal", visible={"1": "usual-mac", "2": "1"})
        self.run_helper("sync")
        self.assertEqual(self.state["windows"]["20"]["workspace"], "personal-right")

    def test_migration_resumes_across_another_rotation(self):
        self.state["mode"] = "horizontal"
        self.state["fail_moves"] = ["20"]
        self.run_helper("sync", success=False)
        self.assertTrue((self.state_dir / "transition.json").exists())
        self.state["fail_moves"] = []
        self.state["mode"] = "ext"
        self.run_helper("sync")
        self.assertEqual(self.state["windows"]["10"]["workspace"], "usual-top")
        self.assertEqual(self.state["windows"]["20"]["workspace"], "nerd-bottom")
        self.assertFalse((self.state_dir / "transition.json").exists())

    def test_adjacent_moves_to_visible_workspace_of_other_external(self):
        self.state["mode"] = "horizontal"
        self.run_helper("adjacent", "next")
        self.assertEqual(self.state["windows"]["10"]["workspace"], "nerd-right")

    def test_sync_preserves_the_specific_focused_window(self):
        self.state["mode"] = "horizontal"
        self.state["windows"]["11"] = {"workspace": "usual-top", "monitor": "1"}
        self.state["focused_window"] = "11"
        self.run_helper("sync")
        self.assertEqual(self.state["focused_window"], "11")

    def test_move_reported_as_success_but_not_applied_keeps_journal(self):
        self.state.update(mode="horizontal", ignore_moves=["20"])
        self.run_helper("sync", success=False)
        self.assertTrue((self.state_dir / "transition.json").is_file())
        self.state["ignore_moves"] = []
        self.run_helper("sync")
        self.assertEqual(self.state["windows"]["20"]["workspace"], "nerd-right")

    def test_folded_window_can_be_sent_to_builtin_while_external_is_connected(self):
        self.state.update(screens=[(0, 0, False), (2560, 0, True)],
                          visible={"1": "usual", "2": "personal-mac"}, focused="usual")
        self.state["windows"]["10"].update(workspace="usual", monitor="1")
        self.run_helper("sync")
        self.env["AEROSPACE_WINDOW_ID"] = "10"
        self.run_helper("to-monitor", "mac")
        self.run_helper("sync")
        self.assertEqual(self.state["windows"]["10"]["workspace"], "personal-mac")

    def test_restore_visible_bases_when_aerospace_temporarily_shows_numeric_workspaces(self):
        self.state["mode"] = "horizontal"
        self.run_helper("focus", "personal", "right")
        self.state.update(mode="ext", visible={"1": "1", "2": "2"}, focused="1", focused_window=None)
        self.run_helper("sync")
        self.assertEqual(self.state["visible"], {"1": "usual-top", "2": "personal-bottom"})

    def test_closing_lid_moves_mac_windows_to_second_and_reopening_restores_them(self):
        three = [(0, 0, False), (2560, 0, False), (5120, 0, True)]
        self.state.update(screens=three,
                          visible={"1": "usual-left", "2": "nerd-right", "3": "personal-mac"},
                          focused="usual-left", focused_window="10")
        self.state["windows"] = {
            "10": {"workspace": "usual-left", "monitor": "1"},
            "20": {"workspace": "nerd-right", "monitor": "2"},
            "30": {"workspace": "personal-mac", "monitor": "3"},
        }
        self.run_helper("sync")
        # Закрываем крышку MacBook
        self.state.update(screens=[(0, 0, False), (2560, 0, False)],
                          visible={"1": "usual-left", "2": "nerd-right"})
        self.run_helper("sync")
        self.assertEqual(self.state["windows"]["30"]["workspace"], "personal-right")
        self.assertEqual(self.origins.read_text(), "30 mac\n")
        # Повторный sync при закрытой крышке и смена базы на правом экране сохраняют origin=mac
        self.run_helper("sync")
        self.assertEqual(self.origins.read_text(), "30 mac\n")
        self.state["windows"]["30"]["workspace"] = "nerd-right"
        # Открываем крышку MacBook
        self.state.update(screens=three,
                          visible={"1": "usual-left", "2": "nerd-right", "3": "1"})
        self.run_helper("sync")
        self.assertEqual(self.state["windows"]["30"]["workspace"], "nerd-mac")
        self.assertEqual(self.state["windows"]["20"]["workspace"], "nerd-right")
        self.assertEqual(self.state["windows"]["10"]["workspace"], "usual-left")
        self.assertEqual(self.origins.read_text(), "")

    def test_closing_lid_then_rotating_to_vertical_restores_mac_windows(self):
        self.state.update(screens=[(0, 0, False), (2560, 0, False), (5120, 0, True)],
                          visible={"1": "usual-left", "2": "nerd-right", "3": "personal-mac"},
                          focused="usual-left", focused_window="10")
        self.state["windows"]["30"] = {"workspace": "personal-mac", "monitor": "3"}
        self.run_helper("sync")
        # Закрыли крышку на горизонтали
        self.state.update(screens=[(0, 0, False), (2560, 0, False)],
                          visible={"1": "usual-left", "2": "nerd-right"})
        self.run_helper("sync")
        self.assertEqual(self.state["windows"]["30"]["workspace"], "personal-right")
        # Повернули внешние экраны вертикально
        self.state.update(screens=[(0, -1440, False), (0, 0, False)])
        self.run_helper("sync")
        self.assertEqual(self.state["windows"]["30"]["workspace"], "personal-bottom")
        self.assertEqual(self.origins.read_text(), "30 mac\n")
        # Открыли крышку
        self.state.update(screens=[(0, -1440, False), (0, 0, False), (0, 1440, True)],
                          visible={"1": "usual-top", "2": "nerd-bottom", "3": "1"})
        self.run_helper("sync")
        self.assertEqual(self.state["windows"]["30"]["workspace"], "personal-mac")
        self.assertEqual(self.origins.read_text(), "")

    def test_moving_folded_mac_window_to_first_clears_mac_origin(self):
        three = [(0, 0, False), (2560, 0, False), (5120, 0, True)]
        self.state.update(screens=three,
                          visible={"1": "usual-left", "2": "nerd-right", "3": "personal-mac"},
                          focused="usual-left", focused_window="10")
        self.state["windows"]["30"] = {"workspace": "personal-mac", "monitor": "3"}
        self.run_helper("sync")
        self.state.update(screens=[(0, 0, False), (2560, 0, False)],
                          visible={"1": "usual-left", "2": "nerd-right"})
        self.run_helper("sync")
        self.assertEqual(self.state["windows"]["30"]["workspace"], "personal-right")
        # Пользователь явно перенес окно на левый экран
        self.state["windows"]["30"].update(workspace="personal-left", monitor="1")
        self.run_helper("sync")
        self.assertEqual(self.origins.read_text(), "")
        # После открытия крышки окно остается на левом экране
        self.state.update(screens=three,
                          visible={"1": "usual-left", "2": "nerd-right", "3": "1"})
        self.run_helper("sync")
        self.assertEqual(self.state["windows"]["30"]["workspace"], "personal-left")

    def test_focus_move_and_cycle_on_mac_display_with_two_externals(self):
        self.state.update(screens=[(0, 0, False), (2560, 0, False), (5120, 0, True)],
                          visible={"1": "usual-left", "2": "nerd-right", "3": "usual-mac"},
                          focused="usual-left", focused_window="10")
        self.state["windows"] = {
            "10": {"workspace": "usual-left", "monitor": "1"},
            "20": {"workspace": "nerd-right", "monitor": "2"},
        }
        self.run_helper("focus", "personal", "mac")
        self.assertEqual(self.state["focused"], "personal-mac")
        self.assertEqual(self.state["visible"]["3"], "personal-mac")
        self.run_helper("cycle", "next", "mac", "personal", "nerd", "usual")
        self.assertEqual(self.state["focused"], "nerd-mac")
        self.env["AEROSPACE_WINDOW_ID"] = "10"
        self.run_helper("move", "personal", "mac")
        self.assertEqual(self.state["windows"]["10"]["workspace"], "personal-mac")
        self.assertEqual(self.state["visible"]["1"], "usual-left")
        self.assertEqual(self.state["visible"]["2"], "nerd-right")

    def test_adjacent_traverses_three_screens_including_mac_by_geometry(self):
        self.state.update(screens=[(-2560, 0, True), (0, 0, False), (2560, 0, False)],
                          visible={"1": "personal-mac", "2": "usual-left", "3": "nerd-right"},
                          focused="personal-mac", focused_window="10")
        self.state["windows"] = {
            "10": {"workspace": "personal-mac", "monitor": "1"},
            "20": {"workspace": "usual-left", "monitor": "2"},
        }
        self.run_helper("adjacent", "next")
        self.assertEqual(self.state["windows"]["10"]["workspace"], "usual-left")
        self.state["focused_window"] = "10"
        self.run_helper("adjacent", "next")
        self.assertEqual(self.state["windows"]["10"]["workspace"], "nerd-right")
        # На правом краю окно остается на месте
        self.state["focused_window"] = "10"
        self.run_helper("adjacent", "next")
        self.assertEqual(self.state["windows"]["10"]["workspace"], "nerd-right")
        self.state["focused_window"] = "10"
        self.run_helper("adjacent", "prev")
        self.assertEqual(self.state["windows"]["10"]["workspace"], "usual-left")
        self.state["focused_window"] = "10"
        self.run_helper("adjacent", "prev")
        self.assertEqual(self.state["windows"]["10"]["workspace"], "personal-mac")
        # На левом краю окно остается на месте
        self.state["focused_window"] = "10"
        self.run_helper("adjacent", "prev")
        self.assertEqual(self.state["windows"]["10"]["workspace"], "personal-mac")

    def test_adjacent_between_single_external_and_mac_follows_direction(self):
        self.state.update(screens=[(0, 0, False), (2560, 0, True)],
                          visible={"1": "usual", "2": "personal-mac"},
                          focused="usual", focused_window="10")
        self.state["windows"] = {"10": {"workspace": "usual", "monitor": "1"}}
        # На левом краю prev оставляет на месте
        self.run_helper("adjacent", "prev")
        self.assertEqual(self.state["windows"]["10"]["workspace"], "usual")
        # next переносит на mac справа
        self.run_helper("adjacent", "next")
        self.assertEqual(self.state["windows"]["10"]["workspace"], "personal-mac")
        # На правом краю next оставляет на месте
        self.state["focused_window"] = "10"
        self.run_helper("adjacent", "next")
        self.assertEqual(self.state["windows"]["10"]["workspace"], "personal-mac")
        # prev возвращает на single слева
        self.state["focused_window"] = "10"
        self.run_helper("adjacent", "prev")
        self.assertEqual(self.state["windows"]["10"]["workspace"], "usual")

    def test_focus_monitor_switches_to_visible_workspace_of_target_screen(self):
        self.state.update(screens=[(0, 0, False), (2560, 0, False), (5120, 0, True)],
                          visible={"1": "usual-left", "2": "nerd-right", "3": "personal-mac"},
                          focused="usual-left", focused_window="10")
        self.state["windows"] = {"10": {"workspace": "usual-left", "monitor": "1"}}
        self.run_helper("focus-monitor", "mac")
        self.assertEqual(self.state["focused"], "personal-mac")
        self.run_helper("focus-monitor", "right")
        self.assertEqual(self.state["focused"], "nerd-right")
        self.run_helper("focus-monitor", "left")
        self.assertEqual(self.state["focused"], "usual-left")
        # При закрытой крышке focus-monitor mac возвращает ошибку
        self.state.update(screens=[(0, 0, False), (2560, 0, False)],
                          visible={"1": "usual-left", "2": "nerd-right"})
        self.run_helper("focus-monitor", "mac", success=False)

    def test_focus_and_move_on_current_monitor(self):
        self.state.update(screens=[(0, 0, False), (2560, 0, False), (5120, 0, True)],
                          visible={"1": "usual-left", "2": "nerd-right", "3": "personal-mac"},
                          focused="nerd-right", focused_window="20")
        self.state["windows"] = {
            "10": {"workspace": "usual-left", "monitor": "1"},
            "20": {"workspace": "nerd-right", "monitor": "2"},
            "30": {"workspace": "personal-mac", "monitor": "3"},
        }
        # focus на активном правом мониторе
        self.run_helper("focus", "personal", "current")
        self.assertEqual(self.state["focused"], "personal-right")
        self.assertEqual(self.state["visible"]["1"], "usual-left")
        self.assertEqual(self.state["visible"]["3"], "personal-mac")
        # move окна на его текущем мониторе (mac)
        self.env["AEROSPACE_WINDOW_ID"] = "30"
        self.run_helper("move", "nerd", "current")
        self.assertEqual(self.state["windows"]["30"]["workspace"], "nerd-mac")
        self.env.pop("AEROSPACE_WINDOW_ID", None)
        # focus на MacBook после переключения монитора
        self.run_helper("focus-monitor", "mac")
        self.run_helper("focus", "usual", "current")
        self.assertEqual(self.state["focused"], "usual-mac")


class RenderTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="aerospace-render-")
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        for name in ("aerospace-render.sh", "aerospace.template.toml"):
            shutil.copyfile(ROOT / name, self.root / name)
        self.output = self.root / "config with spaces & #.toml"

    def render(self):
        return subprocess.run(["/bin/bash", str(self.root / "aerospace-render.sh"), "--output", str(self.output)],
                              capture_output=True, text=True, timeout=10)

    def test_preview_needs_no_installed_helpers(self):
        result = self.render()
        self.assertEqual(result.returncode, 0, result.stderr)
        content = self.output.read_text()
        self.assertIn('config-version = 2', content)
        self.assertIn('"personal-top"', content)
        self.assertIn('"personal-bottom"', content)
        self.assertIn('"personal-mac"', content)
        self.assertIn('"personal-bottom"', content)
        self.assertIn('persistent-workspaces = ["personal-top", "nerd-top", "usual-top", '
                      '"personal-bottom", "nerd-bottom", "usual-bottom", '
                      '"personal-mac", "nerd-mac", "usual-mac"]', content)
        self.assertIn('"$HOME/.aerospace-ws.sh"', content)
        self.assertIn('ctrl-p = \'exec-and-forget /bin/bash "$HOME/.aerospace-ws.sh" focus personal current\'', content)
        self.assertIn('ctrl-shift-p = \'exec-and-forget /bin/bash "$HOME/.aerospace-ws.sh" move personal current\'', content)
        self.assertIn('ctrl-1 = \'exec-and-forget /bin/bash "$HOME/.aerospace-ws.sh" focus-monitor mac\'', content)
        self.assertIn('ctrl-shift-1 = \'exec-and-forget /bin/bash "$HOME/.aerospace-ws.sh" to-monitor mac\'', content)
        self.assertIn('ctrl-2 = \'exec-and-forget /bin/bash "$HOME/.aerospace-ws.sh" focus-monitor top\'', content)
        self.assertIn('ctrl-shift-3 = \'exec-and-forget /bin/bash "$HOME/.aerospace-ws.sh" to-monitor bottom\'', content)
        self.assertNotIn('__WS_', content)

    def test_preview_mac_only_keeps_mac_workspaces_persistent(self):
        result = subprocess.run(["/bin/bash", str(self.root / "aerospace-render.sh"),
                                 "--output", str(self.output), "--layout", "mac=1"],
                                capture_output=True, text=True, timeout=10)
        self.assertEqual(result.returncode, 0, result.stderr)
        content = self.output.read_text()
        self.assertIn('persistent-workspaces = ["personal-mac", "nerd-mac", "usual-mac"]', content)
        self.assertIn('"usual-mac" = 1', content)

    def test_install_reloads_and_keeps_backup(self):
        home = self.root / "home with spaces"
        home.mkdir()
        install_sources(home)
        target = home / ".aerospace.toml"
        target.write_text("previous config\n")
        fake_tools(self.root)
        state = self.root / "aerospace.json"
        state.write_text(json.dumps({"mode": "horizontal", "visible": {"1": "usual-top", "2": "usual-bottom"},
                                     "focused": "usual-top", "windows": {}}))
        env = dict(os.environ, HOME=str(home), PATH=str(self.root) + ":/usr/bin:/bin",
                   XDG_STATE_HOME=str(home / ".state"), AEROSPACE_TEST_STATE=str(state))
        result = subprocess.run(["/bin/bash", str(home / ".aerospace-render.sh")],
                                env=env, capture_output=True, text=True, timeout=10)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn(["reload-config", "--no-gui", "--warnings-as-errors"], json.loads(state.read_text())["calls"])
        self.assertIn('"personal-left"', target.read_text())
        backups = list(home.glob(".aerospace.toml.backup.*"))
        self.assertEqual(len(backups), 1)
        self.assertEqual(backups[0].read_text(), "previous config\n")
        self.assertEqual(list(home.glob(".aerospace.toml.tmp.*")), [])

    def test_unknown_placeholder_does_not_replace_output(self):
        self.output.write_text("existing config\n")
        template = self.root / "aerospace.template.toml"
        template.write_text(template.read_text() + '\n# __WS_UNKNOWN__\n')
        result = self.render()
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(self.output.read_text(), "existing config\n")
        self.assertEqual(list(self.root.glob('*.tmp.*')), [])

    def test_duplicate_names_do_not_replace_output(self):
        self.output.write_text("existing config\n")
        script = self.root / "aerospace-render.sh"
        script.write_text(script.read_text().replace('WS_USUAL="usual"', 'WS_USUAL="personal"'))
        self.assertNotEqual(self.render().returncode, 0)
        self.assertEqual(self.output.read_text(), "existing config\n")


if __name__ == "__main__":
    unittest.main()
