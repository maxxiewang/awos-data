import unittest
from unittest.mock import Mock, call, patch

from collector import lid


ON = ("eDP-1 connected primary 1366x768+0+0 (normal)\n"
      "   1366x768      60.06*+\nHDMI-1 disconnected")
OFF = "eDP-1 connected (normal)"
RESTORE = ("xrandr", "--output", "eDP-1", "--mode", "1366x768", "--rate", "60.06")


class LidTest(unittest.TestCase):
    def simulate(self, states, displays):
        sensor = Mock()
        sensor.read_text.side_effect = ["state: " + state for state in states]
        stop = Mock()
        stop.wait.side_effect = [False] * len(states) + [True]
        stop.is_set.return_value = False
        displays = iter(displays)
        with patch.object(lid, "command") as command:
            command.side_effect = lambda *args: next(displays) if "--current" in args else ""
            with self.assertLogs(lid.log, "INFO") as logs:
                lid.watch(stop, sensor, "1366x768", "60.06")
            return [c for c in command.call_args_list if "--output" in c.args], logs.output

    def test_delayed_shutdown_then_recovery(self):
        calls, logs = self.simulate(["open"] + ["closed"] * 5,
                                    [ON, ON, OFF, ON, ON])
        self.assertEqual(calls, [call(*RESTORE)])
        self.assertTrue(any("已确认" in line for line in logs))

    def test_limit_resets_at_open(self):
        calls, _ = self.simulate(["closed"] * 6 + ["open", "closed"], [OFF] * 7)
        self.assertEqual(calls, [call(*RESTORE)] * 4)

    def test_disconnected(self):
        calls, _ = self.simulate(["closed"], ["eDP-1 disconnected"])
        self.assertEqual(calls, [])

    @patch.object(lid.Path, "glob", return_value=iter([Mock()]))
    @patch.object(lid, "command", side_effect=[ON, "false", "", ""])
    def test_interrupt_restores_setting(self, command, glob):
        with self.assertRaises(KeyboardInterrupt):
            with lid.monitor_lid():
                raise KeyboardInterrupt
        self.assertEqual(command.call_args_list[-2:], [
            call(*lid.XFCONF, "-s", "true"), call(*lid.XFCONF, "-s", "false")])

    @patch.object(lid.Path, "glob", return_value=iter([Mock()]))
    @patch.object(lid, "command", side_effect=[ON, "true"])
    def test_already_enabled(self, command, glob):
        with lid.monitor_lid():
            pass
        self.assertEqual(command.call_count, 2)

    @patch.object(lid, "command", return_value=ON)
    def test_active_rate(self, command):
        self.assertEqual(lid.panel_mode(), ("1366x768", "60.06"))
