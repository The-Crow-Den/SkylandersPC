#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Run a prepared local build with persistent logs and explicit exit reporting."""
import argparse
from contextlib import ExitStack, contextmanager
import datetime
import hashlib
import json
import lzma
import os
import re
from pathlib import Path
import struct
import subprocess
import threading
import time
import uuid
import sys
import shutil
try:
    from .overlay_session import html_overlay
    from . import host_process
    from .resolution import PRESETS, SHADOWS, prepare_resolution, prepare_assets, parse_aspect, render_size, guest_size
    from .pc_settings import QUALITY, load_settings, save_settings, validate_settings
    from . import level_events_mod, trophy_store
    from . import mod_manifest
    from . import portal_devices
    from . import game_library, game_build, game_prepare, save_profile, gameplay_mods, asset_mod, movie_audio, save_backup, controller_glyphs, controller_art, game_language
except ImportError:
    from overlay_session import html_overlay
    import host_process
    from resolution import PRESETS, SHADOWS, prepare_resolution, prepare_assets, parse_aspect, render_size, guest_size
    from pc_settings import QUALITY, load_settings, save_settings, validate_settings
    import level_events_mod, trophy_store
    import mod_manifest
    import portal_devices
    import game_library, game_build, game_prepare, save_profile, gameplay_mods, asset_mod, movie_audio, save_backup, controller_glyphs, controller_art, game_language

ROOT = Path(__file__).resolve().parents[1]
PACKS = {'original': 'native-linked-boot-weak',
         '60': 'native-linked-one-vblank-experimental',
         '60-delta': 'native-linked-60-delta-experimental'}


SESSION_TEMP = ROOT / 'out/session-temp'
# Host steps that build a mod's edits at launch (mod.json `generated` operations).
MOD_HANDLERS = {'level-events', 'controller-glyphs'}
LAST_SESSION = ROOT / 'out/last-session'
KEPT_LOGS = ('runtime.log', 'session.json', 'exit.json', 'pc-overlay.log',
             # --profile output; without these the profile was deleted with the session.
             'frames.csv', 'frame-profile.csv')



ICD_FOLDER = Path('/usr/share/vulkan/icd.d')
# Vulkan driver manifests per GPU maker, in automatic preference order.
GPU_DRIVERS = {'nvidia': ('nvidia_icd',), 'amd': ('radeon_icd', 'amd_icd', 'amd_pro_icd'), 'intel': ('intel_icd', 'intel_hasvk_icd')}
GPU_CHOICES = ('auto', *GPU_DRIVERS)


try:
    from . import user_data
except ImportError:
    import user_data


def gpu_manifest(vendor, folder=ICD_FOLDER):
    for stem in GPU_DRIVERS[vendor]:
        for path in sorted(folder.glob(stem + '*.json')):
            if path.is_file():return path
    return None


def installed_gpus(folder=ICD_FOLDER):
    return [vendor for vendor in GPU_DRIVERS if gpu_manifest(vendor, folder)]


PCI_VENDORS = {'0x10de': 'nvidia', '0x1002': 'amd', '0x8086': 'intel'}
VENDOR_NAMES = {'nvidia': 'NVIDIA', 'amd': 'AMD', 'intel': 'Intel'}
PCI_IDS = (Path('/usr/share/hwdata/pci.ids'), Path('/usr/share/misc/pci.ids'), Path('/usr/share/pci.ids'))


def pci_name(vendor_id, device_id, databases=PCI_IDS):
    """A device's marketing name from the system's pci.ids, or None."""
    vendor, device = vendor_id.lower().removeprefix('0x'), device_id.lower().removeprefix('0x')
    for database in databases:
        try:lines = database.read_text(errors='replace', encoding='utf-8').splitlines()
        except OSError:continue
        inside = False
        for line in lines:
            if not line or line.startswith('#'):continue
            if not line.startswith('\t'):
                inside = line[:4].lower() == vendor
            elif inside and not line.startswith('\t\t') and line[1:5].lower() == device:
                name = line[5:].strip()
                # pci.ids writes "GA104 [GeForce RTX 3070]": the bracketed part is the product.
                if '[' in name and name.endswith(']'):name = name[name.rindex('[') + 1:-1]
                return name
        return None
    return None


def gpu_names(devices=Path('/sys/bus/pci/devices'), databases=PCI_IDS):
    """{vendor: [GPU name, ...]} for the display adapters in this PC."""
    found = {}
    try:paths = sorted(devices.iterdir())
    except OSError:return found
    for path in paths:
        try:
            if not (path/'class').read_text(encoding='utf-8').strip().startswith('0x03'):continue
            vendor_id = (path/'vendor').read_text(encoding='utf-8').strip();device_id = (path/'device').read_text(encoding='utf-8').strip()
        except OSError:continue
        vendor = PCI_VENDORS.get(vendor_id.lower())
        if not vendor:continue
        name = pci_name(vendor_id, device_id, databases) or f'{VENDOR_NAMES[vendor]} GPU'
        if not name.lower().startswith(VENDOR_NAMES[vendor].lower()):name = f'{VENDOR_NAMES[vendor]} {name}'
        found.setdefault(vendor, []).append(name)
    return found


def gpu_label(vendor, names=None):
    """What the launcher shows for a GPU choice: the card's name, not just its maker."""
    names = gpu_names() if names is None else names
    return ' + '.join(names.get(vendor, ())) or VENDOR_NAMES[vendor]


def choose_gpu(choice, folder=ICD_FOLDER, problem=None):
    """(Vulkan manifest or None, warning or None) for a GPU choice. Automatic
    prefers a working NVIDIA driver, then AMD, then Intel, never the software
    renderer; an unusable choice falls back the same way with a warning."""
    problem = nvidia_problem() if problem is None else problem or None
    warning = None
    if choice != 'auto':
        manifest = gpu_manifest(choice, folder)
        if manifest and not (choice == 'nvidia' and problem):return manifest, None
        warning = f'{choice.upper() if choice != "intel" else "Intel"} GPU unavailable ({problem if manifest else "no Vulkan driver installed"}); choosing automatically'
    for vendor in GPU_DRIVERS:
        if vendor == 'nvidia' and problem:
            warning = warning or f'NVIDIA driver unusable ({problem}); using another GPU'
            continue
        manifest = gpu_manifest(vendor, folder)
        if manifest:return manifest, warning
    return None, warning


def nvidia_problem(proc=Path('/proc/driver/nvidia/version'), libraries=Path('/usr/lib')):
    """Why the NVIDIA driver cannot be used right now, or None. After a driver
    update the loaded kernel module stays old until a reboot, and Vulkan then
    finds no GPUs at all."""
    import re
    try:text = proc.read_text(encoding='utf-8')
    except OSError:return 'kernel module not loaded'
    loaded = re.search(r'Kernel Module.*?\s(\d+\.\d+(?:\.\d+)?)\s', text)
    installed = sorted(p.name.split('.so.', 1)[1] for p in libraries.glob('libnvidia-glcore.so.*'))
    if loaded and installed and loaded[1] not in installed:
        return f'kernel module {loaded[1]} but libraries {installed[-1]}; reboot to finish the driver update'
    return None

def latest_log(last=None):
    """The previous session's runtime log, kept for crash reports, or None."""
    path = Path(last or LAST_SESSION) / 'runtime.log'
    return path if path.is_file() else None


HELD = {}


def hold_session(session):
    """Lock a live session folder so sweep_sessions leaves it alone; keep the result open.

    finish_session closes it: Windows cannot delete a folder with an open file."""
    stream = (Path(session) / '.live').open('w', encoding='utf-8')
    HELD[str(Path(session))] = stream
    try:
        import fcntl
        fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except ImportError:
        pass
    return stream


def sweep_sessions(folder=None, keep=None, now=None, stale_after=86400):
    """Delete session folders left by a crash or a killed launcher.

    A folder is removed when nothing holds its lock (or, where locks are
    unavailable, when it is older than stale_after seconds). User data never
    lives in a session folder (finish_session refuses those), and the game copy
    is hard-linked, so this frees only temporary space."""
    folder = Path(folder or SESSION_TEMP); removed = []
    if not folder.is_dir():
        return removed
    now = time.time() if now is None else now
    try:
        import fcntl
    except ImportError:
        fcntl = None
    for session in folder.iterdir():
        if not session.is_dir() or session.is_symlink() or (keep and session == Path(keep)):
            continue
        lock = session / '.live'
        if fcntl and lock.is_file():
            try:
                with lock.open('a', encoding='utf-8') as stream:
                    fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError:
                continue  # a running game holds it
        elif now - session.stat().st_mtime < stale_after:
            continue
        shutil.rmtree(session, ignore_errors=True); removed.append(session.name)
    return removed


def finish_session(session, protected=(), last=None):
    """Keep the session's logs as the latest, then delete the session folder.

    The folder is kept if any user data (saves, figures, trophies, settings,
    shader cache) resolves inside it; nothing persistent may live there."""
    session = Path(session)
    if not session.is_dir():
        return False
    root = session.resolve()
    for path in protected:
        if path and (Path(path).resolve() == root or Path(path).resolve().is_relative_to(root)):
            print(f'Session folder kept: it contains {path}', file=sys.stderr)
            return False
    last = Path(last or LAST_SESSION)
    staging = last.with_name(last.name + '.new')
    shutil.rmtree(staging, ignore_errors=True)
    staging.mkdir(parents=True)
    for name in KEPT_LOGS:
        if (session / name).is_file() and not (session / name).is_symlink():
            shutil.copyfile(session / name, staging / name)
    (staging / 'source').write_text(session.name + '\n', encoding='utf-8')
    old = last.with_name(last.name + '.old')
    shutil.rmtree(old, ignore_errors=True)
    if last.exists():
        last.rename(old)
    staging.rename(last)
    shutil.rmtree(old, ignore_errors=True)
    held = HELD.pop(str(session), None)
    if held:
        held.close()
    # A file still open elsewhere must not stop a restart; sweep_sessions removes leftovers.
    shutil.rmtree(session, ignore_errors=True)
    return True


@contextmanager
def exclusive_session(path):
    """Do not let two launched games write the same save/portal library."""
    with ExitStack() as stack:
        try:
            stack.enter_context(host_process.exclusive_lock(path))
        except BlockingIOError:
            raise ValueError('Another Trap Team session is running. Close it before starting a new one.') from None
        # The file stays in place: deleting it could create two independent locks.
        yield


def overlay_environment(environment, enabled=True, phase_switch=False):
    result = dict(environment)
    result['MANGOHUD'] = '1' if enabled else '0'
    if not enabled:
        # The layer's own off switch also wins over a global MANGOHUD=1, a
        # `mangohud` wrapper or Steam launch options, so off really means off.
        result['DISABLE_MANGOHUD'] = '1'
    if enabled:
        result.pop('DISABLE_MANGOHUD', None)
        result.setdefault('MANGOHUD_CONFIG',
                          'fps,frametime,frame_timing,cpu_stats,gpu_stats,gpu_name,resolution,show_fps_limit')
        if phase_switch:
            # First cap is active at startup. Explicit testing mode overrides a
            # user's cap list, retaining their other display preferences.
            text = re.sub(r'(^|,)fps_limit=\d+(?:[,+]\d+)*(?=,|$)', '', result['MANGOHUD_CONFIG'])
            config = [item for item in text.split(',') if item and not item.startswith('toggle_fps_limit=')]
            # Waiting after present produced alternating ~20/47 ms frames at
            # a 30 FPS cap in the matched Trap Team trial. Keep an explicit
            # user method for comparisons; otherwise wait before present.
            if not any(item.startswith('fps_limit_method=') for item in config):
                config.append('fps_limit_method=early')
            result['MANGOHUD_CONFIG'] = ','.join(config + ['fps_limit=30+60', 'toggle_fps_limit=Shift_L+F1'])
    return result


def overlay_pci_configuration(directory, pci_device):
    # Colons are option separators in MANGOHUD_CONFIG. Use a session-local
    # config file for a PCI address instead of embedding it in that string.
    if not re.fullmatch(r'[0-9a-fA-F]{4}:[0-9a-fA-F]{2}:[0-9a-fA-F]{2}\.[0-7]', pci_device):
        raise ValueError('GPU PCI address must have the form 0000:c5:00.0')
    path = directory / 'MangoHud.conf'
    with path.open('x', encoding='utf-8') as output:
        output.write('pci_dev=' + pci_device.lower() + '\n')
    return path


RENDERER_OPTION = 'SKY_RENDERER_'
# The renderer's option prefix before it was renamed; accepted as a deprecated
# spelling for one transition.
LEGACY_RENDERER_OPTION = 'BB_'
# The renderer's settings file inside the GPU user directory, and its name
# before the rename (the renderer moves it over on first start).
RENDERER_SETTINGS = 'renderer.ini'
LEGACY_RENDERER_SETTINGS = 'bbport.ini'


def renderer_environment(environment, idle='adaptive'):
    """Keep guest filtering unless requested; sleeping preserves work/notifications."""
    result = dict(environment)
    for key in [k for k in result if k.startswith(LEGACY_RENDERER_OPTION)]:
        result.setdefault(RENDERER_OPTION + key[len(LEGACY_RENDERER_OPTION):], result.pop(key))
    result.setdefault('SKY_RENDERER_ANISO','0')
    # The native host already paces guest submissions. Avoid re-quantizing
    # completed frames to an independent software vblank phase. Hardware FIFO
    # retains tear-free output; nonzero guest flip intervals remain honored.
    result.setdefault('SKY_RENDERER_PRESENT_AS_READY','1')
    result.setdefault('SKY_RENDERER_PRESENT_MODE','Fifo')
    if idle == 'sleep':
        result['SKY_RENDERER_GPU_SPIN_US'] = '0'
        result['SKY_RENDERER_PIPE_SPIN_US'] = '0'
    elif idle != 'adaptive':
        raise ValueError('unknown renderer idle policy')
    return result


WINDOW_READY = b'Window backend:'


def announce_window(log_path, process, marker=WINDOW_READY, interval=0.1):
    """Tell the launcher the game is visible once the runtime opens its window."""
    seen = b''
    with open(log_path, 'rb') as log:
        while True:
            chunk = log.read()
            if chunk:
                # Check before trimming: a burst of output after the marker must not cut it off.
                seen += chunk
                if marker in seen:
                    print('SKYLANDERS_RUNTIME_STARTED', flush=True)
                    return True
                seen = seen[-len(marker):]
            elif process.poll() is not None:
                return False
            else:
                time.sleep(interval)


def relay_trophies(log_path, process, interval=0.25):
    """Forward trophy unlock events from the runtime log to the launcher."""
    pending = b''
    with open(log_path, 'rb') as log:
        while True:
            chunk = log.read()
            if chunk:
                *lines, pending = (pending + chunk).split(b'\n')
                for line in lines:
                    if line.startswith(b'{"event":"trophy-unlocked"'):
                        print(line.decode('utf-8', errors='replace'), flush=True)
                pending = pending[-4096:]
            elif process.poll() is not None:
                return
            else:
                time.sleep(interval)


def run_logged(command, directory, *, cwd, env=None, seconds=0):
    started = time.monotonic()
    reason = 'process-exit'
    with (directory / 'runtime.log').open('xb') as output, html_overlay(directory,cwd,env) as runtime_environment:
        command, runtime_environment = host_process.ansi_safe_launch(command, runtime_environment)
        process = subprocess.Popen(command, cwd=cwd, env=runtime_environment, stdout=output,
                                   stderr=subprocess.STDOUT, **host_process.group_options())
        try:
            print('SKYLANDERS_RUNTIME_LAUNCHED', flush=True)
            threading.Thread(target=announce_window, args=(directory / 'runtime.log', process), daemon=True).start()
            threading.Thread(target=relay_trophies, args=(directory / 'runtime.log', process), daemon=True).start()
            code = process.wait(timeout=seconds if seconds else None)
        except (subprocess.TimeoutExpired, KeyboardInterrupt) as error:
            reason = 'requested-time-limit' if isinstance(error, subprocess.TimeoutExpired) else 'user-interrupt'
            # The child may finish between wait timing out and signaling.
            host_process.stop_group(process.pid)
            try:
                code = process.wait(timeout=3)
            except subprocess.TimeoutExpired:
                host_process.stop_group(process.pid, force=True)
                code = process.wait()
        result = {'returncode': code, 'stop_reason': reason,
                  'elapsed_seconds': round(time.monotonic() - started, 3),
                  'signal': -code if code < 0 else None}
        (directory / 'exit.json').write_text(json.dumps(result, indent=2) + '\n', encoding='utf-8')
        return result


def fixed_frame_fallback(args, arguments):
    """Saved settings default to automatic FPS, which needs 60-delta and the built-in
    limiter. An explicit choice that rules it out gets a fixed frame rate instead."""
    explicit_variant = any(item == '--variant' or item.startswith('--variant=') for item in arguments)
    if (args.frame_policy == 'auto' and 'sixty-fps' not in args.mod and
            (explicit_variant and args.variant != '60-delta' or args.manual_phase_cap or args.present_limit is not None)):
        print('Automatic FPS needs the 60-delta variant and the built-in limiter; using a fixed frame rate.',flush=True)
        args.frame_policy = 'manual'
        return True
    return False


LIVE_SETTINGS=('fullscreen','fps_counter','frame_limit','frame_policy','portal_volume','controller_glyphs')


def keep_live_settings(path,preferences,args):
    """Settings changed in the game without a restart (fullscreen, FPS counter, frame rate,
    portal volume, button icons) are kept for next time."""
    try:live=json.loads(Path(path).read_text(encoding='utf-8'))
    except (OSError,ValueError):return
    if not isinstance(live,dict):return
    try:
        saved=load_settings(preferences) or dict(resolution=args.resolution or '1080p',quality=args.quality,fullscreen=args.fullscreen,
                                                 fps_counter=args.fps_counter,frame_limit=args.frame_limit)
        merged=dict(saved,**{key:live[key] for key in LIVE_SETTINGS if key in live})
        merged=validate_settings(merged)
        if merged!=saved:save_settings(preferences,merged)
    except (OSError,ValueError,TypeError) as error:
        print(f'Settings changed in the game not saved: {error}',file=sys.stderr)


def main(argv=None):
    sessions=[]
    try:
        return run(argv,sessions)
    finally:
        for session,protected in sessions:
            finish_session(session,protected)


def run(argv,sessions):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--game', help='installed TITLE_ID[@APP_VER]; defaults to launcher selection or the only title')
    parser.add_argument('--variant', choices=PACKS, default='original')
    parser.add_argument('--figure', type=Path)
    parser.add_argument('--figure-bottom', type=Path, help='swapper bottom half placed under a starting top half')
    parser.add_argument('--portal-device', default=portal_devices.VIRTUAL,
                        help="'virtual' (figure files), 'auto' (first connected portal) or an id from --list-portals")
    parser.add_argument('--list-portals', action='store_true', help='list connected physical portals and exit')
    parser.add_argument('--allow-figure-writes', action=argparse.BooleanOptionalAction, default=False,
                        help='let the game save progress to figures on a physical portal; each figure is backed up first')
    parser.add_argument('--trophy-config',type=Path,help='private shadPS4 config or trophy-key file; never copied into logs')
    parser.add_argument('--pc-menu',choices=('web',),default='web',
                        help='the HTML PC menu inside the game window (the only one)')
    parser.add_argument('--save-root', type=Path, help='explicit save directory; overrides the selected play profile')
    parser.add_argument('--save-backups',action=argparse.BooleanOptionalAction,default=True,
                        help='verified rotating save snapshots before launch and after normal exit')
    parser.add_argument('--resolution', choices=PRESETS,
                        help='experimental internal render size; restart required')
    parser.add_argument('--language',choices=tuple(game_language.CODES),default=game_language.DEFAULT,
                        help='console system language the game reads; titles fall back to English (US) when they lack it')
    parser.add_argument('--skip-intro',action=argparse.BooleanOptionalAction,default=False,
                        help='cut the startup logo movies to one frame on builds with a verified intro profile')
    parser.add_argument('--movie-audio',choices=('auto','original','english'),default='auto',
                        help='fix movie narration on the verified US update: auto keeps the selected language when its track is known, original retains all tracks')
    parser.add_argument('--aspect', default='16:9',
                        help='game aspect ratio: 16:9 (original), auto (from the window size), or W:H such as 21:9, 32:9, 16:10; '
                             'wider shows more to the sides (Hor+)')
    parser.add_argument('--window-resolution', choices=PRESETS,
                        help='presentation window size, independent of internal rendering')
    parser.add_argument('--shadows', choices=SHADOWS, default=None,
                        help='experimental independent shadow atlas quality (default native)')
    parser.add_argument('--timing', action='store_true')
    parser.add_argument('--profile', action='store_true',
                        help='write per-frame renderer (frames.csv) and guest (frame-profile.csv) profiles; '
                             'summarize with tools/frame_profile.py')
    parser.add_argument('--cold-cache', action='store_true',
                        help='start from empty renderer and driver shader caches inside the session')
    parser.add_argument('--cache-limit-gb', type=int, default=8,
                        help='size cap for each rebuildable cache; least recently used files go first')
    parser.add_argument('--no-shader-cache', action='store_true',
                        help='do not load or save compiled shaders (every area compiles on each visit)')
    parser.add_argument('--level-events', action='store_true',
                        help='enable the exact-build engine lifecycle mod')
    parser.add_argument('--frame-policy', choices=('manual','auto'), default='manual',
                        help='auto follows mod loading, UI visibility and cutscene state (30/60)')
    parser.add_argument('--unlock-nightmare', action=argparse.BooleanOptionalAction, default=True,
                        help='make Nightmare available in fresh-save difficulty selection (alias for --mod nightmare)')
    parser.add_argument('--mod', action='append', default=[], metavar='ID',
                        help='enable a mod by id from profiles/mods or the per-user mods/ folder; repeatable')
    parser.add_argument('--mod-setting', action='append', default=[], metavar='ID.NAME=JSON',
                        help='set one mod setting, for example my-mod.strength="high"; repeatable')
    for name in gameplay_mods.NAMES:
        parser.add_argument('--'+name,action=argparse.BooleanOptionalAction,default=None,
                            help='exact-build gameplay mod; defaults to the selected title mod profile')
    overlay = parser.add_mutually_exclusive_group()
    overlay.add_argument('--mangohud', action='store_true', help='opt into the separately installed MangoHud overlay')
    overlay.add_argument('--no-mangohud', dest='mangohud', action='store_false')
    parser.set_defaults(mangohud=os.environ.get('MANGOHUD') == '1')
    parser.add_argument('--performance-profile', choices=('standard','low-end'), default='standard',
                        help='low-end targets 1080p/60 gameplay with lighter shadows and no motion blur')
    parser.add_argument('--motion-blur', action=argparse.BooleanOptionalAction, default=True)
    parser.add_argument('--anti-aliasing', action=argparse.BooleanOptionalAction, default=True,
                        help='smooth jagged edges in the present pass (SKY_RENDERER_AA)')
    parser.add_argument('--memory-mode', choices=('standard','compact'), default='standard')
    parser.add_argument('--renderer-idle', choices=('adaptive','sleep'), default='adaptive',
                        help='sleep avoids speculative renderer idle spinning; experimental')
    parser.add_argument('--quality', choices=QUALITY, default='high', help='shadow-detail quality preset')
    parser.add_argument('--controller-glyphs',choices=controller_glyphs.MODES,default='auto',
                        help='shared in-game button font; auto detects the first mapped controller at launch; restart to change')
    parser.add_argument('--controller-layout',choices=('auto','keyboard-and-pad'),default='auto',
                        help='keyboard-and-pad reserves player one for the keyboard and assigns a single pad to player two')
    parser.add_argument('--frame-limit', choices=(0,30,60), type=int, default=30,
                        help='built-in FPS cap; zero is an uncapped diagnostic')
    parser.add_argument('--portal-volume', type=int, default=50, help='portal speaker volume, 0 to 100 (default 50)')
    parser.add_argument('--fullscreen', action=argparse.BooleanOptionalAction, default=False)
    parser.add_argument('--fps-counter', action=argparse.BooleanOptionalAction, default=True)
    parser.add_argument('--trophy-popups', action=argparse.BooleanOptionalAction, default=True,
                        help='show a popup in game when a trophy unlocks')
    parser.add_argument('--gpu', choices=GPU_CHOICES, default='auto',
                        help='GPU to render with (default: auto, a working NVIDIA driver first)')
    parser.add_argument('--nvidia', dest='gpu', action='store_const', const='nvidia', help=argparse.SUPPRESS)
    parser.add_argument('--no-nvidia', dest='gpu', action='store_const', const='auto', help=argparse.SUPPRESS)
    parser.add_argument('--hud-pci-device', help='PCI GPU address for MangoHud statistics')
    parser.add_argument('--manual-phase-cap', action='store_true',
                        help='MangoHud starts at 30; Shift+F1 toggles 30/60 manually')
    parser.add_argument('--present-limit', choices=('0', '60'),
                        help='diagnostic renderer pacing comparison; does not alter vblank frequency')
    parser.add_argument('--seconds', type=float, default=0,
                        help='explicit test duration; default has no time limit')
    preferences = user_data.path(ROOT, 'out/pc-settings.json')
    try:
        saved = load_settings(preferences)
    except (OSError,ValueError,TypeError) as error:
        print(f'Ignoring invalid saved PC settings: {error}',file=sys.stderr)
        saved = {}
    parser.set_defaults(**saved)
    arguments = list(sys.argv[1:] if argv is None else argv)
    preliminary,_ = parser.parse_known_args(arguments)
    if preliminary.performance_profile == 'low-end':
        parser.set_defaults(resolution='1080p',quality='performance',motion_blur=False,memory_mode='compact')
    args = parser.parse_args(arguments)
    if args.list_portals:
        for portal in portal_devices.list_portals():
            print(portal['id'], '\t', portal_devices.label(portal))
        return 0
    if not 0 <= args.portal_volume <= 100: parser.error('portal volume must be between 0 and 100')
    if args.seconds < 0 or not args.seconds < float('inf'):
        parser.error('seconds must be finite and nonnegative')
    if args.hud_pci_device and not args.mangohud:
        parser.error('HUD PCI selection requires MangoHud')
    if args.manual_phase_cap and not args.mangohud:
        parser.error('manual phase cap requires MangoHud')
    if args.mangohud and shutil.which('mangohud') is None:
        parser.error('MangoHud was requested but is not installed; omit --mangohud to run normally')
    fixed_frame_fallback(args, arguments)
    if 'sixty-fps' in args.mod:
        # The 60 FPS mod owns the frame options: automatic 30/60 or a fixed 60.
        automatic = True
        for item in args.mod_setting:
            name,_,value = item.partition('=')
            if name == 'sixty-fps.automatic':
                try:automatic = json.loads(value)
                except ValueError:parser.error(f'invalid mod setting {item}')
        if type(automatic) is not bool:parser.error('sixty-fps.automatic must be true or false')
        if any(item == '--variant' or item.startswith('--variant=') for item in arguments) and args.variant != '60-delta':
            parser.error('the 60 FPS mod requires 60-delta')
        args.variant = '60-delta'
        args.frame_policy = 'auto' if automatic else 'manual'
        if not automatic:args.frame_limit = 60
    elif args.frame_policy == 'auto':
        args.mod.append('sixty-fps')
    if args.frame_policy == 'auto':
        # Saved settings default to automatic FPS; pick its variant unless one was given.
        if not any(item == '--variant' or item.startswith('--variant=') for item in arguments):
            args.variant = '60-delta'
        if args.variant != '60-delta' or args.manual_phase_cap or args.present_limit is not None:
            parser.error('automatic FPS requires 60-delta and the built-in limiter')
        args.level_events = True
    if args.variant == 'original' and args.frame_limit == 60:
        args.frame_limit = 30
    shadows = args.shadows if args.shadows is not None else QUALITY[args.quality]
    try:
        installation = game_library.resolve(ROOT, args.game)
        build = game_build.configuration(ROOT, installation, args.variant)
        entry = game_library.resolve_entry(ROOT,args.game)
        game_prepare.require_ready(ROOT,entry,args.variant)
        selected_save, save_source = save_profile.select(ROOT, installation.title_id, args.save_root)
        available_mods=mod_manifest.discover(ROOT)
        executable_sha256=build['executable_sha256']
        selected_mods=gameplay_mods.selection(ROOT,installation.title_id,{name:getattr(args,name.replace('-','_')) for name in gameplay_mods.NAMES})
        language,language_note=game_language.choose(ROOT,build['profile_id'],args.language)
        movie_recipe=build['preparation'].get('optional_recipes',{}).get('movie-audio')
        movie_profile=ROOT/movie_recipe if movie_recipe else None
        if args.movie_audio=='english' and movie_profile is None:
            raise ValueError('English movie localization requires the verified US update')
        # Keep one narration track: the chosen language's when the profile
        # identifies it, otherwise the movies stay as shipped.
        narration='English' if args.movie_audio=='english' else game_language.narration(language) if args.movie_audio=='auto' else None
        if movie_profile is None or narration not in json.loads(movie_profile.read_text(encoding='utf-8')).get('narration_tracks',{}):
            narration=None
        selected_movie_audio=narration.lower() if narration else 'original'
        intro_profile=next((path for path in sorted((ROOT/'profiles/patches').glob('*-skip-intro.json'))
                            if json.loads(path.read_text(encoding='utf-8')).get('executable_sha256')==executable_sha256),None) if args.skip_intro else None
        glyph_mode,glyph_detection=controller_glyphs.detect() if args.controller_glyphs=='auto' else (args.controller_glyphs,'manual')
        glyph_supported=mod_manifest.supports(available_mods,'controller-glyphs',executable_sha256,installation.title_id)
        if glyph_supported and not controller_art.available():
            # The bundled prompts are prepared once; prompts can then change during play.
            print('Preparing the controller prompts…',flush=True)
            game_prepare.prepare_optional(ROOT,entry,'controller-art',lambda value:None)
        if glyph_mode!='playstation' and not controller_art.available():
            if args.controller_glyphs!='auto':
                print(f'{glyph_mode.title()} prompts could not be prepared on this PC; '
                      'keeping the original prompts',file=sys.stderr,flush=True)
            glyph_mode,glyph_detection='playstation','prompts not prepared: original prompts retained'

        if glyph_mode!='playstation' and not glyph_supported:
            if args.controller_glyphs!='auto':raise ValueError('Controller glyph packs are not available for this game build')
            glyph_mode,glyph_detection='playstation','unsupported build: original prompts retained'
        # Built-in mods selected by their historical flags, then --mod ids.
        selected_mod_ids=list(dict.fromkeys((['nightmare'] if args.unlock_nightmare else [])+
                                            [name for name,enabled in selected_mods.items() if enabled]+
                                            (['level-events'] if args.level_events else [])+
                                            (['controller-glyphs'] if glyph_mode!='playstation' else [])+args.mod))
        # Mod choices are saved per game, not per version: one made for another build
        # (Trap Master on 01.01, then playing 01.00) is skipped, not a failed start.
        unsupported=[ident for ident in selected_mod_ids if ident in available_mods
                     and not mod_manifest.supports(available_mods,ident,executable_sha256,installation.title_id)]
        if unsupported:
            print('Skipping mods made for another version of this game: '+', '.join(unsupported),flush=True)
            selected_mod_ids=[ident for ident in selected_mod_ids if ident not in unsupported]
        mod_settings={}
        for item in args.mod_setting:
            name,_,value=item.partition('=')
            ident,_,setting=name.partition('.')
            try:mod_settings.setdefault(ident,{})[setting]=json.loads(value)
            except ValueError:raise ValueError(f'invalid mod setting {item}') from None
        if glyph_mode!='playstation':mod_settings.setdefault('controller-glyphs',{})['mode']=glyph_mode
        elif 'controller-glyphs' in selected_mod_ids:
            # Selected by id while the prompts stay PlayStation (no artwork, or a
            # PlayStation pad): nothing to replace, so the mod sits out this start.
            selected_mod_ids.remove('controller-glyphs')
        mod_writes=[]
        code=any(operation['type']=='code-patch' for ident in selected_mod_ids if ident in available_mods
                 for operation in available_mods[ident]['operations'])
        while True:
            mod_writes=[]
            try:
                applied_mods=mod_manifest.plan(available_mods,selected_mod_ids,executable_sha256,
                                               settings=mod_settings,title_id=installation.title_id,
                                               asset_source=installation.source,find_cache=ROOT/'out/asset-mod-cache/find',
                                               executable=Path(build['executable']).read_bytes() if code else None,writes=mod_writes)
                break
            except mod_manifest.ModUnfit as error:
                # Portable edits made on another region's copy: skip the mod, not the game.
                if error.ident not in selected_mod_ids:raise
                print(f'Skipping mod {error.ident}: it does not fit this copy of the game ({error})',flush=True)
                selected_mod_ids=[ident for ident in selected_mod_ids if ident!=error.ident]
        if any(operation['type']=='code-patch' for mod in applied_mods for operation in mod['operations']):
            raise ValueError('code-patch mods are validated but cannot yet be applied to the translated pack')
        mod_handlers={(operation['handler']):(mod,operation) for mod,operation in mod_manifest.generated(applied_mods)}
        unknown=set(mod_handlers)-MOD_HANDLERS
        if unknown:raise ValueError('mods use unknown handlers: '+', '.join(sorted(unknown)))
        asset_profile=mod_manifest.asset_profile(applied_mods,installation.title_id,installation.app_version,executable_sha256)
        recipes=[asset_profile] if asset_profile else []
        mod_environment=mod_manifest.host_environment(applied_mods)
        mod_metadata=mod_manifest.record(applied_mods)

    except (OSError,ValueError) as error:
        parser.error(str(error))
    pack = build['pack']
    host = game_prepare.runtime_paths(ROOT)[0]
    files = [pack / name for name in ('image.pack', 'imports.types', 'boot.plan')]
    if not host.is_file() or not all(path.is_file() for path in files):
        parser.error('Game setup needs pack.'+args.variant+' or runtime. Choose Repair in the launcher to finish setup.')
    if args.figure and not args.figure.is_file():
        parser.error('figure file is missing')
    if args.figure_bottom and not args.figure_bottom.is_file():
        parser.error('bottom half figure file is missing')
    if args.cache_limit_gb < 1:
        parser.error('--cache-limit-gb must be at least 1')
    if args.portal_device == portal_devices.AUTO:
        # Automatic: a plugged-in, usable portal; otherwise the virtual one with figure files.
        chosen = portal_devices.automatic(portal_devices.list_portals())
        if chosen:
            print('Using the connected portal:', chosen['name'], file=sys.stderr)
            if args.figure or args.figure_bottom:
                print('Starting figure files are ignored with a real portal; place figures on it instead.', file=sys.stderr)
            args.portal_device, args.figure, args.figure_bottom = chosen['id'], None, None
        else:
            args.portal_device = portal_devices.VIRTUAL
    real_portal = args.portal_device != portal_devices.VIRTUAL
    if not portal_devices.valid_choice(args.portal_device):
        parser.error('unknown portal device '+repr(args.portal_device))
    if real_portal:
        if args.figure or args.figure_bottom:
            parser.error('starting figure files need the virtual portal; mixed real and virtual portals are not supported yet')
        connected = [p for p in portal_devices.list_portals()
                     if args.portal_device in (portal_devices.AUTO, p['id'])]
        if not connected:
            parser.error('no matching portal is connected; plug it in or choose the virtual portal')
        if not connected[0]['accessible']:
            parser.error('the portal is connected but this user cannot open it. '+portal_devices.access_help())
    # Same filesystem as the game library: the working copy is hard-linked.
    session = SESSION_TEMP / (datetime.datetime.now(datetime.timezone.utc).strftime('%Y%m%dT%H%M%SZ') + '-' + uuid.uuid4().hex[:8])
    session.mkdir(parents=True)
    session_started = time.time() - 1
    live = hold_session(session)  # noqa: F841 (held until this process exits)
    for name in sweep_sessions(keep=session):
        print('Removed leftover session folder', name, file=sys.stderr)
    protected=[preferences,ROOT/'out/ps4-saves',ROOT/'out/native-gpu-user',args.figure,args.figure_bottom,args.trophy_config]
    sessions.append((session,protected))
    preparation_started=time.monotonic()
    preparation_phases={}
    phase_started=preparation_started
    def preparation_checkpoint(name):
        nonlocal phase_started
        now=time.monotonic()
        preparation_phases[name]=round(now-phase_started,3)
        phase_started=now
    resolution_metadata = None
    asset_metadata = None
    try:
        window_preset = args.window_resolution or args.resolution
        aspect = (parse_aspect('%d:%d' % PRESETS[window_preset]) if window_preset else 16 / 9) \
            if args.aspect == 'auto' else parse_aspect(args.aspect)
    except ValueError as error:
        parser.error(str(error))
    if abs(aspect - 16 / 9) < 1e-3:
        aspect = None
    elif not args.resolution:
        args.resolution = '1080p'
    level_metadata = None
    game_root = installation.materialize(session/'install') if installation.update else installation.base
    preparation_checkpoint("install_overlay")
    original_game = game_root
    if args.resolution:
        try:
            files[0], resolution_metadata = prepare_resolution(pack, session,
                build['executable'], args.resolution, args.variant, build['resolution'], aspect)
        except (OSError, ValueError) as error:
            parser.error(str(error))
    preparation_checkpoint('resolution_pack')
    if args.resolution or shadows != 'native' or not args.motion_blur or recipes or narration or intro_profile or 'controller-glyphs' in mod_handlers:
        try:
            game_root, asset_metadata = prepare_assets(game_root, session,
                guest_size(args.resolution, aspect) if args.resolution else None, shadows, args.motion_blur, build['resolution'])
        except (OSError, ValueError) as error:
            parser.error(str(error))
    preparation_checkpoint('renderer_assets')
    movie_metadata=None
    if narration:
        try:
            movie_metadata=movie_audio.prepare(original_game,game_root,session,movie_profile,narration)
        except (OSError,ValueError) as error:
            parser.error(str(error))
    preparation_checkpoint('movie_localization')
    intro_metadata={'requested':args.skip_intro,'applied':False}
    if intro_profile:
        try:
            intro_metadata.update(movie_audio.skip_logos(original_game,game_root,session,intro_profile),applied=True)
        except (OSError,ValueError) as error:
            parser.error(str(error))
    elif args.skip_intro:
        intro_metadata['note']='no verified intro profile for this build; logos play as shipped'
    preparation_checkpoint('skip_intro')
    glyph_metadata={'mode':glyph_mode,'requested':args.controller_glyphs,'detection':glyph_detection}
    if 'controller-glyphs' in mod_handlers:
        try:
            recipes.append(controller_glyphs.build_profile(original_game,mod_handlers['controller-glyphs'][1]['profile_path'],glyph_mode,executable_sha256))
            # Generated edits face the same overlap check as manifest edits.
            mod_manifest.claim(mod_writes,'controller-glyphs',[item for asset in recipes[-1]['assets'] for item in mod_manifest.recipe_ranges(asset)])
            glyph_metadata.update(coverage='shared font, animated mash prompts and title confirm button',assets=[item['asset'] for item in recipes[-1]['assets']])
        except (OSError,ValueError,lzma.LZMAError) as error:
            parser.error(str(error))
    env_glyph_swap=None
    if glyph_supported and controller_art.available():
        # All three styles of every prompt texture, so the host can switch them in play.
        try:
            manifest=available_mods['controller-glyphs']
            operation=next(item for item in manifest['operations'] if item.get('handler')=='controller-glyphs' and
                           item.get('target')==executable_sha256 and item.get('title_id',installation.title_id)==installation.title_id)
            profile_path,_=mod_manifest.load_profile(manifest,operation['profile'],executable_sha256)
            env_glyph_swap=str(controller_glyphs.swap_file(original_game,profile_path,executable_sha256,ROOT/'out/asset-mod-cache'))
            glyph_metadata['live_switching']=True
        except (OSError,ValueError,KeyError,StopIteration,mod_manifest.ModError,lzma.LZMAError) as error:
            print(f'Controller prompts will not change during play: {error}',file=sys.stderr)
    preparation_checkpoint('glyph_recipe')
    gameplay_metadata=None
    if recipes:
        try:
            staged_from=time.time()-1
            gameplay_metadata=asset_mod.prepare(original_game,game_root,session,asset_mod.combine_profiles(recipes),enabled=True,cache_directory=ROOT/'out/asset-mod-cache')
        except (OSError,ValueError,lzma.LZMAError) as error:
            parser.error(str(error))
        try:
            try:from .asset_cache import prune
            except ImportError:from asset_cache import prune
            freed=prune(ROOT/'out/asset-mod-cache',staged_from,max_bytes=args.cache_limit_gb*1024**3)
            if freed:print(f'Asset cache: removed {freed/1024**3:.1f} GiB of unused mod output',file=sys.stderr)
        except OSError as error:
            print('Asset cache cleanup skipped:',error,file=sys.stderr)
    preparation_checkpoint('gameplay_and_glyph_assets')
    try:
        freed=movie_audio.prune_cache(ROOT/'out/movie-audio-cache',session_started,max_bytes=args.cache_limit_gb*1024**3)
        if freed:print(f'Movie cache: removed {freed/1024**3:.1f} GiB of least recently used movies',file=sys.stderr)
    except OSError as error:
        print('Movie cache cleanup skipped:',error,file=sys.stderr)
    try:
        trophy_metadata=trophy_store.prepare(ROOT,installation,session,key_config=args.trophy_config)
    except (OSError,ValueError,ImportError) as error:
        trophy_metadata={'available':False,'reason':str(error)}
        print('Trophy setup unavailable: '+str(error),file=sys.stderr)
    preparation_checkpoint('trophies')
    env = overlay_environment(os.environ, args.mangohud, args.manual_phase_cap)
    icon=ROOT/'.local/app-icon/crystal.rgba'
    if icon.is_file():env['SKY_WINDOW_ICON_RGBA']=str(icon)
    env.setdefault('SDL_APP_ID','org.skylanders.TrapTeam')
    for key in ('SKY_TROPHY_STORE','SKY_TROPHY_CATALOGUES','SKY_TROPHY_ICONS'):env.pop(key,None)
    if trophy_metadata.get('available'):
        env.update(SKY_TROPHY_STORE=trophy_metadata['store'],SKY_TROPHY_CATALOGUES=trophy_metadata['catalogues'],SKY_TROPHY_ICONS=trophy_metadata['icons'])
    env.pop('SKY_CONTROLLER_GLYPH_ATLAS',None);env.pop('SKY_CONTROLLER_GLYPH_SWAP',None)
    if env_glyph_swap:env['SKY_CONTROLLER_GLYPH_SWAP']=env_glyph_swap
    env['SKY_PC_LIVE_SETTINGS']=str(session/'pc-live-settings.json')
    if controller_art.available():
        # PlayStation buttons in the PC menu are the game's own, read from its font.
        try:faces=controller_glyphs.game_faces(original_game,ROOT/'profiles/patches/trap-team-us-01.01-controller-glyphs.json')
        except (OSError,ValueError,KeyError,lzma.LZMAError):faces=None
        env['SKY_CONTROLLER_GLYPH_ATLAS']=str(controller_art.atlas_path(faces))
    glyph_metadata['artwork_provider']='bundled prompts (Arks, CC BY 4.0)' if controller_art.available() else 'original game'

    env.pop('SKY_FIGURES_DIR',None);env.pop('SKY_PORTAL_LIBRARY',None)
    if user_data.adopted(ROOT):
        # Figures live in the per-user SkylandersPC folder (tools/user_data.py).
        env['SKY_FIGURES_DIR'] = str(user_data.path(ROOT,'out/figures'))
        env['SKY_PORTAL_LIBRARY'] = str(user_data.path(ROOT,'out/portal-library'))
    if selected_save is not None:
        env['SKY_SAVE_DATA_ROOT'] = str(selected_save)
        env['SKY_SAVE_TITLE_ID'] = installation.title_id
        protected.append(selected_save)
    if trophy_metadata.get('available'):protected.append(trophy_metadata['store'])
    env = renderer_environment(env, args.renderer_idle)
    env.update(mod_environment)
    env['SKY_SYSTEM_LANGUAGE']=str(game_language.CODES[language])
    if language_note:print(language_note,file=sys.stderr)
    if 'level-events' in mod_handlers:
        try:
            files[0],level_metadata = level_events_mod.prepare(pack,session,
                build['executable'],args.variant,args.resolution and guest_size(args.resolution,aspect),
                mod_handlers['level-events'][1]['profile_path'],build['resolution'],aspect)
        except (OSError,ValueError) as error:
            parser.error(str(error))
        env['SKY_LEVEL_EVENT_MAILBOX'] = str(level_metadata['mailbox_address'])
    else:
        for key in ('SKY_LEVEL_EVENT_MAILBOX','SKY_FRAME_POLICY','SKY_MANUAL_FRAME_LIMIT','SKY_AUTO_FRAME_POLICY_AVAILABLE'):
            env.pop(key,None)
    env['SKY_PC_WEB_MENU']='1' if args.pc_menu=='web' else '0'
    env.update({'SKY_PC_SETTINGS_REQUEST': str(session / 'pc-settings-request.json'),
                'SKY_PC_RESOLUTION': str(list(PRESETS).index(args.resolution or '1080p')),
                'SKY_PC_QUALITY': str(list(QUALITY.values()).index(shadows)),
                'SKY_PORTAL_VOLUME': str(args.portal_volume),
                'SKY_CONTROLLER_LAYOUT':args.controller_layout,
                'SKY_CONTROLLER_GLYPHS':args.controller_glyphs,
                'SKY_ACTIVE_CONTROLLER_GLYPHS':glyph_mode,
                'SKY_FRAME_LIMIT': str(0 if args.manual_phase_cap else 30 if args.frame_policy=='auto' else args.frame_limit),
                'SKY_MANUAL_FRAME_LIMIT': str(args.frame_limit),
                'SKY_AUTO_FRAME_POLICY_AVAILABLE': '1' if args.variant=='60-delta' and level_metadata else '0',
                'SKY_FRAME_POLICY': args.frame_policy,
                'SKY_ALLOW_60': '0' if args.variant == 'original' else '1',
                'SKY_FULLSCREEN': '1' if args.fullscreen else '0',
                'SKY_FPS_COUNTER': '1' if args.fps_counter else '0',
                'SKY_TROPHY_POPUPS': '1' if args.trophy_popups else '0'})
    if args.manual_phase_cap: env['SKY_EXTERNAL_FRAME_CAP'] = '1'
    else: env.pop('SKY_EXTERNAL_FRAME_CAP',None)
    env.setdefault('SKY_RENDERER_FPS_LIMIT','0')
    if args.memory_mode == 'compact':
        env.setdefault('MALLOC_ARENA_MAX','4')
        env.setdefault('MALLOC_TRIM_THRESHOLD_','262144')
        env['SKY_RENDERER_TRIM_SHADER_WARMUP']='1'
    window = args.window_resolution or args.resolution
    if window:
        env['SKY_WINDOW_SIZE'] = 'x'.join(map(str, PRESETS[window] if args.window_resolution else render_size(window, aspect)))
    if os.name != 'nt':
        manifest, warning = choose_gpu(args.gpu)
        if warning:print(warning, file=sys.stderr)
        if manifest:env['VK_DRIVER_FILES'] = str(manifest)
    if args.hud_pci_device:
        try:
            env['MANGOHUD_CONFIGFILE'] = str(overlay_pci_configuration(session, args.hud_pci_device))
            env['MANGOHUD_CONFIG'] = 'read_cfg,' + env['MANGOHUD_CONFIG']
        except ValueError as error:
            parser.error(str(error))
    if os.name != 'nt':
        env.setdefault('SDL_VIDEO_DRIVER', 'x11')  # Windows: SDL's only driver is windows.
    env.setdefault('SKY_SUSPEND_UNSUPPORTED_NET_WORKERS', '0')
    if real_portal:
        env['SKY_VIRTUAL_PORTAL'] = '0'
        env['SKY_PORTAL_DEVICE'] = args.portal_device
        env['SKY_PORTAL_FIGURE_WRITES'] = '1' if args.allow_figure_writes else '0'
    else:
        env.setdefault('SKY_VIRTUAL_PORTAL', '1')
        # The game's own pictures in the in-game portal; repeats after a re-download replaced the atlas.
        if (ROOT/'.local/portal-assets/game/index.json').is_file():
            try:
                try:from . import game_portraits
                except ImportError:import game_portraits
                game_portraits.install(ROOT/'.local/portal-assets')
            except (OSError,ValueError,KeyError,TypeError,struct.error) as error:
                print('Portal pictures not updated:',error,file=sys.stderr)
    if args.figure:
        env['SKY_PORTAL_FIGURE'] = str(args.figure.resolve())
        if args.figure_bottom:
            env['SKY_PORTAL_FIGURE_BOTTOM'] = str(args.figure_bottom.resolve())
    env['SKY_RENDERER_AA'] = '1' if args.anti_aliasing else '0'
    if args.timing:
        env['SKY_TIMING_TRACE'] = '1'
    if args.profile:
        env['SKY_FRAME_PROFILE'] = str(session/'frame-profile.csv')
        env['SKY_RENDERER_FRAME_STATS'] = '1'
        env['SKY_RENDERER_FRAME_LOG'] = str(session/'frames.csv')
    if args.cold_cache:
        # Renderer settings are kept; only compiled shader/pipeline caches start empty.
        cold = session/'gpu-user'
        cold.mkdir()
        user = ROOT/'out/native-gpu-user'
        settings = user/RENDERER_SETTINGS
        if not settings.is_file():
            settings = user/LEGACY_RENDERER_SETTINGS
        if settings.is_file():
            (cold/RENDERER_SETTINGS).write_bytes(settings.read_bytes())
        env['SKY_GPU_USER_DIR'] = str(cold)
        env['__GL_SHADER_DISK_CACHE_PATH'] = str(session/'driver-shader-cache')
        env['MESA_SHADER_CACHE_DIR'] = str(session/'driver-shader-cache')
    if args.no_shader_cache:
        env['SKY_RENDERER_PIPELINE_CACHE'] = '0'
    if args.present_limit is not None:
        env['SKY_RENDERER_FPS_LIMIT'] = args.present_limit
    command = [str(host), '--trace-start', *map(str, files),
               str(game_root)]
    if args.mangohud:
        command.insert(0, 'mangohud')
    keys = ('SDL_VIDEO_DRIVER', 'SKY_SUSPEND_UNSUPPORTED_NET_WORKERS', 'SKY_SAVE_DATA_ROOT',
            'SKY_TLS_BRIDGE',
            'SKY_LEVEL_EVENT_MAILBOX','SKY_FRAME_POLICY','SKY_MANUAL_FRAME_LIMIT','SKY_AUTO_FRAME_POLICY_AVAILABLE',
            'SKY_VIRTUAL_PORTAL', 'SKY_PORTAL_DEVICE', 'SKY_PORTAL_FIGURE_WRITES', 'SKY_TIMING_TRACE', 'SKY_WAIT_TRACE',
            'SKY_SERVICE_COUNTS',
            'SKY_FRAME_PROFILE', 'SKY_RENDERER_FRAME_STATS', 'SKY_RENDERER_FRAME_LOG', 'SKY_GPU_USER_DIR',
            '__GL_SHADER_DISK_CACHE_PATH', 'MESA_SHADER_CACHE_DIR',
            'SKY_ALLOW_INCOMPLETE_PIPELINES', 'SKY_TRAP_PHASE_PROBE', 'SKY_TRAP_CLOCK_PROBE',
            'SKY_PORTAL_VOLUME','SKY_CONTROLLER_LAYOUT','SKY_FRAME_LIMIT','SKY_FULLSCREEN','SKY_FPS_COUNTER','SKY_PC_RESOLUTION','SKY_PC_QUALITY')
    preparation_checkpoint('runtime_configuration')
    metadata = {'preparation_phases':preparation_phases,'trophies':trophy_metadata,'preparation_seconds':round(time.monotonic()-preparation_started,3),'variant': args.variant, 'seconds': args.seconds,
                'save_backups': {'enabled':args.save_backups},
                'save_selection': {'source': save_source,
                                   'root': str(selected_save or ROOT/'out/ps4-saves')},
                'installation': {'title_id':installation.title_id,'app_version':installation.app_version,
                                 'base':str(installation.base),'update':str(installation.update) if installation.update else None,
                                 'executable_sha256':build['executable_sha256']},
                'performance_profile': args.performance_profile, 'motion_blur': args.motion_blur,
                'anti_aliasing': args.anti_aliasing,
                'memory_mode': args.memory_mode,
                'renderer_idle': args.renderer_idle,
                'level_events': level_metadata,
                'mods': mod_metadata,
                'allocator_environment': {k: env[k] for k in ('MALLOC_ARENA_MAX','MALLOC_TRIM_THRESHOLD_') if k in env},
                'resolution': resolution_metadata,
                'graphics_assets': asset_metadata,
                'gameplay_mods': {'enabled':selected_mods,'assets':gameplay_metadata},
                'controller_glyphs':glyph_metadata,
                'movie_audio': {'mode':selected_movie_audio,'assets':movie_metadata},
                'skip_intro': intro_metadata,
                'language': {'requested':args.language,'selected':language,'system_code':game_language.CODES[language],'note':language_note},
                'window_size': env.get('SKY_WINDOW_SIZE', '1280x720'),
                'sha256': {str(path.relative_to(ROOT)): hashlib.sha256(path.read_bytes()).hexdigest()
                           for path in [host, *files]},
                'diagnostic_environment': {k: env[k] for k in keys if k in env},
                'renderer_environment': {k: v for k, v in env.items() if k.startswith(RENDERER_OPTION)},
                'overlay_environment': {k: env[k] for k in ('MANGOHUD', 'MANGOHUD_CONFIG', 'MANGOHUD_CONFIGFILE', 'DISABLE_MANGOHUD') if k in env},
                'graphics_environment': {k: env[k] for k in ('VK_DRIVER_FILES', 'VK_ICD_FILENAMES') if k in env},
                'overlay_configuration': {'path': env['MANGOHUD_CONFIGFILE'],
                    'sha256': hashlib.sha256(Path(env['MANGOHUD_CONFIGFILE']).read_bytes()).hexdigest()}
                    if env.get('MANGOHUD_CONFIGFILE') and Path(env['MANGOHUD_CONFIGFILE']).is_file() else None,
                'phase_policy': 'mod-auto-30-60' if args.frame_policy=='auto' else 'external-manual-30-60' if args.manual_phase_cap else 'native-manual-30-60'}
    (session / 'session.json').write_text(json.dumps(metadata, indent=2) + '\n', encoding='utf-8')
    print(f'Runtime log: {session / "runtime.log"}', flush=True)
    try:
        with exclusive_session(ROOT / 'out/active-session.lock'):
            if save_source == 'home-default' and not (selected_save/installation.title_id).exists():
                legacy = ROOT/'out/ps4-saves'
                if (legacy/installation.title_id).is_dir():
                    save_profile.migrate(legacy,selected_save,installation.title_id)
            if args.save_backups:
                try:
                    metadata['save_backups']['before']=save_backup.snapshot(selected_save,installation.title_id,reason='before-launch')
                except OSError as error:
                    metadata['save_backups']['before_error']=str(error)
                    print(f'Save backup unavailable; existing saves preserved: {error}',file=sys.stderr)
                (session/'session.json').write_text(json.dumps(metadata,indent=2)+'\n', encoding='utf-8')
            result = run_logged(command, session, cwd=ROOT, env=env, seconds=args.seconds)
            if args.save_backups and result['stop_reason']=='process-exit' and result['returncode']==0:
                try:
                    metadata['save_backups']['after']=save_backup.snapshot(selected_save,installation.title_id,reason='after-exit')
                except (OSError,ValueError) as error:
                    metadata['save_backups']['after_error']=str(error)
                    print(f'Save backup unavailable; existing saves preserved: {error}',file=sys.stderr)
                (session/'session.json').write_text(json.dumps(metadata,indent=2)+'\n', encoding='utf-8')
    except ValueError as error:
        parser.error(str(error))
    print(json.dumps(result), flush=True)
    keep_live_settings(session/'pc-live-settings.json',preferences,args)
    request = session / 'pc-settings-request.json'
    if result['stop_reason'] == 'process-exit' and result['returncode'] == 0 and request.is_file():
        try:
            chosen = load_settings(request)
            save_settings(preferences,chosen)
        except (OSError,ValueError,TypeError) as error:
            print(f'PC restart request rejected: {error}',file=sys.stderr)
            return 2
        restart = [sys.executable,str(Path(__file__).resolve()),'--game',game_library.selector(installation.title_id,installation.app_version),'--pc-menu',args.pc_menu,'--variant',args.variant,
                   '--performance-profile',args.performance_profile,
                   '--motion-blur' if args.motion_blur else '--no-motion-blur',
                   '--anti-aliasing' if args.anti_aliasing else '--no-anti-aliasing',
                   *(['--no-shader-cache'] if args.no_shader_cache else []),'--cache-limit-gb',str(args.cache_limit_gb),
                   '--memory-mode',args.memory_mode,
                   '--renderer-idle',args.renderer_idle,
                   '--movie-audio',args.movie_audio,'--skip-intro' if args.skip_intro else '--no-skip-intro','--language',args.language,
                   '--resolution',chosen['resolution'],'--aspect',args.aspect,'--quality',chosen['quality'],
                   '--frame-limit',str(chosen['frame_limit']),
                   '--portal-volume',str(chosen.get('portal_volume',50)),
                   '--controller-layout',chosen.get('controller_layout',args.controller_layout),
                   '--controller-glyphs',chosen.get('controller_glyphs',args.controller_glyphs),
                   '--fullscreen' if chosen['fullscreen'] else '--no-fullscreen',
                   '--fps-counter' if chosen['fps_counter'] else '--no-fps-counter',
                   '--mangohud' if args.mangohud else '--no-mangohud']
        for flag,value in (('--trophy-config',args.trophy_config),('--figure',args.figure),('--figure-bottom',args.figure_bottom),('--hud-pci-device',args.hud_pci_device),
                           ('--present-limit',args.present_limit),('--save-root',selected_save)):
            if value is not None: restart += [flag,str(value)]
        restart.append('--save-backups' if args.save_backups else '--no-save-backups')
        restart += ['--portal-device',args.portal_device]
        restart.append('--allow-figure-writes' if args.allow_figure_writes else '--no-allow-figure-writes')
        restart += ['--gpu',args.gpu]
        restart += ['--frame-policy',chosen.get('frame_policy',args.frame_policy)]
        if args.level_events: restart.append('--level-events')
        restart.append('--unlock-nightmare' if args.unlock_nightmare else '--no-unlock-nightmare')
        for ident in args.mod:restart += ['--mod',ident]
        for item in args.mod_setting:restart += ['--mod-setting',item]
        if 'sixty-fps' in args.mod:
            restart += ['--mod-setting','sixty-fps.automatic='+json.dumps(chosen.get('frame_policy',args.frame_policy)=='auto')]
        # Only the mods with their own flag; folded ids (trap-master) are read again from the profile.
        for name in gameplay_mods.NAMES:restart.append(('--' if selected_mods.get(name) else '--no-')+name)
        print('Restarting with saved PC settings.',flush=True)
        # execv skips main's cleanup.
        while sessions:finish_session(*sessions.pop())
        if os.name == 'nt':
            # Windows execv spawns a new process and exits this one, so the
            # launcher would lose the game it is tracking; run it as a child.
            # The windowless launcher gives no console: hand the child this
            # process's output explicitly, or its messages (and the reason it
            # stops) never reach the launcher, and open no console window.
            def stream(value):
                try:
                    value.flush();value.fileno();return value
                except (AttributeError, OSError, ValueError):
                    return subprocess.DEVNULL
            return subprocess.run(restart, stdin=subprocess.DEVNULL, stdout=stream(sys.stdout), stderr=stream(sys.stderr),
                                  creationflags=subprocess.CREATE_NO_WINDOW).returncode
        os.execv(sys.executable,restart)
    return 0 if result['stop_reason'] != 'process-exit' else (result['returncode'] if result['returncode'] >= 0 else 128 - result['returncode'])


if __name__ == '__main__':
    raise SystemExit(main())
