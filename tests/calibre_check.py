"""
The plugin inside calibre, off-screen, with a configuration and library of its own, against the relay
in `wrangler dev`. test-driver/ is a second plugin that presses the buttons. calibre must not be running,
and no e-reader plugged in: calibre writes to those as soon as it sees them.

    python tests/calibre_check.py [folder for screenshots]
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import zipfile
from pathlib import Path

import load
import relay_check
from nickeldrop import client as c

sys.path.insert(0, str(load.ROOT))
import build  # noqa: E402

CALIBRE = Path(os.environ.get('CALIBRE_FOLDER') or (r'C:\Program Files\Calibre2' if os.name == 'nt' else '/opt/calibre'))
check = relay_check.check

PREFS = """
import sys
from calibre.utils.config import prefs
prefs['library_path'] = sys.argv[1]
from calibre.gui2 import dynamic, gprefs
dynamic.set('welcome_wizard_was_run', True)
for k in ('action-layout-toolbar', 'action-layout-context-menu'):
    gprefs[k] = tuple(gprefs[k]) + ('NickelDrop',)
# No devices: calibre would read and write an e-reader that's plugged in.
from calibre.customize.ui import config, device_plugins
config['disabled_plugins'] = {p.name for p in device_plugins(include_disabled=True)}
"""


def main():
    if os.name == 'nt' and b'calibre.exe' in subprocess.run(['tasklist'], capture_output=True).stdout:
        sys.exit('Close calibre first: only one can run.')
    if os.name == 'nt':
        for letter in 'ABCDEFGHIJKLMNOPQRSTUVWXYZ':
            if os.path.exists(f'{letter}:\\.kobo'):
                sys.exit(f'Unplug the Kobo ({letter}:) first.')
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as t:
        with relay_check.local_relay(Path(os.environ.get('NICKELDROP_RELAY') or load.ROOT.parent / 'relay').resolve()) as relay:
            run(Path(t), relay)
    print('All passed' if not relay_check.failed else f'{relay_check.failed} failed')
    sys.exit(bool(relay_check.failed))


def run(folder, relay):
    env = {**os.environ, 'CALIBRE_CONFIG_DIRECTORY': str(folder / 'config'), 'QT_QPA_PLATFORM': 'offscreen',
           'CALIBRE_OVERRIDE_LANG': 'en', 'CALIBRE_NO_DEFAULT_PROGRAMS': '1', 'CALIBRE_TEMP_DIR': str(folder),
           **({'QT_QPA_FONTDIR': r'C:\Windows\Fonts'} if os.name == 'nt' else {})}

    def tool(name, *args):
        p = subprocess.run([str(CALIBRE / name), *map(str, args)], env=env, capture_output=True, text=True, encoding='utf-8', errors='replace')
        if p.returncode:
            sys.exit(f'{name} {args}: {p.stdout}{p.stderr}')
        return p.stdout

    plugin, driver = build.build(folder / 'NickelDrop.zip'), folder / 'driver.zip'
    with zipfile.ZipFile(driver, 'w') as z:
        for f in (load.ROOT / 'test-driver').iterdir():
            if f.is_file():
                z.write(f, f.name)
    kobo = relay_check.Kobo(relay, c.Http())
    second = relay_check.Kobo(relay, c.Http())
    env['ND_TEST_RUN'] = json.dumps({'folder': str(folder), 'relay': relay, 'code': kobo.code(), 'code2': second.code(), 'device': kobo.id})
    tool('calibre-customize', '-a', plugin)
    tool('calibre-customize', '-a', driver)
    library = folder / 'library'
    library.mkdir()
    (folder / 'story.txt').write_text('Once upon a time.\n\nThe end.', 'utf-8')
    tool('ebook-convert', folder / 'story.txt', folder / 'story.epub', '--title', 'Łódź: a story?', '--authors', '村上')
    tool('ebook-convert', folder / 'story.txt', folder / 'other.azw3')
    tool('calibredb', 'add', '--with-library', library, folder / 'story.epub')
    tool('calibredb', 'add', '--with-library', library, '--title', '<b>other</b>', folder / 'other.azw3')
    (folder / 'prefs.py').write_text(PREFS, 'utf-8')
    tool('calibre-debug', '-e', folder / 'prefs.py', '--', library)
    left = tool('calibre-debug', '-c', 'from calibre.customize.ui import device_plugins; print("LEFT", len(list(device_plugins())))')
    if 'LEFT 0' not in left:
        sys.exit('calibre would still look for devices: ' + left)

    asked = []

    def allow():
        for k in (kobo, second):
            before = len(asked)
            while len(asked) == before:
                time.sleep(1)
                for s in k.signer.call('GET', '/sessions')['sessions']:
                    if s['state'] == 'pending':
                        asked.append(s)
                        time.sleep(2)  # meanwhile the window says to tap Allow
                        k.answer(s['id'], True)

    threading.Thread(target=allow, daemon=True).start()
    with open(folder / 'calibre.log', 'w+b') as log:
        p = subprocess.Popen([str(CALIBRE / 'calibre-debug'), '-g'],
                             env=env, stdin=subprocess.DEVNULL, stdout=log, stderr=log)
        try:
            p.wait(240)
        except subprocess.TimeoutExpired:
            if os.name == 'nt':
                subprocess.run(['taskkill', '/T', '/F', '/PID', str(p.pid)], capture_output=True)
            else:
                p.kill()
            try:
                p.wait(20)
            except subprocess.TimeoutExpired:
                check('calibre could be closed', False)
        log.seek(0)
        text = log.read().decode('utf-8', 'replace')
    if len(sys.argv) > 1:
        shots = Path(sys.argv[1])
        shots.mkdir(parents=True, exist_ok=True)
        for f in folder.glob('*.png'):
            shutil.copy(f, shots)
    done = folder / 'out.json'
    out = json.loads(done.read_text('utf-8')) if done.exists() else {}
    print(text[-3000:])
    print(json.dumps(out, indent=1))
    check('it ran to the end', out.get('done') is True)
    check('with its icon', out.get('icon') is True)
    check('on the toolbar', out.get('on_toolbar') is True)
    check('in the right-click menu', out.get('in_context_menu') is True)
    check('a bad relay address is refused', "isn't a relay address" in out.get('bad_relay', ''))
    check('a wrong code is refused', "isn't right" in out.get('wrong_code', ''))
    check('the Kobo was asked', bool(asked) and asked[0]['kind'] == 'desktop' and asked[0]['name'].startswith('calibre on '))
    check('the summary names what was not sent', '<b>other</b>: It has no file the Kobo can read.' in str(out.get('summary')))
    waiting = [w for w in kobo.list() if 'story' in w['name']]
    check('asked before sending it twice', 'already waiting' in str(out.get('again')))
    name = 'Łódź_ a story_ - 村上'
    check('the Sent window lists both', [r[0] for r in out.get('sent_window', [])[:3]].count(name + '.kepub.epub') == 2
          and out['sent_window'][0][3].startswith('Waiting for Kobo, 24 h left') and out['sent_window'][3] == '0 of 3 on your Kobo')
    check('one was taken back there; the cancelled one is gone too', [w['name'] for w in waiting] == [name + '.kepub.epub'])
    check('nothing half-sent stays listed', [t[:7] for t in out.get('after_cancel', [])] == ['Waiting'] * 2)
    check('an upload under way is not removable', out.get('uploading_removable') is False)
    check('says it was cancelled', out.get('after_cancel_bar', '').startswith('Cancelled'))
    check('one Kobo in the menu', out.get('menu') == ['Send to Kobo', '', 'Sent…', 'Connect a Kobo…', 'Settings…'])
    check('two Kobos in the menu, the first stays the default', out.get('menu_two', [])[1:3] ==
          ['Send to your Kobo Clara Colour (default)', 'Send to your Kobo Clara Colour (2)'])
    lines = ['Send to your Kobo Clara Colour via NickelDrop', 'Send to your Kobo Clara Colour (2) via NickelDrop']
    check('Send to device lists them first', out.get('device_menu_none') == [] and out.get('device_menu_first') == lines + [''])
    check('  also after calibre makes that menu anew', out.get('device_menu_rebuilt') == lines)
    check('  and they work without a device', out.get('device_menu_enabled') == [True] * 2 and out.get('device_menu_later') == [3, [True] * 2])
    check('offers to try again', 'Try again?' in str(out.get('unreachable')) and '&lt;' not in out['unreachable'][1])
    check('and that gets through', 'already waiting' in str(out.get('again_after_retry')))
    check('a format has to be ticked', out.get('none_ticked') is False and 'at least one' in str(out.get('no_formats')))
    check('settings are saved', out.get('saved') == [['KEPUB', 'PDF', 'EPUB'], False, 'your Kobo Clara Colour (2)'])
    check('the second Kobo got its books: KEPUB, then EPUB as set', sorted(w['name'] for w in second.list()) == [name + '.epub', name + '.kepub.epub'])
    check('the one that arrives is a KEPUB', bool(waiting) and b'kobo.js' in kobo.take(waiting[0]['id'])[1])
    check('disconnected on the relay too', all(k.signer.call('GET', '/sessions')['sessions'] == [] for k in (kobo, second)))
    check('a removed session can be forgotten', "doesn't accept calibre" in str(out.get('removed')))
    check('no errors in the log', 'Traceback' not in text)


if __name__ == '__main__':
    main()
