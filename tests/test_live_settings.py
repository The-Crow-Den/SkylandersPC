# SPDX-License-Identifier: GPL-3.0-or-later
"""Settings changed in the game without a restart are kept for the next launch."""
import argparse
import json
from pathlib import Path
import tempfile
import unittest

from tools import run_session
from tools.pc_settings import load_settings, save_settings

SAVED = dict(resolution='1080p', quality='high', fullscreen=False, fps_counter=True, frame_limit=30)


class LiveSettingsTests(unittest.TestCase):
    def keep(self, live, saved=SAVED):
        with tempfile.TemporaryDirectory() as temp:
            preferences = Path(temp) / 'pc-settings.json'
            save_settings(preferences, saved)
            live_path = Path(temp) / 'live.json'
            live_path.write_text(live if isinstance(live, str) else json.dumps(live), encoding='utf-8')
            run_session.keep_live_settings(live_path, preferences, argparse.Namespace())
            return load_settings(preferences)

    def test_live_changes_are_kept_and_restart_settings_untouched(self):
        kept = self.keep(dict(fullscreen=True, fps_counter=False, frame_limit=60, frame_policy='auto',
                              portal_volume=70, controller_glyphs='nintendo', resolution='480p'))
        self.assertEqual(kept, dict(SAVED, fullscreen=True, fps_counter=False, frame_limit=60, frame_policy='auto',
                                    portal_volume=70, controller_glyphs='nintendo'))

    def test_invalid_or_missing_live_file_changes_nothing(self):
        self.assertEqual(self.keep(dict(fullscreen='yes')), SAVED)
        self.assertEqual(self.keep('not json'), SAVED)


if __name__ == '__main__':
    unittest.main()
