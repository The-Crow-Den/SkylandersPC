# SPDX-License-Identifier: GPL-3.0-or-later
import json
import copy
import lzma
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from tools import controller_glyphs as glyph,asset_mod,block_texture as bt


class ControllerGlyphTests(unittest.TestCase):
    def setUp(self):
        # Synthetic cache payloads keep CI independent of the prepared prompt cache.
        def image(mode,index,width,height):
            color=(20,190,70,255) if mode=='xbox' else (220,220,220,255)
            return b''.join(bytes(color if 5<=x<width-5 and 5<=y<height-5 else (0,0,0,0))
                            for y in range(height) for x in range(width))
        self.image=image
        self.enterContext(patch.object(glyph.controller_art,'glyph',side_effect=image))

    def test_family_positions_are_consistent_with_existing_controls(self):
        self.assertEqual([glyph.label('xbox',i) for i in range(4)],['A','X','B','Y'])
        self.assertEqual([glyph.label('nintendo',i) for i in range(4)],['B','Y','A','X'])
        self.assertEqual(glyph.label('xbox',6),'RT')
        self.assertEqual(glyph.label('nintendo',6),'ZR')
        for invalid in ('auto','unknown','playstation'):
            with self.assertRaises(ValueError):glyph.raster(invalid,0)
        with self.assertRaises(ValueError):glyph.raster('xbox',10)

    def test_imported_art_is_used_without_redrawing_or_distortion(self):
        xbox=glyph.raster('xbox',0);nintendo=glyph.raster('nintendo',0)
        self.assertEqual(xbox,self.image('xbox',0,84,84))
        self.assertEqual(len(xbox),84*84*4)
        self.assertNotEqual(xbox,nintendo)
        self.assertEqual(xbox[3],0)
        self.assertEqual(xbox[(42*84+42)*4+3],255)
        self.assertTrue(any(xbox[i+1]>xbox[i]+30 for i in range(0,len(xbox),4)))

    def test_verified_pack_changes_only_selected_font_cells(self):
        # Synthetic tiled texture, not a game asset. Enumerate all source
        # addresses to ensure padding and untouched icons survive the patch.
        source=bytes(range(256))*(1024*192*4//256)
        profile=dict(asset='permanent/bootstrap.bld',texture_offset=0,
                     source_sha256=asset_mod.digest(source),chunks=[])
        for at in range(0,len(source),32768):
            profile['chunks'].append(dict(plain_offset=at,offset=at,allocation=32768,
                decoded_size=32768,decoded_sha256=asset_mod.digest(source[at:at+32768]),encoding='raw'))
        generated=glyph.recipe(source,profile,'xbox')
        result,_=asset_mod.patch_asset(source,generated)
        selected=set()
        for _,left,top,w,h in glyph.CELLS:
            for y in range(top,top+h):
                for x in range(left,left+w):
                    at=glyph.tiled_offset(x,y);selected.update(range(at,at+4))
        self.assertTrue(any(a!=b for a,b in zip(source,result)))
        self.assertTrue(all(a==b or i in selected for i,(a,b) in enumerate(zip(source,result))))
        before=source[:]
        profile['chunks'][0]['decoded_sha256']='0'*64
        with self.assertRaises(ValueError):glyph.recipe(source,profile,'xbox')
        self.assertEqual(source,before)
        with self.assertRaises(ValueError):glyph.recipe(b'unknown',profile,'xbox')

    def test_round_cells_key_out_labels_and_keep_alpha(self):
        # Synthetic texture: key colour everywhere, a dark pill and a dark label in the
        # Menu cell, standing in for the Options button and its OPTIONS caption.
        texture=bytearray(bytes((*glyph.KEY,200))*(1024*192))
        _,left,top,w,h=glyph.CELLS[9]
        for y in range(top,top+h):
            for x in range(left,left+w):
                if y<top+12 or (left+30<=x<left+60 and y>=top+16):
                    at=glyph.tiled_offset(x,y);texture[at:at+3]=b'\x30\x30\x30'
        source=bytes(texture)
        profile=dict(asset='permanent/bootstrap.bld',texture_offset=0,
                     source_sha256=asset_mod.digest(source),chunks=[])
        for at in range(0,len(source),32768):
            profile['chunks'].append(dict(plain_offset=at,offset=at,allocation=32768,
                decoded_size=32768,decoded_sha256=asset_mod.digest(source[at:at+32768]),encoding='raw'))
        result,_=asset_mod.patch_asset(source,glyph.recipe(source,profile,'xbox'))
        pixel=lambda x,y:result[glyph.tiled_offset(x,y):glyph.tiled_offset(x,y)+4]
        self.assertEqual(pixel(left+2,top+2)[:3],bytes(glyph.KEY))          # label keyed out
        self.assertEqual(pixel(left+w//2,top)[:3],bytes(glyph.KEY))
        self.assertNotEqual(pixel(left+w//2,top+h//2)[:3],bytes(glyph.KEY)) # round button drawn
        self.assertTrue(all(result[i]==200 for i in range(3,len(result),4)))  # alpha untouched

    def test_title_button_is_reencoded_within_its_range(self):
        # Synthetic archive: a 4096-byte BC3 texture straddling two 32 KiB blocks.
        source=bytes(range(256))*(3*32768//256);start=32768-1000
        profile=dict(asset='level/title.bld',texture_offset=start,texture_size=4096,width=64,
                     source_sha256=asset_mod.digest(source),chunks=[])
        for at in range(0,len(source),32768):
            profile['chunks'].append(dict(plain_offset=at,offset=at,allocation=32768,
                decoded_size=32768,decoded_sha256=asset_mod.digest(source[at:at+32768]),encoding='raw'))
        result,_=asset_mod.patch_asset(source,glyph.title_recipe(source,profile,'xbox'))
        self.assertTrue(all(a==b or start<=i<start+4096 for i,(a,b) in enumerate(zip(source,result))))
        texture=result[start:start+4096]
        corner=texture[glyph.block_texture.micro_tiled_offset(0,0,16):][:16]
        centre=texture[glyph.block_texture.micro_tiled_offset(8,8,16):][:16]
        self.assertEqual(min(glyph.block_texture.decode_alpha(corner[:8])),255)  # the art, cropped to its bounds, fills the texture
        self.assertEqual(centre[:2],b'\xff\xff')       # opaque in the middle
        with self.assertRaises(ValueError):glyph.title_recipe(source,dict(profile,texture_size=8192),'xbox')

    def test_raw_lzma_uses_external_decoded_size_and_checks_block_bounds(self):
        plain=b'a'*32768
        encoded=lzma.compress(plain+b'padding',format=lzma.FORMAT_RAW,
            filters=[dict(id=lzma.FILTER_LZMA1,dict_size=32768,lc=3,lp=0,pb=2)])
        source=len(encoded).to_bytes(2,'little')+bytes.fromhex('5d00800000')+encoded
        row=dict(offset=0,allocation=len(source),plain_offset=0,decoded_size=len(plain),
                 decoded_sha256=asset_mod.digest(plain),encoding='raw-lzma',encoded_size=len(encoded),properties_hex='5d00800000')
        profile=dict(source_sha256=asset_mod.digest(source),chunks=[row])
        self.assertEqual(glyph._read_blocks(source,profile)[0][1],plain)
        for key,value in [('decoded_size',32769),('allocation',len(source)+1),('plain_offset',1)]:
            changed=copy.deepcopy(profile);changed['chunks'][0][key]=value
            with self.assertRaises(ValueError):glyph._read_blocks(source,changed)
        profile['chunks'].append(row)
        with self.assertRaises(ValueError):glyph._read_blocks(source,profile)

    def test_shipped_animated_pack_uses_correct_action_and_bounded_regions(self):
        path=Path(__file__).resolve().parents[1]/'profiles/patches/trap-team-us-01.01-controller-glyphs.json'
        profile=json.loads(path.read_text(encoding='utf-8'));images=profile['prompts']['textures']
        self.assertEqual(len(images),38)
        self.assertEqual(len({image['texture_offset'] for image in images}),38)
        for image in images:
            if image['name'].endswith('/hud_swapbutton.png'):
                # The tag button: the left trigger, in the tiled RGBA8 layout.
                self.assertEqual((image['glyph_index'],image['texture_size']),(7,0x8000));continue
            expected=0 if '/a_mash/' in image['name'] else 1 if '/square_mash/' in image['name'] else 6
            self.assertEqual(image['glyph_index'],expected)
            self.assertEqual(image['texture_size'],16384)

    def test_swap_button_layout_round_trips_and_keeps_padding(self):
        offsets={bt.swap_offset(x,y) for y in range(52) for x in range(52)}
        self.assertEqual(len(offsets),52*52)
        self.assertTrue(all(at%4==0 and at<bt.SWAP_SIZE for at in offsets))
        raw=bytes(range(256))*(bt.SWAP_SIZE//256)
        self.assertEqual(bt.encode_swap(bt.decode_swap(raw),raw),raw)
        image=bt.decode_swap(raw);image[0][0]=(1,2,3,4)
        changed=bt.encode_swap(image,raw)
        # Display row 0 is the stored sprite's last row; nothing else changes.
        at=bt.swap_offset(0,51)
        self.assertEqual(changed[at:at+4],bytes((1,2,3,4)))
        self.assertEqual(changed[:at]+changed[at+4:],raw[:at]+raw[at+4:])
        with self.assertRaises(ValueError):bt.decode_swap(raw[:-1])

    def test_unavailable_sdl_keeps_original_prompts(self):
        with patch('ctypes.util.find_library',return_value=None):
            self.assertEqual(glyph.detect()[0],'playstation')

    def test_unknown_executable_is_rejected_before_reading_assets(self):
        with tempfile.TemporaryDirectory() as folder:
            path=Path(folder)/'profile.json'
            path.write_text('{"executable_sha256":"verified"}', encoding='utf-8')
            with self.assertRaises(ValueError):
                glyph.prepare(folder,folder,folder,path,'xbox','other')
