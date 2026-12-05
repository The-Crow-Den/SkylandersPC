# SPDX-License-Identifier: GPL-3.0-or-later
import json
import contextlib
import io
from pathlib import Path
import sys
import tempfile
import time
import unittest

from tools.run_session import announce_window, run_logged, overlay_environment, overlay_pci_configuration, renderer_environment, main, fixed_frame_fallback


class RunSessionTests(unittest.TestCase):
    def test_incompatible_timing_falls_back_to_a_fixed_frame_rate(self):
        from types import SimpleNamespace
        def args(variant='60-delta', cap=False, limit=None, mods=()):
            return SimpleNamespace(frame_policy='auto', mod=list(mods), variant=variant, manual_phase_cap=cap, present_limit=limit)
        for value, arguments in ((args('original'), ['--variant','original']), (args('60'), ['--variant=60']),
                                 (args(limit=60), ['--present-limit','60']), (args(cap=True), ['--manual-phase-cap'])):
            with self.subTest(arguments=arguments), contextlib.redirect_stdout(io.StringIO()):
                self.assertTrue(fixed_frame_fallback(value, arguments))
                self.assertEqual(value.frame_policy, 'manual')
        for value, arguments in ((args(), []), (args('original'), []), (args('original', mods=['sixty-fps']), ['--variant','original'])):
            with self.subTest(arguments=arguments, mods=value.mod):
                self.assertFalse(fixed_frame_fallback(value, arguments))
                self.assertEqual(value.frame_policy, 'auto')

    def test_sixty_fps_mod_refuses_other_variants_and_invalid_setting(self):
        for argv,message in ((['--variant','original','--mod','sixty-fps'],'the 60 FPS mod requires 60-delta'),
                             (['--mod','sixty-fps','--mod-setting','sixty-fps.automatic="yes"'],'sixty-fps.automatic must be true or false')):
            with self.subTest(argv=argv):
                output=io.StringIO()
                with contextlib.redirect_stderr(output), self.assertRaises(SystemExit) as result:
                    main(argv)
                self.assertEqual(result.exception.code,2)
                self.assertIn(message,output.getvalue())

    def test_renderer_policy_preserves_guest_filters_and_explicit_overrides(self):
        source = {'SKY_RENDERER_ASYNC_PIPELINES':'0','SKY_RENDERER_GPU_SPIN_US':'25'}
        result = renderer_environment(source)
        self.assertEqual(result['SKY_RENDERER_ANISO'],'0')
        self.assertEqual(result['SKY_RENDERER_GPU_SPIN_US'],'25')
        self.assertEqual(result['SKY_RENDERER_ASYNC_PIPELINES'],'0')
        self.assertNotIn('SKY_RENDERER_ANISO',source)
        self.assertEqual(result['SKY_RENDERER_PRESENT_AS_READY'],'1')
        self.assertEqual(result['SKY_RENDERER_PRESENT_MODE'],'Fifo')
        chosen=renderer_environment({'SKY_RENDERER_PRESENT_AS_READY':'0','SKY_RENDERER_PRESENT_MODE':'Mailbox'})
        self.assertEqual(chosen['SKY_RENDERER_PRESENT_AS_READY'],'0')
        self.assertEqual(chosen['SKY_RENDERER_PRESENT_MODE'],'Mailbox')
        self.assertEqual(renderer_environment({'SKY_RENDERER_ANISO':'8'})['SKY_RENDERER_ANISO'],'8')
        sleeping = renderer_environment(source,'sleep')
        self.assertEqual(sleeping['SKY_RENDERER_ANISO'],'0')
        self.assertEqual(sleeping['SKY_RENDERER_GPU_SPIN_US'],'0')
        self.assertEqual(sleeping['SKY_RENDERER_PIPE_SPIN_US'],'0')
        legacy=renderer_environment({'BB_ANISO':'4','BB_FRAME_LOG':'/tmp/f.csv','SKY_RENDERER_PRESENT_MODE':'Mailbox','BB_PRESENT_MODE':'Immediate'})
        self.assertEqual(legacy['SKY_RENDERER_ANISO'],'4')
        self.assertEqual(legacy['SKY_RENDERER_FRAME_LOG'],'/tmp/f.csv')
        self.assertEqual(legacy['SKY_RENDERER_PRESENT_MODE'],'Mailbox')
        self.assertFalse([k for k in legacy if k.startswith('BB_')])
        with self.assertRaises(ValueError):
            renderer_environment(source,idle='unknown')

    def test_overlay_preserves_environment_without_implicit_cap(self):
        original = {'HOME': '/synthetic', 'MANGOHUD_CONFIG': 'fps,gpu_stats'}
        env = overlay_environment(original)
        self.assertEqual(env['HOME'], original['HOME'])
        self.assertEqual(env['MANGOHUD_CONFIG'], original['MANGOHUD_CONFIG'])
        self.assertEqual(env['MANGOHUD'], '1')
        self.assertNotIn('MANGOHUD', original)

    def test_overlay_off_overrides_a_global_mangohud(self):
        env = overlay_environment({'MANGOHUD': '1'}, enabled=False)
        self.assertEqual((env['MANGOHUD'], env['DISABLE_MANGOHUD']), ('0', '1'))
        self.assertNotIn('DISABLE_MANGOHUD', overlay_environment({'DISABLE_MANGOHUD': '1'}))

    def test_manual_phase_starts_at_30_and_removes_old_cap(self):
        env = overlay_environment({'MANGOHUD_CONFIG': 'fps,fps_limit=120,0,gpu_stats'}, phase_switch=True)
        self.assertEqual(env['MANGOHUD_CONFIG'], 'fps,gpu_stats,fps_limit_method=early,fps_limit=30+60,toggle_fps_limit=Shift_L+F1')

    def test_explicit_limiter_method_is_retained_for_comparison(self):
        env = overlay_environment({'MANGOHUD_CONFIG': 'fps,fps_limit_method=late'}, phase_switch=True)
        self.assertIn('fps_limit_method=late', env['MANGOHUD_CONFIG'])
        self.assertNotIn('fps_limit_method=early', env['MANGOHUD_CONFIG'])

    def test_pci_address_uses_file_and_rejects_config_injection(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            path = overlay_pci_configuration(root, '0000:C5:00.0')
            self.assertEqual(path.read_text(encoding='utf-8'), 'pci_dev=0000:c5:00.0\n')
            with self.assertRaises(FileExistsError):
                overlay_pci_configuration(root, '0000:c5:00.0')
            for value in ('0000', '0000:c5:00.0\nfps_limit=0', '../other', '0000:c5:00.8'):
                with self.assertRaises(ValueError):
                    overlay_pci_configuration(root, value)

    def test_actual_failure_is_logged(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            result = run_logged([sys.executable, '-c', 'print("unsupported-call"); raise SystemExit(20)'], root, cwd=root)
            self.assertEqual(result['returncode'], 20)
            self.assertEqual(result['stop_reason'], 'process-exit')
            self.assertIn('unsupported-call', (root / 'runtime.log').read_text(encoding='utf-8'))
            self.assertEqual(json.loads((root / 'exit.json').read_text(encoding='utf-8')), result)

    def test_started_marker_waits_for_game_window(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            script = 'import time; time.sleep(.3); print("Window backend: x11", flush=True); time.sleep(.3)'
            output = io.StringIO()
            with contextlib.redirect_stdout(output):
                run_logged([sys.executable, '-c', script], root, cwd=root)
                time.sleep(.3)
            lines = output.getvalue().split()
            self.assertEqual(lines[0], 'SKYLANDERS_RUNTIME_LAUNCHED')
            self.assertIn('SKYLANDERS_RUNTIME_STARTED', lines)

    def test_no_started_marker_if_game_exits_before_window(self):
        with tempfile.TemporaryDirectory() as tmp:
            log = Path(tmp) / 'runtime.log'
            log.write_text('booting\n', encoding='utf-8')
            class Exited:
                def poll(self): return 1
            output = io.StringIO()
            with contextlib.redirect_stdout(output):
                self.assertFalse(announce_window(log, Exited()))
            self.assertEqual(output.getvalue(), '')

    def test_window_marker_followed_by_a_burst_of_output_is_seen(self):
        with tempfile.TemporaryDirectory() as tmp:
            log = Path(tmp) / 'runtime.log'
            log.write_text('booting\nWindow backend: x11\n' + 'x' * 20000 + '\n', encoding='utf-8')
            class Running:
                def poll(self): return None
            output = io.StringIO()
            with contextlib.redirect_stdout(output):
                self.assertTrue(announce_window(log, Running()))
            self.assertIn('SKYLANDERS_RUNTIME_STARTED', output.getvalue())

    def test_requested_timeout_is_distinguished_from_failure(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            result = run_logged([sys.executable, '-c', 'import time; time.sleep(60)'], root, cwd=root, seconds=0.1)
            self.assertEqual(result['stop_reason'], 'requested-time-limit')
            self.assertEqual(result['signal'], 15)

    def test_unrequested_signal_is_process_failure(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            result = run_logged([sys.executable, '-c', 'import os, signal; os.kill(os.getpid(), signal.SIGTERM)'], root, cwd=root)
            self.assertEqual(result['stop_reason'], 'process-exit')
            self.assertEqual(result['returncode'], -15)
            self.assertEqual(result['signal'], 15)


class SessionCleanupTests(unittest.TestCase):
    def test_finish_keeps_latest_log_and_removes_session(self):
        from tools import run_session
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            last = root/'last'
            for name, text in (('a', 'first'), ('b', 'second')):
                session = root/'temp'/name
                (session/'install').mkdir(parents=True)
                (session/'runtime.log').write_text(text, encoding='utf-8')
                (session/'install/eboot.bin').write_bytes(b'x')
                self.assertTrue(run_session.finish_session(session, [root/'saves'], last=last))
                self.assertFalse(session.exists())
            self.assertEqual(run_session.latest_log(last).read_text(encoding='utf-8'), 'second')
            self.assertEqual(list((root/'temp').iterdir()), [])

    def test_finish_releases_the_live_lock_first(self):
        # Windows cannot delete a folder while its .live file is open: Restart to apply crashed.
        from tools import run_session
        with tempfile.TemporaryDirectory() as temporary:
            session = Path(temporary)/'temp'/'s'
            session.mkdir(parents=True)
            held = run_session.hold_session(session)
            self.assertTrue(run_session.finish_session(session, [], last=Path(temporary)/'last'))
            self.assertTrue(held.closed)
            self.assertFalse(session.exists())
            self.assertNotIn(str(session), run_session.HELD)

    def test_finish_refuses_when_user_data_is_inside(self):
        from tools import run_session
        with tempfile.TemporaryDirectory() as temporary:
            session = Path(temporary)/'session'
            (session/'saves').mkdir(parents=True)
            self.assertFalse(run_session.finish_session(session, [session/'saves'], last=Path(temporary)/'last'))
            self.assertTrue((session/'saves').is_dir())
            self.assertIsNone(run_session.latest_log(Path(temporary)/'last'))
