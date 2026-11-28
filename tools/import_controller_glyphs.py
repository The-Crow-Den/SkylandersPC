#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Prepare the bundled controller prompts (tools/controller_prompts) as a verified cache.

The pictures are the "XBOX BUTTONS" UI elements by Mikkel Julian 'Arks' Petersen,
CC BY 4.0, modified (see tools/controller_prompts/NOTICE.md). Pillow is needed
for this one-time preparation only.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import struct
import tempfile
try:
    from . import controller_art
except ImportError:
    import controller_art

SOURCE=Path(__file__).resolve().parent/'controller_prompts'
PROVIDER='SkylandersPC bundled prompts'
CELLS=((84,84),(84,84),(84,84),(84,84),(85,84),(85,84),(93,84),(93,84),(121,84),(93,84))
MODES=('xbox','nintendo')


def discover():
    if not all((SOURCE/f'{mode}-{index}.png').is_file() for mode in MODES for index in range(len(CELLS))):
        raise ValueError('the bundled controller prompts are missing from tools/controller_prompts')
    return SOURCE


def current(destination):
    """Whether `destination` holds a cache of these bundled prompts (not an older Steam import)."""
    try:
        record=json.loads((Path(destination)/'manifest.json').read_text(encoding='utf-8'))
        return record.get('provider')==PROVIDER and 'menu-atlas.rgba' in record.get('files',{})
    except (OSError,ValueError,AttributeError):
        return False


def prepare(source,destination):
    from PIL import Image,ImageOps
    source=Path(source).resolve();destination=Path(destination).absolute()
    if destination.is_symlink() or destination.resolve()!=destination:
        raise ValueError('redirected artwork cache')
    sources=[];files={};art={}
    def load(mode,index):
        path=source/f'{mode}-{index}.png'
        if not path.is_file() or path.stat().st_size>4*1024*1024:raise ValueError(f'missing or oversized prompt: {path.name}')
        data=path.read_bytes();sources.append(dict(name=path.name,sha256=hashlib.sha256(data).hexdigest()))
        with Image.open(path) as image:return image.convert('RGBA')
    def fit(image,width,height,padding=3):
        bounds=image.getbbox()
        if bounds is None:raise ValueError('empty prompt picture')
        fitted=ImageOps.contain(image.crop(bounds),(width-padding*2,height-padding*2),Image.Resampling.LANCZOS)
        canvas=Image.new(image.mode,(width,height),0)
        canvas.paste(fitted,((width-fitted.width)//2,(height-fitted.height)//2))
        return canvas
    destination.parent.mkdir(parents=True,exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='.glyph-import-',dir=destination.parent) as temporary:
        staged=Path(temporary)/'cache';staged.mkdir()
        def write(name,image):
            data=struct.pack('<II',*image.size)+image.tobytes()
            (staged/name).write_bytes(data);files[name]=hashlib.sha256(data).hexdigest()
        for mode in MODES:
            for index,(width,height) in enumerate(CELLS):
                image=load(mode,index);art[mode,index]=image
                write(f'{mode}-{index}.rgba',fit(image,width,height,padding=8 if index in (4,5) else 3))
        # Menu atlas: Xbox cells 0-9, Nintendo 10-19; 20-23 take the game's own
        # PlayStation buttons at launch (controller_art.atlas_path).
        atlas=Image.new('RGBA',(512,256),(0,0,0,0))
        for slot,(mode,index) in enumerate((mode,index) for mode in MODES for index in range(len(CELLS))):
            atlas.paste(fit(art[mode,index],64,64,padding=3),(slot%8*64,slot//8*64))
        write('menu-atlas.rgba',atlas)
        record=dict(schema_version=1,provider=PROVIDER,sources=sources,files=files,
                    credit="UI Elements by Mikkel Julian 'Arks' Petersen (CC BY 4.0), modified; tools/controller_prompts/NOTICE.md")
        (staged/'manifest.json').write_text(json.dumps(record,indent=2)+'\n', encoding='utf-8')
        # An older cache (the Steam import) is replaced whole.
        old=None
        if destination.exists():
            old=Path(temporary)/'old';os.replace(destination,old)
        try:os.replace(staged,destination)
        except BaseException:
            if old is not None:os.replace(old,destination)
            raise
        if old is not None:shutil.rmtree(old,ignore_errors=True)
    return dict(provider=PROVIDER,destination=str(destination),files=len(files),sources=len(sources))


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--source',type=Path)
    parser.add_argument('--destination',type=Path,default=controller_art.ROOT)
    args=parser.parse_args()
    try:print(json.dumps(prepare(args.source or discover(),args.destination),indent=2))
    except (OSError,ValueError,ImportError) as error:parser.error(str(error))

if __name__=='__main__':main()
