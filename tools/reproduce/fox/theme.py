#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Replay the fixed libfoxui_defaults.go configuration-time theme copy."""
import json
from pathlib import Path
import shutil
import sys


def stage(work):
    src = work/'inputs/bootable/recovery'
    soong = json.loads((work/'objects/soong/soong.twrp_yudi.variables').read_text())
    config, = [d for d in soong['VendorVars'].values() if 'TW_THEME' in d]
    fixed = dict(TW_THEME='portrait_hdpi', TW_CUSTOM_THEME='', TW_EXTRA_LANGUAGES='true',
                 TW_CUSTOM_BATTERY_POS='', TW_CUSTOM_CPU_POS='', TW_CUSTOM_CLOCK_POS='',
                 TW_STATUS_ICONS_ALIGN='')
    if any(config[k] != v for k,v in fixed.items()) or 'TW_THEME_VERSION' in (src/'variables.h').read_text():
        raise ValueError('unexpected theme configuration')
    theme = src/'gui/theme'
    dest = work/'objects/target/product/yudi/recovery/root/twres'
    dest.mkdir(parents=True)
    for sub in ('common','extra-languages'):
        for name in ('fonts', 'languages'):
            shutil.copytree(theme/sub/name, dest/name, dirs_exist_ok=True)
    shutil.copytree(theme/'portrait_hdpi', dest, dirs_exist_ok=True)
    # The hook ignores the optional common/portrait.xml if absent.
    if (theme/'common/portrait.xml').is_file():
        shutil.copy2(theme/'common/portrait.xml', dest/'portrait.xml')
    for name in ('splash.xml','ui.xml'):
        path = dest/name
        text = path.read_bytes().replace(b'{themeversion}', b'0')
        if name == 'ui.xml':
            for key in (b'battery_pos', b'cpu_pos', b'clock_12_pos', b'clock_24_pos'):
                text = text.replace(b'{' + key + b'}', b'0')
            text = text.replace(b'{statusicons_align}', b'%status_topalign_header_y%')
        path.write_bytes(text)
    print('Prepared',len(list(dest.rglob('*'))),'OrangeFox theme entries')


if __name__ == '__main__':
    stage(Path(sys.argv[1]))
