# SPDX-License-Identifier: GPL-3.0-or-later
import hashlib
import importlib.util
import json
from pathlib import Path
import struct
import tempfile
import unittest
from unittest.mock import patch
from tools import controller_art as art
from tools import import_controller_glyphs as importer


class ControllerArtTests(unittest.TestCase):
    def test_cached_pixels_require_matching_dimensions_and_digest(self):
        with tempfile.TemporaryDirectory() as folder,patch.object(art,'ROOT',Path(folder).resolve()):
            root=Path(folder);data=struct.pack('<II',2,3)+bytes(range(24))
            name='xbox-0.rgba';(root/name).write_bytes(data)
            (root/'manifest.json').write_text(json.dumps(dict(schema_version=1,provider='SkylandersPC bundled prompts',files={name:hashlib.sha256(data).hexdigest()})), encoding='utf-8')
            self.assertEqual(art.glyph('xbox',0,2,3),data[8:])
            with self.assertRaises(ValueError):art.glyph('xbox',0,3,2)
            (root/name).write_bytes(data[:-1]+b'x')
            with self.assertRaises(ValueError):art.glyph('xbox',0,2,3)
            self.assertFalse(art.available())

    def test_absent_artwork_and_redirected_cache_are_refused(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder);target=root/'target';target.mkdir();link=root/'link';link.symlink_to(target,target_is_directory=True)
            with patch.object(art,'ROOT',link):
                self.assertFalse(art.available())
                with self.assertRaises(ValueError):art.glyph('xbox',0,84,84)
            with patch.object(art,'ROOT',root/'missing'):
                self.assertFalse(art.available())
            with self.assertRaises(ValueError):art.glyph('unknown',0,84,84)

    @unittest.skipUnless(importlib.util.find_spec('PIL'),'Pillow needed only for artwork import')
    def test_bundled_prompts_import_with_aspect_ratio_and_replace_an_older_cache(self):
        from PIL import Image
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder).resolve();cache=root/'cache'
            # An older (Steam) cache is replaced, not kept.
            cache.mkdir();(cache/'manifest.json').write_text(json.dumps(dict(provider='Steam client')),encoding='utf-8')
            self.assertFalse(importer.current(cache))
            result=importer.prepare(importer.discover(),cache)
            self.assertEqual(result['sources'],20);self.assertTrue(importer.current(cache))
            with patch.object(art,'ROOT',cache):
                self.assertTrue(art.available())
                pixels=art.glyph('xbox',0,84,84);bounds=Image.frombytes('RGBA',(84,84),pixels).getbbox()
                self.assertLessEqual(abs((bounds[2]-bounds[0])-(bounds[3]-bounds[1])),2)  # a round button stays round
                self.assertLessEqual(abs(bounds[0]+bounds[2]-84),1)
                trigger=Image.frombytes('RGBA',(93,84),art.glyph('nintendo',6,93,84)).getbbox()
                self.assertGreater(trigger[3]-trigger[1],trigger[2]-trigger[0])  # ZR keeps its tall trigger shape

    def test_every_prompt_is_bundled_with_its_credit(self):
        folder=Path(importer.__file__).parent/'controller_prompts'
        self.assertEqual(importer.discover(),folder)
        notice=(folder/'NOTICE.md').read_text(encoding='utf-8')
        self.assertIn("Mikkel Julian 'Arks' Petersen",notice);self.assertIn('CC BY 4.0',notice)
        self.assertTrue((folder/'CC-BY-4.0.txt').is_file())
