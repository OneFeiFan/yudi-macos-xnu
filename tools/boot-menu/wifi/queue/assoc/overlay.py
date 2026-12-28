#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Generate a separate optional menu and verifier overlay. No installer changes."""
from hashlib import sha256
import argparse
import json
from pathlib import Path
import runpy
import shutil
import subprocess
import tempfile

HERE=Path(__file__).resolve().parent
ROOT=HERE.parents[4]
KIT='rec/tools/boot-menu'
POWER='power-wake/pair.py'
ROUTE='wifi/switch/menu/release.py'
LEAF='wifi/queue/assoc'
CHECK=runpy.run_path(str(HERE/'check.py'))
need=CHECK['need']


def digest(p):
    need(p.is_file() and p.resolve()==p.absolute(),'not a regular input '+str(p))
    return sha256(p.read_bytes()).hexdigest()


def save(p,data):
    p.write_text(json.dumps(data,sort_keys=True,indent=2)+'\n')


def swap(text,a,b):
    need(text.count(a)==1,'unexpected pairing implementation')
    return text.replace(a,b)


def project(installer,projection,guest,app,output):
    need(ROOT/'out' in output.parents and not output.exists() and not output.is_symlink(),
         'need a new directory in out')
    src=installer/KIT
    need(digest(src/POWER)=='bc76b95f44c3ef4f15ad955af8605cfc9d512130c980e92dee78549289b428ca'
         and digest(src/ROUTE)=='7d43c9651f40a9307b3c1a2be7490597ec6c37fb5ffb100f1ae93cd86a27169e'
         and digest(src/'wifi/switch/menu/family.lock.json')==
             '27a31470ba5a0186232119b2e484bf2fba8b0a58209bb19d857a3737d8b4be19',
         'unsupported installer or family')
    base=runpy.run_path(str(src/ROUTE))
    pair=runpy.run_path(str(src/POWER))
    desk=CHECK['verify'](guest,app,pair)
    record=base['projection'](projection)
    launch=base['LAUNCH']
    old=base['select']('projection',digest(projection/'switch.json'))
    need(old['schema']=='two-open-family-v1' and old['kc']==pair['family_lock']()['kc_sha256'],
         'expected family menu')
    output.parent.mkdir(parents=True,exist_ok=True)
    with tempfile.TemporaryDirectory(dir=output.parent) as temp:
        stage=Path(temp)/'stage'
        menu=stage/'projection'
        dest=stage/'updates'/KIT
        (dest/LEAF).mkdir(parents=True)
        (dest/POWER).parent.mkdir(parents=True)
        (dest/ROUTE).parent.mkdir(parents=True)
        for n in ('check.py','on.lock.json'):
            shutil.copyfile(HERE/n,dest/LEAF/n)
        for name in record['files']:
            (menu/name).parent.mkdir(parents=True,exist_ok=True)
            shutil.copy(projection/name,menu/name)
        runner=menu/launch
        runner.write_text(swap(runner.read_text(),old['kc'],desk['kc_sha256']))
        subprocess.run(['sh','-n',runner],check=True)
        record['checks']['KC']=desk['kc_sha256']
        record['files'][launch]=digest(runner)
        record['desktop']=CHECK['PIN']
        save(menu/'switch.json',record)
        profile=dict(schema='two-open-on-v1',station=old['station'],kc=desk['kc_sha256'],
                     launcher=digest(runner),projection=digest(menu/'switch.json'))
        extra=dest/LEAF/'menu.lock.json'
        save(extra,profile)
        # Project the real validation paths. Old locks, checks and dispatch stay active.
        text=swap((src/POWER).read_text(),'def desktop_lock(kc=None):',"""ON=runpy.run_path(str(MENU/'wifi/queue/assoc/check.py'))


def desktop_lock(kc=None):""")
        text=swap(text,"    patch = family_lock()","    if kc==ON['lock']()['kc_sha256']: return ON['desktop'](default)\n    patch = family_lock()")
        text=swap(text,"    if names == {'kc.bin','family.json'}:", """    if names == {'kc.bin','on.json'}:
        return ON['verify'](folder,app,globals())
    if names == {'kc.bin','family.json'}:""")
        text=swap(text,"family_lock()['kc_sha256']}.intersection(",
                  "family_lock()['kc_sha256'],ON['lock']()['kc_sha256']}.intersection(")
        (dest/POWER).write_text(text)
        text=swap((src/ROUTE).read_text(),'    return base, dict(base, **delta), dict(base, **family)',
                  """    path=MENU/'wifi/queue/assoc/menu.lock.json'
    require(digest(path)=='"""+digest(extra)+"""','changed supplemental menu')
    addition=json.loads(path.read_bytes())
    require(addition['station']==family['station'] and set(addition)==set(delta),'station drift')
    return base, dict(base, **delta), dict(base, **family), dict(base, **addition)""")
        text=swap(text,"    record = json.loads(data.read_bytes())",
                  """    if lock['schema']=='two-open-on-v1':
        pin=MENU/'wifi/queue/assoc/on.lock.json'
    record = json.loads(data.read_bytes())""")
        (dest/ROUTE).write_text(text)
        # Check exact original and derived projections with the updated validators.
        v=Path(temp)/'verify'/KIT
        need(not any(f.is_symlink() for f in src.rglob('*')),'linked portable input')
        shutil.copytree(src,v)
        shutil.copytree(dest,v,dirs_exist_ok=True)
        new=runpy.run_path(str(v/POWER))
        api=runpy.run_path(str(v/ROUTE))
        need(api['profiles']()[:-1]==base['profiles']() and api['projection'](menu)==record
             and api['projection'](projection)==base['projection'](projection)
             and new['desktop_pair'](guest,app)==new['desktop_lock'](profile['kc'])==desk,
             'projection mismatch')
        save(stage/'proof.json',dict(files={str(p.relative_to(dest)):digest(p)
             for p in dest.rglob('*') if p.is_file()},profile=profile,previous_profiles=3,
             installer_changed=False,deployable=False))
        stage.rename(output)
    return profile


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    for arg in ('installer','projection','guest','app','output'):
        parser.add_argument(arg,type=Path)
    print(json.dumps(project(**{k:v.resolve() for k,v in vars(parser.parse_args()).items()}),sort_keys=True))
