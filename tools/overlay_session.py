# SPDX-License-Identifier: GPL-3.0-or-later
"""Manage the optional HTML overlay alongside one game process."""
from contextlib import contextmanager
import importlib.util
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import time
try:
    from . import host_process
except ImportError:
    import host_process


# The launcher AppImage pins its own interpreter with these; a system Python
# must see its normal setup, including WebEngine installed with pip --user.
BUNDLE_PYTHON_KEYS = ('PYTHONHOME','PYTHONPATH','PYTHONNOUSERSITE','PYTHONSTARTUP',
                      'QT_PLUGIN_PATH','QT_QPA_PLATFORM_PLUGIN_PATH','QML2_IMPORT_PATH')


def system_python_environment(environment):
    result=dict(environment)
    for key in BUNDLE_PYTHON_KEYS:result.pop(key,None)
    return result


def sandbox_supported(program):
    """Whether Chromium's sandbox can start the menu's web process from this program's drive.

    On Windows it cannot from a drive that is not NTFS (exFAT, FAT32, USB sticks, WinBtrfs):
    QtWebEngineProcess.exe fails with 0xc0000022 and the menu never opens. There the helper
    runs without the sandbox; it only loads the bundled menu (pc_overlay.py blocks other URLs)."""
    if os.name!='nt':
        return True
    try:
        import ctypes
        kernel=ctypes.windll.kernel32
        volume=ctypes.create_unicode_buffer(1024);name=ctypes.create_unicode_buffer(64)
        if not kernel.GetVolumePathNameW(str(Path(program).resolve()),volume,len(volume)):
            return False
        if not kernel.GetVolumeInformationW(volume,None,0,None,None,None,name,len(name)):
            return False
        return name.value.upper()=='NTFS'
    except (OSError,AttributeError,ValueError):
        return False


def overlay_python(environment):
    """Use installed WebEngine when the small launcher image omits it."""
    try:
        if importlib.util.find_spec('PyQt6.QtWebEngineWidgets') is not None:
            return sys.executable
    except ModuleNotFoundError:
        pass
    if getattr(sys,'frozen',False):
        # The Windows exe bundles WebEngine; never fall back to a Python on the player's PC.
        raise RuntimeError('PyQt6 WebEngine is missing from this build')
    checked={os.path.realpath(sys.executable)}
    # An explicitly configured interpreter comes first (on Windows, PATH's
    # python3 is usually the Microsoft Store stub, without WebEngine).
    explicit=environment.get('SKY_OVERLAY_PYTHON','')
    candidates=[explicit] if explicit else []
    for search_path in (environment.get('PATH',os.defpath),os.defpath):
        candidates.append(shutil.which('python3',path=search_path))
    for candidate in candidates:
        if not candidate or os.path.realpath(candidate) in checked:continue
        checked.add(os.path.realpath(candidate))
        try:
            # Not -I: that would also hide user site-packages. A neutral cwd
            # keeps the working directory from shadowing the imports instead.
            probe=subprocess.run([candidate,'-c','import PyQt6.QtWebEngineWidgets, PyQt6.QtWebChannel'],
                                 env=system_python_environment(environment),cwd='/',
                                 stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,timeout=4)
            if probe.returncode==0:return candidate
        except (OSError,subprocess.TimeoutExpired):
            continue
    raise RuntimeError('PyQt6 WebEngine is unavailable in the launcher and system Python')


@contextmanager
def html_overlay(directory,root,environment):
    if environment is None or environment.get('SKY_PC_WEB_MENU')!='1':
        yield environment
        return
    directory=Path(directory).absolute();root=Path(root).absolute();runtime=dict(environment);process=None
    embedded=environment.get('SKY_PC_MENU_EMBEDDED','1')=='1'
    status={'requested':'web','active':'none','presentation':'embedded' if embedded else 'desktop'}
    try:
        python=overlay_python(environment)
        private=host_process.private_directory(directory/'pc-overlay')
        ui_env=dict(environment);ui_env['MANGOHUD']='0';ui_env['DISABLE_MANGOHUD']='1'
        if os.path.realpath(python)!=os.path.realpath(sys.executable):
            ui_env=system_python_environment(ui_env)
        status['python']=python
        # The menu is a small 2D page: render it in software. On hybrid-GPU laptops the game's
        # Vulkan driver selection made Chromium draw on one GPU while Qt composited on the other
        # (Mesa), and the overlay crashed about 30 s in ("Compositor returned null texture"),
        # leaving only the renderer's fallback menu.
        flags=ui_env.get('QTWEBENGINE_CHROMIUM_FLAGS','').split()
        ui_env['QTWEBENGINE_CHROMIUM_FLAGS']=' '.join(flags+[flag for flag in ('--disable-gpu','--disable-gpu-compositing') if flag not in flags])
        if not sandbox_supported(python):ui_env['QTWEBENGINE_DISABLE_SANDBOX']='1'
        ui_env['QT_QUICK_BACKEND']='software'
        if ui_env.get('SDL_VIDEO_DRIVER')=='x11':ui_env.setdefault('QT_QPA_PLATFORM','xcb')
        with (directory/'pc-overlay.log').open('x', encoding='utf-8') as output:
            command=[python,str(root/'tools/pc_overlay.py'),'--directory',str(private)]
            if embedded:command.append('--embedded')
            process=subprocess.Popen(command,cwd=root,env=ui_env,stdout=output,stderr=subprocess.STDOUT,**host_process.group_options())
        # The game uses the menu as soon as the helper is running: its first start can take
        # longer than this wait (Qt WebEngine on Windows), and there is no other menu.
        deadline=time.monotonic()+12
        while process.poll() is None and time.monotonic()<deadline:
            if (private/'ready').is_file() and (private/'heartbeat').is_file():break
            time.sleep(0.05)
        if process.poll() is not None:raise RuntimeError('the HTML menu helper stopped; see pc-overlay.log')
        runtime['SKY_PC_OVERLAY_DIR']=str(private)
        runtime['SKY_PC_MENU_EMBEDDED']='1' if embedded else '0'
        status['active']='web' if (private/'ready').is_file() else 'starting'
    except (ImportError,ModuleNotFoundError,OSError,RuntimeError) as error:
        status['error']=str(error);print('PC menu:',error,file=sys.stderr,flush=True)
    (directory/'pc-overlay-status.json').write_text(json.dumps(status,indent=2)+'\n', encoding='utf-8')
    try:
        yield runtime
    finally:
        if process is not None and process.poll() is None:
            host_process.stop_group(process.pid)
            try:process.wait(timeout=3)
            except subprocess.TimeoutExpired:
                host_process.stop_group(process.pid,force=True)
                process.wait()
