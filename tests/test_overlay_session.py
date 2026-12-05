# SPDX-License-Identifier: GPL-3.0-or-later
"""The HTML PC menu helper and its session environment (synthetic; no game or display)."""
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from tools import overlay_session


class OverlaySessionTests(unittest.TestCase):
    def test_native_menu_leaves_environment_untouched(self):
        with tempfile.TemporaryDirectory() as temp:
            environment = {'SKY_PC_WEB_MENU': '0', 'KEEP': '1'}
            with overlay_session.html_overlay(temp, temp, environment) as runtime:
                self.assertEqual(runtime, environment)
            self.assertFalse((Path(temp) / 'pc-overlay-status.json').exists())

    def test_missing_webengine_leaves_no_menu(self):
        with tempfile.TemporaryDirectory() as temp, \
                patch.object(overlay_session.importlib.util, 'find_spec', return_value=None), \
                patch.object(overlay_session.shutil, 'which', return_value=None), \
                patch.object(overlay_session.subprocess, 'Popen') as popen:
            with overlay_session.html_overlay(temp, temp, {'SKY_PC_WEB_MENU': '1'}) as runtime:
                self.assertNotIn('SKY_PC_OVERLAY_DIR', runtime)
            popen.assert_not_called()
            status = json.loads((Path(temp) / 'pc-overlay-status.json').read_text(encoding='utf-8'))
            self.assertEqual((status['requested'], status['active']), ('web', 'none'))

    def test_slow_helper_is_still_used(self):
        # Qt WebEngine's first start can outlast the wait (Windows): the game still gets
        # the menu, which it uses once the helper is running; there is no other menu.
        clock = iter(range(0, 1000, 5))
        with tempfile.TemporaryDirectory() as temp, \
                patch.object(overlay_session, 'overlay_python', return_value='python'), \
                patch.object(overlay_session.time, 'monotonic', side_effect=lambda: next(clock)), \
                patch.object(overlay_session.time, 'sleep'), \
                patch.object(overlay_session.host_process, 'stop_group'), \
                patch.object(overlay_session.subprocess, 'Popen') as popen:
            popen.return_value.poll.return_value = None
            with overlay_session.html_overlay(temp, temp, {'SKY_PC_WEB_MENU': '1'}) as runtime:
                self.assertIn('SKY_PC_OVERLAY_DIR', runtime)
                self.assertEqual(runtime['SKY_PC_MENU_EMBEDDED'], '1')
            status = json.loads((Path(temp) / 'pc-overlay-status.json').read_text(encoding='utf-8'))
            self.assertEqual(status['active'], 'starting')

    def test_sandbox_stays_on_outside_windows(self):
        with patch.object(overlay_session.os, 'name', 'posix'):
            self.assertTrue(overlay_session.sandbox_supported('/bundle/python3'))

    def test_slow_helper_keeps_sandbox_where_supported(self):
        for supported in (True, False):
            with tempfile.TemporaryDirectory() as temporary, \
                    patch.object(overlay_session, 'overlay_python', return_value='python'), \
                    patch.object(overlay_session, 'sandbox_supported', return_value=supported), \
                    patch.object(overlay_session.time, 'monotonic', side_effect=iter(range(0, 1000, 5)).__next__), \
                    patch.object(overlay_session.time, 'sleep'), \
                    patch.object(overlay_session.host_process, 'stop_group'), \
                    patch.object(overlay_session.subprocess, 'Popen') as popen:
                popen.return_value.poll.return_value = None
                with overlay_session.html_overlay(Path(temporary), Path(temporary), {'SKY_PC_WEB_MENU': '1'}):
                    environment = popen.call_args.kwargs['env']
                self.assertEqual('QTWEBENGINE_DISABLE_SANDBOX' in environment, not supported)

    def test_trimmed_launcher_uses_available_system_webengine(self):
        with patch.object(overlay_session.importlib.util,'find_spec',return_value=None), \
                patch.object(overlay_session.sys,'executable','/bundle/python3'), \
                patch.object(overlay_session.shutil,'which',return_value='/usr/bin/python3'), \
                patch.object(overlay_session.subprocess,'run') as probe:
            probe.return_value.returncode=0
            self.assertEqual(overlay_session.overlay_python({'PATH':'/usr/bin'}),'/usr/bin/python3')
            self.assertEqual(probe.call_args.args[0][:2],['/usr/bin/python3','-c'])
            self.assertEqual(probe.call_args.kwargs['timeout'],4)

    def test_system_webengine_probe_sees_user_site_packages(self):
        bundle={'PATH':'/usr/bin','PYTHONNOUSERSITE':'1','PYTHONHOME':'/bundle','QT_PLUGIN_PATH':'/bundle/qt','HOME':'/home/player'}
        with patch.object(overlay_session.importlib.util,'find_spec',return_value=None), \
                patch.object(overlay_session.sys,'executable','/bundle/python3'), \
                patch.object(overlay_session.shutil,'which',return_value='/usr/bin/python3'), \
                patch.object(overlay_session.subprocess,'run') as probe:
            probe.return_value.returncode=0
            overlay_session.overlay_python(bundle)
        env=probe.call_args.kwargs['env']
        for key in ('PYTHONNOUSERSITE','PYTHONHOME','QT_PLUGIN_PATH'):self.assertNotIn(key,env)
        self.assertEqual((env['HOME'],probe.call_args.kwargs['cwd']),('/home/player','/'))
        self.assertNotIn('-I',probe.call_args.args[0]);self.assertNotIn('-s',probe.call_args.args[0])

    def test_failed_system_probe_is_bounded_and_deduplicated(self):
        with patch.object(overlay_session.importlib.util,'find_spec',return_value=None), \
                patch.object(overlay_session.sys,'executable','/bundle/python3'), \
                patch.object(overlay_session.shutil,'which',return_value='/usr/bin/python3'), \
                patch.object(overlay_session.subprocess,'run',side_effect=overlay_session.subprocess.TimeoutExpired('python3',4)) as probe:
            with self.assertRaisesRegex(RuntimeError,'WebEngine is unavailable'):
                overlay_session.overlay_python({'PATH':'/usr/bin'})
            self.assertEqual(probe.call_count,1)


if __name__ == '__main__':
    unittest.main()


class MenuZoomTests(unittest.TestCase):
    def test_menu_grows_with_large_windows_and_keeps_full_size_on_a_deck(self):
        from tools.pc_overlay import menu_zoom
        self.assertEqual(menu_zoom(1280, 800), 1.0)
        self.assertEqual(menu_zoom(1280, 720), 1.0)
        self.assertAlmostEqual(menu_zoom(1920, 1080), 1.08)
        self.assertAlmostEqual(menu_zoom(2560, 1600), 1.6)
        self.assertAlmostEqual(menu_zoom(3840, 2160), 2.16)
        # Small windows shrink so the 1100 x 720 page still fits.
        width, height = 854, 480
        zoom = menu_zoom(width, height)
        self.assertLess(zoom, 1)
        self.assertGreaterEqual(width / zoom, 1100 - 1e-6)
        self.assertGreaterEqual(height / zoom, 720 - 1e-6)
        self.assertEqual(menu_zoom(16384, 16384), 3.0)
        self.assertEqual(menu_zoom(100, 100), 0.5)
