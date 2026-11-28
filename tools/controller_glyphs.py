# SPDX-License-Identifier: GPL-2.0-or-later
"""The bundled controller prompts (tools/controller_prompts) in a verified, private Trap Team font atlas.

GCN addressing follows the pinned GPL-2.0-or-later provider's detile.comp.
Only a session copy is changed. The source archive and text metrics stay intact.
"""
import ctypes
import ctypes.util
import json
import lzma
from pathlib import Path
import struct
try:
    from . import asset_mod, block_texture, controller_art
except ImportError:
    import asset_mod, block_texture, controller_art

MODES=('auto','playstation','xbox','nintendo')
# Texture coordinates, independent of the game's unchanged character codes.
CELLS=(('south',0,0,84,84),('west',87,0,84,84),('east',174,0,84,84),
       ('north',261,0,84,84),('left-stick',668,0,85,84),('right-stick',758,0,85,84),
       ('right-trigger',0,84,93,84),('left-trigger',94,84,93,84),
       ('view',188,84,121,84),('menu',849,0,93,84))
LABELS={
 'xbox':('A','X','B','Y','LS','RS','RT','LT','V','='),
 'nintendo':('B','Y','A','X','L','R','ZR','ZL','-','+'),
}

def sdl_library():
    """The SDL3 the game host uses: the copy beside the Windows build first, then the system one."""
    import sys
    for folder in (Path(__file__).resolve().parents[1]/'.local/native-gpu-build',Path(sys.executable).resolve().parent):
        if (folder/'SDL3.dll').is_file():return str(folder/'SDL3.dll')
    return ctypes.util.find_library('SDL3') or ('libSDL3.so.0' if sys.platform.startswith('linux') else None)


def detect():
    """Probe SDL's mapped pad type at launch, without creating a window."""
    library=sdl_library()
    if not library:return 'playstation','SDL3 unavailable'
    try:
        sdl=ctypes.CDLL(library)
        sdl.SDL_Init.argtypes=[ctypes.c_uint32];sdl.SDL_Init.restype=ctypes.c_bool
        sdl.SDL_GetGamepads.argtypes=[ctypes.POINTER(ctypes.c_int)];sdl.SDL_GetGamepads.restype=ctypes.POINTER(ctypes.c_uint32)
        sdl.SDL_GetGamepadTypeForID.argtypes=[ctypes.c_uint32];sdl.SDL_GetGamepadTypeForID.restype=ctypes.c_int
        sdl.SDL_free.argtypes=[ctypes.c_void_p];sdl.SDL_Quit.argtypes=[]
        if not sdl.SDL_Init(0x00002000):return 'playstation','SDL gamepad probe failed'
        try:
            count=ctypes.c_int();ids=sdl.SDL_GetGamepads(ctypes.byref(count))
            try:
                if not ids or not 0<count.value<=64:return 'playstation','no mapped controller'
                kind=sdl.SDL_GetGamepadTypeForID(ids[0])
                # Enum values are checked against the bundled SDL3 header. A
                # generic (standard) pad has an Xbox layout, so it gets Xbox prompts.
                return ('xbox' if kind in (1,2,3) else 'nintendo' if kind in (7,8,9,10) else 'playstation'),f'SDL pad type {kind}'
            finally:
                sdl.SDL_free(ids)
        finally:
            sdl.SDL_Quit()
    except (OSError,AttributeError) as error:
        return 'playstation',f'SDL probe unavailable: {error}'


def label(mode,index):
    if mode not in LABELS or type(index) is not int or not 0<=index<len(CELLS):
        raise ValueError('invalid controller glyph')
    return LABELS[mode][index]


def raster(mode,index):
    """Use supplied artwork, preserving its aspect ratio and original lettering."""
    label(mode,index)  # validate before opening the private artwork cache
    _,_,_,width,height=CELLS[index]
    return controller_art.glyph(mode,index,width,height)


def tiled_offset(x,y):
    """Verified 1024-pitch 32-bit thin macro layout, bank16/aspect2/P8."""
    tx,ty=x//8,y//8
    pipe=((tx&1)^(ty&1)^(tx>>1&1))|(((tx>>1&1)^(ty>>1&1))<<1)|(((tx>>2&1)^(ty>>2&1))<<2)
    bx,by=x//64,y//8
    bank=((bx&1)^(by>>3&1))|(((bx>>1&1)^(by>>2&1)^(by>>3&1))<<1)|(((bx>>2&1)^(by>>1&1))<<2)|(((bx>>3&1)^(by&1))<<3)
    micro=sum(((x>>i&1)<<(2*i))|((y>>i&1)<<(2*i+1)) for i in range(3))
    offset=((y//64)*8+x//128)*256+micro*4
    return (offset&255)|(pipe<<8)|(bank<<11)|((offset>>8)<<15)


def _read_blocks(source,profile):
    """Decode only hash-verified transport blocks required by the art recipe."""
    if asset_mod.digest(source)!=profile['source_sha256']:
        raise ValueError('controller glyphs refuse an unknown font archive')
    if not 0<len(profile['chunks'])<=256:raise ValueError('invalid controller glyph block count')
    blocks={}
    for row in profile['chunks']:
        at=asset_mod.number(row['offset'],len(source),'glyph source offset')
        size=asset_mod.number(row['decoded_size'],32768,'glyph decoded size')
        allocation=asset_mod.number(row['allocation'],65536,'glyph allocation')
        base=asset_mod.number(row['plain_offset'],512*1024*1024,'glyph decoded offset')
        if not size or not allocation or at+allocation>len(source) or base%32768 or base in blocks:
            raise ValueError('invalid controller glyph block extent')
        block=source[at:at+allocation]
        if row['encoding']=='raw':plain=block[:size]
        elif row['encoding']=='raw-lzma':
            if len(block)<7:raise ValueError('short glyph compression header')
            n=struct.unpack_from('<H',block)[0];props=block[2:7]
            dictionary=struct.unpack_from('<I',props,1)[0]
            if not n or n+7>allocation or not 4096<=dictionary<=32768:
                raise ValueError('invalid glyph compression bounds')
            if n!=row['encoded_size'] or props.hex()!=row['properties_hex'] or props[0]!=0x5d:
                raise ValueError('controller glyph compressed header mismatch')
            decoder=lzma.LZMADecompressor(format=lzma.FORMAT_RAW,filters=[dict(id=lzma.FILTER_LZMA1,dict_size=dictionary,lc=3,lp=0,pb=2)])
            plain=decoder.decompress(block[7:7+n],max_length=size)
        else:raise ValueError('unknown controller glyph block')
        if len(plain)!=size or asset_mod.digest(plain)!=row['decoded_sha256']:
            raise ValueError('controller glyph decoded block mismatch')
        blocks[base]=(row,plain,bytearray(plain))
    return blocks


def _write_blocks(profile,blocks):
    chunks=[]
    for row,plain,modified in blocks.values():
        if plain==modified:continue
        chunks.append({k:v for k,v in row.items() if k!='plain_offset'}|{'edits':[dict(offset=0,expected_hex=plain.hex(),replacement_hex=modified.hex())]})
    return dict(asset=profile['asset'],source_sha256=profile['source_sha256'],chunks=chunks)



# Font 001's button texture is opaque; the exact colour KEY marks its transparent
# background (verified: ~97,000 of the original cells' pixels, and only that colour).
# So a button's shape is every non-key pixel.
KEY=(255,251,255)
# Cells whose PlayStation shape differs from the artwork's: the symbol is fitted
# inside the shape instead of filling the cell.
FITTED=(4,5,8,9)
# View (touchpad) and Menu (Options pill with its OPTIONS label) become round
# buttons like Xbox's and Nintendo's; everything else in those cells is keyed out.
ROUND=(8,9)
ROUND_FILL=controller_art.BUTTON  # every button shares one colour


def disc(width,height):
    """Where the round button's shape lies: the south button's 84x84 cell, centred
    horizontally (its fill is a disc of radius ~38.5 at (40.5, 40.5)); the colour
    disc is slightly larger so its edge is never sampled."""
    cx,cy,radius=(width-84)//2+40.5,40.5,40
    return [[(x+.5-cx)**2+(y+.5-cy)**2<=radius*radius for x in range(width)] for y in range(height)]


def button_shape(original,width,height):
    """The original button's outline in a cell: the largest dark region, with
    each row filled between its ends (so symbols inside it count as inside)."""
    dark=[[min(original[(y*width+x)*4:(y*width+x)*4+3])<235 for x in range(width)] for y in range(height)]
    seen=[[False]*width for _ in range(height)];best=[]
    for y in range(height):
        for x in range(width):
            if not dark[y][x] or seen[y][x]:continue
            region=[];stack=[(x,y)];seen[y][x]=True
            while stack:
                cx,cy=stack.pop();region.append((cx,cy))
                for nx,ny in ((cx+1,cy),(cx-1,cy),(cx,cy+1),(cx,cy-1)):
                    if 0<=nx<width and 0<=ny<height and dark[ny][nx] and not seen[ny][nx]:
                        seen[ny][nx]=True;stack.append((nx,ny))
            if len(region)>len(best):best=region
    if not best:return disc(width,height)  # no original button: draw a round one
    inside=[[False]*width for _ in range(height)];spans={}
    for x,y in best:
        low,high=spans.get(y,(x,x));spans[y]=(min(low,x),max(high,x))
    # Rows much wider than the body are an attached label (Options), not the button.
    widths=sorted(high-low+1 for low,high in spans.values());typical=widths[len(widths)//2]
    for y,(low,high) in spans.items():
        if high-low+1>1.6*typical:continue
        for x in range(low,high+1):inside[y][x]=True
    return inside


def fitted(art,width,height,inside,margin=0.0):
    """Scale the artwork's visible part uniformly into the outline's bounds, centred
    (the art is a whole button, so it fills them; a margin left a dark ring),
    by area averaging with premultiplied alpha. Pure Python: no imaging dependency."""
    rows=[y for y in range(height) if any(inside[y])];cols=[x for x in range(width) if any(inside[y][x] for y in rows)]
    if not rows:return bytes(width*height*4)
    visible=[(x,y) for y in range(height) for x in range(width) if art[(y*width+x)*4+3]]
    ax0=min(x for x,_ in visible);ax1=max(x for x,_ in visible)+1;ay0=min(y for _,y in visible);ay1=max(y for _,y in visible)+1
    bx0,bx1,by0,by1=cols[0],cols[-1]+1,rows[0],rows[-1]+1
    pad=round(min(bx1-bx0,by1-by0)*margin)
    scale=min((bx1-bx0-2*pad)/(ax1-ax0),(by1-by0-2*pad)/(ay1-ay0))
    tw,th=max(1,round((ax1-ax0)*scale)),max(1,round((ay1-ay0)*scale))
    ox,oy=bx0+(bx1-bx0-tw)//2,by0+(by1-by0-th)//2
    result=bytearray(width*height*4)
    for ty in range(th):
        sy0=ay0+ty/scale;sy1=ay0+(ty+1)/scale
        for tx in range(tw):
            sx0=ax0+tx/scale;sx1=ax0+(tx+1)/scale;total=[0.0]*4;area=0.0
            for sy in range(int(sy0),min(ay1,int(sy1-1e-9)+1)):
                wy=min(sy+1,sy1)-max(sy,sy0)
                for sx in range(int(sx0),min(ax1,int(sx1-1e-9)+1)):
                    w=wy*(min(sx+1,sx1)-max(sx,sx0));i=(sy*width+sx)*4;a=art[i+3]
                    total[0]+=art[i]*a*w;total[1]+=art[i+1]*a*w;total[2]+=art[i+2]*a*w;total[3]+=a*w;area+=w
            if not area or not total[3]:continue
            o=((oy+ty)*width+ox+tx)*4
            result[o:o+4]=bytes((round(total[0]/total[3]),round(total[1]/total[3]),round(total[2]/total[3]),round(total[3]/area)))
    return bytes(result)


def menu_bars(width,height,inside):
    """Xbox Menu as three bold white bars centred in the button: the supplied
    artwork's thin lines become illegible at this size."""
    rows=[y for y in range(height) if any(inside[y])];cols=[x for x in range(width) if any(inside[y][x] for y in rows)]
    size=min(rows[-1]-rows[0]+1,cols[-1]-cols[0]+1);middle_y=(rows[0]+rows[-1]+1)/2;middle_x=(cols[0]+cols[-1]+1)/2
    half=round(size*0.24);thick=max(3,round(size/11));gap=round(thick*2.3)
    result=bytearray(width*height*4)
    for bar in (-1,0,1):
        y0=round(middle_y+bar*gap-thick/2)
        for y in range(y0,y0+thick):
            for x in range(round(middle_x)-half,round(middle_x)+half):
                result[(y*width+x)*4:(y*width+x)*4+4]=b'\xff\xff\xff\xff'
    return bytes(result)


def recipe(source,profile,mode):
    """Materialize an expected-byte font recipe, without stored game bytes."""
    if mode not in LABELS:raise ValueError('invalid glyph pack')
    blocks=_read_blocks(source,profile)
    for index,(_,left,top,width,height) in enumerate(CELLS):
        places=[]
        for y in range(height):
            for x in range(width):
                absolute=profile['texture_offset']+tiled_offset(left+x,top+y)
                base=absolute//32768*32768
                if base not in blocks:raise ValueError('glyph exceeds verified font blocks')
                _,_,modified=blocks[base];at=absolute-base
                if at+4>len(modified):raise ValueError('glyph pixel exceeds block')
                places.append((modified,at))
        original=b''.join(bytes(modified[at:at+4]) for modified,at in places)
        pixels=raster(mode,index)
        if index in FITTED:
            inside=disc(width,height) if index in ROUND else button_shape(original,width,height)
            pixels=menu_bars(width,height,inside) if (mode,index)==('xbox',9) else fitted(pixels,width,height,inside)
        else:
            inside=[[min(original[(y*width+x)*4:(y*width+x)*4+3])<235 for x in range(width)] for y in range(height)]
        # Keep the original (opaque) alpha byte. Inside the button the artwork goes
        # over the button colour; outside it over the original colour, normally KEY, so
        # transparent artwork stays transparent (writing black there showed as black).
        for i,(modified,at) in enumerate(places):
            y,x=divmod(i,width);alpha=pixels[i*4+3]
            if index in ROUND and not inside[y][x]:
                modified[at:at+3]=bytes(KEY);continue  # e.g. removes the OPTIONS label
            if index in FITTED and not inside[y][x]:continue
            fill=ROUND_FILL  # edges blend into the button colour, not a black ring
            for channel in range(3):
                base=fill[channel] if inside[y][x] else modified[at+channel]
                modified[at+channel]=(pixels[i*4+channel]*alpha+base*(255-alpha)+127)//255
    return _write_blocks(profile,blocks)


def prompt_recipe(source,profile,mode):
    """Animated press/mash prompts: each frame's whole PlayStation button is redrawn
    from the chosen controller's artwork, fitted to that frame's button box so the
    animation's scaling stays. The art keeps full brightness; a light rim pulses
    with the original frames, as the game's white button rim does."""
    if mode not in LABELS:raise ValueError('invalid prompt pack')
    blocks=_read_blocks(source,profile)
    if not 0<len(profile['textures'])<=64:raise ValueError('invalid prompt count')
    seen=set();frames=[]
    for image in profile['textures']:
        start=asset_mod.number(image['texture_offset'],512*1024*1024,'prompt offset');length=image['texture_size']
        if length not in (16384,block_texture.SWAP_SIZE):raise ValueError('unsupported prompt texture size')
        if any(start<end and begin<start+length for begin,end in seen):raise ValueError('overlapping prompt textures')
        seen.add((start,start+length))
        raw=bytearray();at=start
        while at<start+length:
            base=at//32768*32768
            if base not in blocks:raise ValueError('prompt exceeds verified blocks')
            _,plain,_=blocks[base];take=min(len(plain)-(at-base),start+length-at)
            if take<=0:raise ValueError('invalid prompt region')
            raw.extend(plain[at-base:at-base+take]);at+=take
        index=image['glyph_index'];label(mode,index)
        decoded=(block_texture.decode_prompt if length==16384 else block_texture.decode_swap)(bytes(raw))
        # Frames of one animation share a folder (a_mash/...); they are dimmed relative to its brightest frame.
        name=str(image.get('name',''));group=name.rsplit('/',2)[-2] if name.count('/')>=1 else index
        frames.append((start,length,index,group,decoded,bytes(raw)))
    brightest={}
    for _,_,_,group,decoded,_ in frames:
        brightest[group]=max(brightest.get(group,0.0),block_texture.luminance(decoded))
    art={}
    for start,length,index,group,decoded,raw in frames:
        if index not in art:art[index]=raster(mode,index)
        _,_,_,width,height=CELLS[index]
        top=brightest[group];level=block_texture.luminance(decoded)/top if top else 1.0
        if length==16384:
            result=block_texture.encode_prompt(block_texture.replace_prompt(decoded,art[index],width,height,rim=max(.45,min(1.0,level))))
        else:
            # The HUD swap (tag) button: a still image, drawn without a rim.
            result=block_texture.encode_swap(block_texture.replace_prompt(decoded,art[index],width,height),raw)
        at=start
        while at<start+length:
            base=at//32768*32768;_,_,modified=blocks[base];take=min(len(modified)-(at-base),start+length-at)
            modified[at-base:at-base+take]=result[at-start:at-start+take];at+=take
    return _write_blocks(profile,blocks)


def resample(art,width,height,target):
    """Area-average an RGBA image to a square target size (premultiplied alpha)."""
    scale=width/target;result=bytearray(target*target*4)
    for ty in range(target):
        for tx in range(target):
            total=[0.0]*4
            for sy in range(int(ty*scale),min(height,int((ty+1)*scale-1e-9)+1)):
                wy=min(sy+1,(ty+1)*scale)-max(sy,ty*scale)
                for sx in range(int(tx*scale),min(width,int((tx+1)*scale-1e-9)+1)):
                    w=wy*(min(sx+1,(tx+1)*scale)-max(sx,tx*scale));i=(sy*width+sx)*4;a=art[i+3]*w
                    total[0]+=art[i]*a;total[1]+=art[i+1]*a;total[2]+=art[i+2]*a;total[3]+=a
            o=(ty*target+tx)*4;area=scale*scale
            if total[3]:result[o:o+4]=bytes((round(total[0]/total[3]),round(total[1]/total[3]),round(total[2]/total[3]),min(255,round(total[3]/area))))
    return bytes(result)


def shape_recipe(source,profile,mode):
    """Font 001's shape texture (font_001.png: R fill, G outline, B shadow) holds
    each button's outline at the colour cells' positions plus cell_row. Round View
    and Menu cells take the south button's disc shape; the rest of those cells
    (the touchpad rectangle, the Options pill and its OPTIONS caption) is cleared.
    Alpha bytes are kept."""
    if mode not in LABELS:raise ValueError('invalid glyph shape pack')
    blocks=_read_blocks(source,profile)
    base=asset_mod.number(profile['texture_offset'],512*1024*1024,'shape texture offset')
    row=asset_mod.number(profile['cell_row'],1024,'shape cell row')
    def place(x,y):
        absolute=base+tiled_offset(x,y);start=absolute//32768*32768
        if start not in blocks:raise ValueError('shape cell exceeds verified font blocks')
        return blocks[start][2],absolute-start
    _,left,top,width,height=CELLS[0]
    south=[[bytes(m[at:at+3]) for m,at in (place(left+x,top+row+y) for x in range(width))] for y in range(height)]
    for index in ROUND:
        _,left,top,width,height=CELLS[index];dx=(width-84)//2
        for y in range(height):
            for x in range(width):
                modified,at=place(left+x,top+row+y)
                modified[at:at+3]=south[y][x-dx] if 0<=x-dx<84 and y<84 else b'\0\0\0'
    return _write_blocks(profile,blocks)


def title_recipe(source,profile,mode):
    """The title screen's 64x64 BC3 confirm button (stored flipped, 1D micro tiled)
    re-encoded from the south-button artwork."""
    if mode not in LABELS:raise ValueError('invalid title prompt pack')
    blocks=_read_blocks(source,profile)
    start=asset_mod.number(profile['texture_offset'],512*1024*1024,'title prompt offset')
    if profile['texture_size']!=4096 or profile['width']!=64:raise ValueError('unsupported title prompt layout')
    _,_,_,width,height=CELLS[0]
    # The button fills the texture, as the game's own one does (a margin and shadow made it
    # look small next to the text).
    art=raster(mode,0);bounds=[(i//4)%width for i in range(0,len(art),4) if art[i+3]>8]
    rows=[(i//4)//width for i in range(0,len(art),4) if art[i+3]>8]
    x0,x1,y0,y1=min(bounds),max(bounds)+1,min(rows),max(rows)+1;side=max(x1-x0,y1-y0)
    cx,cy=(x0+x1)//2,(y0+y1)//2;x0,y0=max(0,cx-side//2),max(0,cy-side//2)
    square=bytearray(side*side*4)
    for y in range(side):
        for x in range(side):
            if x0+x<width and y0+y<height:
                i=((y0+y)*width+x0+x)*4;square[(y*side+x)*4:(y*side+x)*4+4]=art[i:i+4]
    art=resample(bytes(square),side,side,64)
    raw=bytearray(4096)
    for by in range(16):
        for bx in range(16):
            # Stored vertically flipped, like the animated prompts (confirmed in game).
            pixels=[tuple(art[((63-(by*4+i//4))*64+bx*4+i%4)*4:((63-(by*4+i//4))*64+bx*4+i%4)*4+4]) for i in range(16)]
            at=block_texture.micro_tiled_offset(bx,by,16);raw[at:at+16]=block_texture.encode_bc3(pixels)
    at=start
    while at<start+4096:
        base=at//32768*32768
        if base not in blocks:raise ValueError('title prompt exceeds verified blocks')
        _,_,modified=blocks[base];take=min(len(modified)-(at-base),start+4096-at)
        modified[at-base:at-base+take]=raw[at-start:at-start+take];at+=take
    return _write_blocks(profile,blocks)


def game_faces(source_root,profile_path):
    """The game's own PlayStation face buttons (cross, circle, square, triangle) as
    84x84 RGBA, read from the verified font, for menus drawn outside the game."""
    profile=json.loads(Path(profile_path).read_text(encoding='utf-8'))
    relative=Path(profile['asset'])
    if relative.is_absolute() or '..' in relative.parts:raise ValueError('invalid glyph asset path')
    source=Path(source_root)/relative
    if source.is_symlink() or source.resolve()!=source:raise ValueError('redirected glyph source')
    blocks=_read_blocks(source.read_bytes(),profile);faces=[]
    for index in (0,2,1,3):
        _,left,top,width,height=CELLS[index];inside=disc(width,height);pixels=bytearray()
        for y in range(height):
            for x in range(width):
                at=profile['texture_offset']+tiled_offset(left+x,top+y);base=at//32768*32768
                if base not in blocks:raise ValueError('glyph exceeds verified font blocks')
                _,plain,_=blocks[base];pixels+=plain[at-base:at-base+3]+(b'\xff' if inside[y][x] else b'\0')
        faces.append(bytes(pixels))
    return faces


def port_profile(profile,source_read,target_read,target_build):
    """This profile for another build of the game, or ValueError.

    source_read/target_read map an archive path to its bytes in each build. A
    section whose archive is unchanged is kept. Otherwise every texture it
    draws into must occur exactly once in the target archive's same member,
    all moved by one distance (prompts may each move by their own); texture
    offsets shift and the blocks covering the moved bytes are taken from the
    target. A section without textures must hold identical content.
    """
    try:from . import archive_blocks
    except ImportError:import archive_blocks
    def section(current,ranges,per_texture=False):
        source,target=source_read(current['asset']),target_read(current['asset'])
        if asset_mod.digest(source)!=current['source_sha256']:raise ValueError(f"{current['asset']}: unexpected source archive")
        if source==target:return dict(current),([0]*len(ranges) if per_texture else 0)
        def members(data):
            result={}
            for block in archive_blocks.blocks(data):result.setdefault(block['member'],[]).append(block)
            return result
        before,after=members(source),members(target)
        bases={row['plain_offset'] for row in current['chunks']}
        name=next((n for n,parts in before.items() if {b['member_offset'] for b in parts if
                   asset_mod.digest(b['plain']) in {r['decoded_sha256'] for r in current['chunks']}}=={*bases}),None)
        if name is None or name not in after:raise ValueError(f"{current['asset']}: the drawn blocks are not in one member")
        old=b''.join(b['plain'] for b in before[name]);new=b''.join(b['plain'] for b in after[name])
        # Each texture is found again by content. Prompts may move by different
        # distances (another region repacks the archive); the others must not.
        moved=[]
        for start,size in ranges:
            data=old[start:start+size]
            if not data or new.count(data)!=1:raise ValueError(f"{current['asset']}: a texture is not found once in the other build")
            moved.append(new.find(data)-start)
        if not ranges and old!=new:raise ValueError(f"{current['asset']}: the drawn member changed; port it by hand")
        if not per_texture and len(set(moved))>1:raise ValueError(f"{current['asset']}: the textures moved by different distances")
        wanted=set()
        if ranges:
            for (start,size),distance in zip(ranges,moved):
                for at in range((start+distance)//32768*32768,start+distance+size,32768):wanted.add(at)
        else:
            wanted=set(bases)
        rows=[]
        for block in after[name]:
            if block['member_offset'] in wanted and block['member_offset']<len(new):
                rows.append(dict(block['chunk'],plain_offset=block['member_offset'],decoded_sha256=asset_mod.digest(block['plain'])))
        shift=moved if per_texture else (moved[0] if moved else 0)
        return dict(current,source_sha256=asset_mod.digest(target),chunks=rows),shift
    result=dict(profile,app_version=target_build['app_version'],executable_sha256=target_build['executable_sha256'])
    root,shift=section(profile,[(profile['texture_offset'],profile['texture_height']*1024*4)] if 'texture_height' in profile else [])
    if shift:raise ValueError('the font archive moved; port it by hand')
    result.update({k:root[k] for k in ('source_sha256','chunks')})
    for key in ('shapes','prompts','title'):
        if key not in profile:continue
        current=profile[key]
        ranges=([(t['texture_offset'],t['texture_size']) for t in current['textures']] if key=='prompts' else
                [(current['texture_offset'],current['texture_size'])] if key=='title' else [])
        ported,shift=section(current,ranges,per_texture=key=='prompts')
        if key=='shapes' and shift:raise ValueError('the font archive moved; port it by hand')
        if key=='prompts':ported['textures']=[dict(t,texture_offset=t['texture_offset']+d) for t,d in zip(current['textures'],shift)]
        if key=='title':ported['texture_offset']=current['texture_offset']+shift
        result[key]=ported
    return result


def build_profile(source_root,profile_path,mode,executable_sha256):
    profile=json.loads(Path(profile_path).read_text(encoding='utf-8'))
    if profile['executable_sha256']!=executable_sha256:raise ValueError('controller glyphs require the verified executable')
    assets=[]
    for current,transform in ([(profile,recipe)]+([(profile['shapes'],shape_recipe)] if 'shapes' in profile else [])+
                              ([(profile['prompts'],prompt_recipe)] if 'prompts' in profile else [])+
                              ([(profile['title'],title_recipe)] if 'title' in profile else [])):
        relative=Path(current['asset'])
        if relative.is_absolute() or '..' in relative.parts:raise ValueError('invalid glyph asset path')
        source=Path(source_root)/relative
        if source.is_symlink() or source.resolve()!=source:raise ValueError('redirected glyph source')
        assets.append(transform(source.read_bytes(),current,mode))
    return dict(schema_version=2,executable_sha256=executable_sha256,title_id=profile.get('title_id'),app_version=profile.get('app_version'),recipe_features=['iga-block-alignment'],assets=assets)


def prepare(source_root,game_root,session,profile_path,mode,executable_sha256):
    record=build_profile(source_root,profile_path,mode,executable_sha256)
    result=asset_mod.prepare(source_root,game_root,session,record,enabled=True)
    return dict(mode=mode,coverage='shared font, animated mash prompts, tag button and title confirm button',**result)


# Live switching: the game host keeps every prompt texture in all three styles and
# rewrites the one the game has in memory when the controller (or the setting) changes.
SWAP_MODES=('playstation','xbox','nintendo')
SWAP_MAGIC=b'SKYGLYF1'


def _versions(source,profile,transform):
    """The decoded member holding one section, as 32 KiB blocks, in each SWAP_MODES style."""
    try:from . import archive_blocks
    except ImportError:import archive_blocks
    verified=_read_blocks(source,profile)
    member=None;plain={}
    for block in archive_blocks.blocks(source):
        if block['member_offset'] in verified and member is None and block['plain']==bytes(verified[block['member_offset']][1]):
            member=block['member']
    if member is None:raise ValueError('the prompt blocks are not in one archive member')
    for block in archive_blocks.blocks(source):
        if block['member']==member:plain[block['member_offset']]=bytes(block['plain'])
    offsets={item[0]['offset']:base for base,item in verified.items()}
    result=[plain]
    for mode in SWAP_MODES[1:]:
        blocks=dict(plain)
        for chunk in transform(source,profile,mode)['chunks']:
            blocks[offsets[chunk['offset']]]=bytes.fromhex(chunk['edits'][0]['replacement_hex'])
        result.append(blocks)
    return result


def _span(blocks,start,length):
    data=bytearray();at=start
    while at<start+length:
        base=at//32768*32768
        if base not in blocks:raise ValueError('swap texture exceeds verified blocks')
        take=min(len(blocks[base])-(at-base),start+length-at)
        if take<=0:raise ValueError('invalid swap texture extent')
        data+=blocks[base][at-base:at-base+take];at+=take
    return bytes(data)


def _changed_extent(versions,start):
    """From `start` to just past the last byte any style changes (whole 256-byte rows)."""
    last=start
    for base in versions[0]:
        if base+len(versions[0][base])<=start:continue
        a=versions[0][base]
        for other in versions[1:]:
            b=other[base]
            if a==b:continue
            end=max(i for i in range(len(a)) if a[i]!=b[i])+1
            last=max(last,base+end)
    return start,(last-start+255)//256*256


def swap_textures(source_root,profile_path,executable_sha256):
    """[(playstation, xbox, nintendo) bytes] for each texture the prompts change,
    each starting at the texture's first byte (where the game's image starts)."""
    profile=json.loads(Path(profile_path).read_text(encoding='utf-8'))
    if profile['executable_sha256']!=executable_sha256:raise ValueError('controller glyphs require the verified executable')
    textures=[]
    for current,transform in ([(profile,recipe)]+([(profile['shapes'],shape_recipe)] if 'shapes' in profile else [])+
                              ([(profile['prompts'],prompt_recipe)] if 'prompts' in profile else [])+
                              ([(profile['title'],title_recipe)] if 'title' in profile else [])):
        relative=Path(current['asset'])
        if relative.is_absolute() or '..' in relative.parts:raise ValueError('invalid glyph asset path')
        source=Path(source_root)/relative
        if source.is_symlink() or source.resolve()!=source:raise ValueError('redirected glyph source')
        versions=_versions(source.read_bytes(),current,transform)
        if transform is prompt_recipe:ranges=[(t['texture_offset'],t['texture_size']) for t in current['textures']]
        elif transform is title_recipe:ranges=[(current['texture_offset'],current['texture_size'])]
        else:ranges=[_changed_extent(versions,current['texture_offset'])]
        for start,length in ranges:
            copies=tuple(_span(v,start,length) for v in versions)
            if len(set(copies))>1 and copies not in textures:textures.append(copies)
    return textures


def write_swap(path,textures):
    data=bytearray(SWAP_MAGIC+struct.pack('<I',len(textures)))
    for copies in textures:
        data+=struct.pack('<I',len(copies[0]))
        for copy in copies:data+=copy
    Path(path).write_bytes(bytes(data))


def swap_file(source_root,profile_path,executable_sha256,cache_directory):
    """The swap file for this game build and these prompts, made once and cached
    (building all three styles takes several seconds)."""
    import hashlib
    profile=Path(profile_path).read_bytes()
    try:from . import block_texture as texture_module
    except ImportError:import block_texture as texture_module
    key=hashlib.sha256()
    for part in (profile,controller_art._manifest_bytes(),Path(__file__).read_bytes(),Path(texture_module.__file__).read_bytes()):
        key.update(hashlib.sha256(part).digest())
    cache=Path(cache_directory);cache.mkdir(parents=True,exist_ok=True)
    stem=Path(profile_path).stem;path=cache/f'{stem}-{key.hexdigest()[:24]}.swap'
    if path.is_file() and path.read_bytes()[:8]==SWAP_MAGIC:
        path.touch();return path
    temporary=path.with_suffix('.tmp')
    write_swap(temporary,swap_textures(source_root,profile_path,executable_sha256))
    temporary.replace(path)
    for old in cache.glob(f'{stem}-*.swap'):
        if old!=path and not old.is_symlink():old.unlink(missing_ok=True)  # made for older prompts
    return path
