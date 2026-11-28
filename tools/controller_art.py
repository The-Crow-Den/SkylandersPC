# SPDX-License-Identifier: GPL-3.0-or-later
"""Read the prepared controller prompt cache (tools/import_controller_glyphs.py).

The pictures are bundled in tools/controller_prompts (CC BY 4.0, see its NOTICE.md);
the cache holds them at the sizes the game's font cells need.
"""
import hashlib
import json
from pathlib import Path
import struct

ROOT=Path(__file__).resolve().parents[1]/'.local/controller-glyphs'


def _manifest():
    path=ROOT/'manifest.json'
    if ROOT.is_symlink() or ROOT.resolve()!=ROOT or path.is_symlink() or not path.is_file() or path.stat().st_size>65536:
        raise ValueError('Prepare the controller prompts with tools/import_controller_glyphs.py first')
    record=json.loads(path.read_text(encoding='utf-8'))
    if (not isinstance(record,dict) or type(record.get('schema_version')) is not int or record.get('schema_version')!=1 or record.get('provider')!='SkylandersPC bundled prompts' or
            not isinstance(record.get('files'),dict)):
        raise ValueError('invalid controller artwork cache')
    return record


def _manifest_bytes():
    _manifest();return (ROOT/'manifest.json').read_bytes()


def _read(name,width,height,channels):
    path=ROOT/name;record=_manifest();expected=record['files'].get(name)
    size=8+width*height*channels
    if (path.is_symlink() or path.resolve()!=ROOT.resolve()/name or not path.is_file() or
            path.stat().st_size!=size):raise ValueError('missing or redirected controller artwork')
    data=path.read_bytes()
    if hashlib.sha256(data).hexdigest()!=expected or struct.unpack_from('<II',data)!=(width,height):
        raise ValueError('controller artwork failed integrity verification')
    return data[8:]


BUTTON=(42,42,42)  # the prompts' solid button colour


def glyph(mode,index,width,height):
    if mode not in ('xbox','nintendo') or type(index) is not int or not 0<=index<10:
        raise ValueError('invalid controller art selection')
    return _read(f'{mode}-{index}.rgba',width,height,4)


def _place(pixels,art,size,cell):
    """Area-resample a size x size RGBA image into a 64 x 64 atlas cell (8 x 4 grid)."""
    out=bytearray(pixels);x0,y0=cell%8*64,cell//8*64;scale=size/64
    for y in range(64):
        for x in range(64):
            total=[0.0]*4;count=0
            for sy in range(int(y*scale),max(int(y*scale)+1,int((y+1)*scale))):
                for sx in range(int(x*scale),max(int(x*scale)+1,int((x+1)*scale))):
                    i=(sy*size+sx)*4;a=art[i+3]/255;count+=1
                    for c in range(3):total[c]+=art[i+c]*a
                    total[3]+=a
            j=((y0+y)*512+x0+x)*4;alpha=total[3]/count
            out[j:j+4]=bytes([round(total[c]/total[3]) if total[3] else 0 for c in range(3)]+[round(alpha*255)])
    return bytes(out)


def atlas_path(playstation=None):
    """The menu atlas. playstation: the game's own face buttons (84 x 84 RGBA each)
    for cells 20-23."""
    pixels=_read('menu-atlas.rgba',512,256,4)
    for cell,art in enumerate(playstation or ()):pixels=_place(pixels,art,84,20+cell)
    styled=ROOT/'menu-atlas-styled.rgba';data=struct.pack('<II',512,256)+pixels
    if styled.is_symlink():raise ValueError('redirected controller artwork')
    if not styled.is_file() or styled.read_bytes()!=data:
        temporary=styled.with_name(styled.name+'.tmp');temporary.write_bytes(data);temporary.replace(styled)
    return styled


def available():
    try:atlas_path();return True
    except (OSError,ValueError,TypeError):return False
