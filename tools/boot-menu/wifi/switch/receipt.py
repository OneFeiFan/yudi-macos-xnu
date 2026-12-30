# SPDX-License-Identifier: MIT
"""Read-only matching of archived REC switch receipts, never an image builder."""
import json
from pathlib import Path
import runpy

HERE = Path(__file__).resolve().parent
MENU = HERE.parents[1]
LAUNCH = 'system/bin/yudi-recovery.sh'
THEME = 'twres/pages/reboot.xml'
ARCHIVE = 'system/bin/yudi-files/Yudi-Exchange.zip'
WPA = 'rec-wifi/wpa_supplicant'


def require(value, reason):
    if not value:
        raise ValueError('Wi-Fi switch: '+reason)


def locked():
    return json.loads((HERE/'receipt.json').read_bytes())['release']


def profiles():
    table = json.loads((HERE/'receipt.json').read_bytes())
    base, delta, family = (table[k] for k in ('release', 'rescan', 'family'))
    require(set(delta)=={'kc','launcher','projection','schema','station'}, 'unexpected rescan profile')
    require(set(family)==set(delta) and family['station']==delta['station'],
            'unexpected family profile')
    return base, dict(base, **delta), dict(base, **family)


def select(field, value):
    matches = [p for p in profiles() if p[field]==value]
    require(len(matches)==1, 'unknown or ambiguous '+field)
    return matches[0]


def actions(theme, executable, ram, enabled):
    lock = locked()
    tokens = ['switch_scan','switch_previous','switch_next','switch_confirm']
    labels = ['YUDI_SWITCH_FIRST','YUDI_SWITCH_ADDRESS','YUDI_WIFI_LABEL',
              'YUDI_WIFI_DETAIL','YUDI_SWITCH_DECISION']
    # Clang folds individual string comparisons into instructions. Check
    # all four actions in the XML and pin the exact linked ELF below.
    markers = [s in executable for s in (b'yudi_switch_review',b'switch-check',b'switch-run')]
    pages = theme.findall(".//page[@name='yudi_switch_review']")
    require(armed(ram)==enabled, 'launcher differs')
    if not enabled:
        require(not pages and not any(markers) and ram.get(THEME)!=lock['theme'],
                'missing two-choice launcher')
        return []
    require(all(markers) and len(pages)==1 and ram.get(THEME)==lock['theme'] and
            ram.get('system/bin/recovery')==lock['recovery'] and
            ram.get(ARCHIVE)==lock['archive'], 'incomplete two-choice display')
    page = pages[0]
    require([n.text for n in page.findall(".//action[@function='yudiHost']")]==tokens[1:] and
            [n.text for n in page.findall("slider/action[@function='yudiHost']")]==tokens[-1:] and
            [n.text for n in page.findall('text/text') if (n.text or '').startswith('YUDI_')]==labels,
            'two-choice prompts or confirmation differ')
    return tokens


def armed(ram):
    return any(ram.get(LAUNCH)==p['launcher'] for p in profiles())


def binding(receipt, hashes, ram):
    """Run only on the final pair, after normal WLAN, power and file checks."""
    lock = locked()
    if not armed(ram):
        require('switch' not in receipt and all(hashes.get(WPA)!=p['station'] for p in profiles()) and
                ram.get(THEME)!=lock['theme'] and ram.get('system/bin/recovery')!=lock['recovery'],
                'switch components on the ordinary path')
        return False
    lock = select('launcher', ram[LAUNCH])
    desktop = runpy.run_path(str(MENU/'power-wake/pair.py'))['desktop_lock'](lock['kc'])
    require(receipt.get('switch')==lock and receipt.get('desktop')==desktop and
            receipt.get('kc_sha256')==hashes.get('firmware/kc.bin')==lock['kc']==desktop['kc_sha256'] and
            receipt.get('exchange',{}).get('finder')==ram.get(ARCHIVE)==lock['archive'] and
            receipt.get('wifi',{}).get('files',{}).get('wpa_supplicant')==hashes.get(WPA)==lock['station'] and
            ram.get(THEME)==lock['theme'] and ram.get('system/bin/recovery')==lock['recovery'],
            'incomplete switch pairing')
    return True
