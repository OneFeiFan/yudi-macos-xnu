"""Upgrade one bound guest. No OS replacement, partition operations or disk cloning."""
import io
import json
import re
import secrets
import subprocess
import tarfile

from yudi import (IDLE, KIT, ROOT, bind, check_release, match_disk, need, running_disk, save,
                  session_dir, sha, stage_archive, start, status, target, work_disk)
from updates import safe


def previous(record):
    other = dict(record, launcher=record['previous_sha'])
    need(target(other) == record['previous'], 'Unexpected previous release')
    return other


def slot(dev, record, mode):
    previous(record)
    target(record)
    key = session_dir(record).rsplit('-', 1)[-1]
    out = dev.helper('update-slot.sh', mode, record['launcher'], record['previous_sha'], key)
    need(f'YUDI_SLOT_OK {mode} {key}' in out, 'Incomplete default selection receipt')


def delta(archive, output, old):
    """Keep all files in the local rollback-independent archive, send only the difference."""
    with tarfile.open(archive) as source, tarfile.open(output, 'x:gz') as update:
        files = source.getmembers()
        hashes = dict()
        manifest = next(f for f in files if f.name.removeprefix('./') == 'sha256.installed')
        for line in source.extractfile(manifest).read().decode().splitlines():
            digest, name = line.split('  ', 1)
            need(safe(name) and name not in hashes and re.fullmatch('[a-f0-9]{64}', digest), 'Invalid release file')
            hashes[name] = digest
        reuse = []
        for item in files:
            name = item.name.removeprefix('./')
            if item.isdir():
                update.addfile(item)
                continue
            need(item.isfile() and safe(name) and name != 'COPY-FROM', 'Unexpected runtime path')
            if name in hashes and old.get(name) == hashes[name]:
                reuse.append(name)
            else:
                update.addfile(item, source.extractfile(item))
        plan = ''.join(n + '\n' for n in reuse).encode()
        meta = tarfile.TarInfo('COPY-FROM')
        meta.size, meta.mode = len(plan), 0o600
        update.addfile(meta, io.BytesIO(plan))
    return len(reuse)


def prepare(dev, app, state, fw, args):
    path = state/'session.json'
    need(app, 'Upgrade needs an installed app')
    live = running_disk(dev, fw, upgrade=True)
    if path.exists():
        record = json.loads(path.read_bytes())
        need(record.get('upgrade') and record['stage'] in ('bound','staged','upgrade-ready')
             and record['kit'] == sha(KIT/'SHA256SUMS') and record['serial'] == dev.serial
             and record['app'] == app and all(record.get(k) == v for k,v in live.items())
             and (not args.network_dns or record.get('dns') == args.network_dns),
             'Cannot resume this upgrade. Check the device, kit and state directory.')
        check_release(dev, previous(record))
        if record['stage'] != 'upgrade-ready':
            stage_archive(dev, record, path, state/'prepared')
            save(path,record,'upgrade-ready')
        else:
            check_release(dev, record)
        print('YUDI_UPGRADE_READY', target(record), 'Current guest and default unchanged.')
        return
    root = live['previous']
    prev = dev.shell(f'sha256sum {root}/start.sh', True).split()[0]
    record = dict(live, app=app, serial=dev.serial, upgrade=True, previous_sha=prev, kit=sha(KIT/'SHA256SUMS'),
                  dir='/data/local/tmp/yudi-kit-' + secrets.token_hex(10))
    check_release(dev, previous(record))
    # Legacy kit builds predate MACOS-BUILD. Accept only the known 26B123 KC.
    build = dev.shell(f'if test -f {root}/MACOS-BUILD; then cat {root}/MACOS-BUILD; fi', True)
    need(build == '26B123' or (not build and live['current'][1] ==
         'ab781cddd4b0c4c418f401ffe3ba7408af8a5b0ede69119d19034324c451068f'),
         'Incompatible or unknown macOS build. Upgrade does not change macOS.')
    old = {}
    for line in dev.shell(f'cat {root}/sha256.installed', True).splitlines():
        h, name = line.split('  ', 1)
        old[name] = h
    need([old.get(k) for k in ('guest/yudi-payload.img','firmware/kc.bin','firmware/trustcache.bin',
                               'firmware/trustcache-manifest.json')] == live['current'],
         'The live guest no longer matches the previous release')
    if not args.network_dns and 'network/dns' in old:
        import ipaddress
        policy = dev.shell(f'cat {root}/network/dns', True)
        args.network_dns = policy if policy == 'auto' else str(ipaddress.IPv4Address(policy))
    record['dns'] = args.network_dns
    out = state/'prepared'
    record['launcher'] = bind(None, fw, work_disk(record), record['inode'], app, out, args.network_dns, live=record)
    if record['launcher'] == prev:
        print('YUDI_ALREADY_CURRENT')
        return
    name = target(record).split('/')[-1] + '.tar.gz'
    full = out/'full.tar.gz'
    (out/name).rename(full)
    count = delta(full, out/name, old)
    record.update(archive=sha(out/name), full_sha=sha(full),
                  replace_guest=live['current'][0] != live['incoming'][0])
    print('YUDI_CHANGE', 'guest-bundle' if record['replace_guest'] else 'no-guest-write',
          'KC' if live['current'][1] != live['incoming'][1] else 'same-KC',
          'firmware' if live['current'][2:] != live['incoming'][2:] else 'same-firmware',
          'reused_files',count,'upload_bytes',(out/name).stat().st_size)
    match_disk(dev, record)
    dev.shell(f'umask 077; mkdir {session_dir(record)}')
    save(path,record,'bound')
    stage_archive(dev,record,path,out)
    save(path,record,'upgrade-ready')
    print('YUDI_UPGRADE_READY', target(record), 'Current guest and default unchanged.')


def stop(dev, record, requested):
    root = target(record)
    loaded = dev.shell('if test -d /sys/module/xnu; then echo live; fi', True)
    if loaded:
        need(requested, 'Save work and explicitly pass --shutdown-guest to stop this guest')
        answer = dev.helper('stop-guest.sh',root,work_disk(record))
        need('YUDI_GUEST_HALTED' in answer,'No clean halt')
    dev.shell(IDLE, True)


def install(dev, record):
    # The same verified guest transaction is used for forward and reverse changes.
    answer = dev.helper('install-kit-guest.sh',record['launcher'])
    need(re.search(r'(?m)^YUDI_GUEST_INSTALLED [a-f0-9]{32}$',answer), 'Missing guest transaction receipt')
    dev.shell(IDLE, True)


def rollback(dev, path, record, args):
    need(record['stage'] in ('holding','held','updating-guest','trial','starting','launched','started',
                             'confirming','committed','reverting'), 'No applied update to roll back')
    before = previous(record)
    check_release(dev,before)
    stop(dev,record,args.shutdown_guest)
    slot(dev,record,'reverse')
    save(path,record,'reverting')
    if record['replace_guest']:
        install(dev,before)
    slot(dev,record,'undo')
    save(path,record,'restored')
    print('YUDI_ROLLBACK_RESTORED',target(before))
    if not args.no_start:
        # The original launcher retains its own networking policy.
        before['dns'] = None
        start(dev,path.with_name('restored-boot.json'),before)


def run(dev, path, record, args):
    need(record.get('upgrade') and 'reuse' in record, 'Expected an upgrade session')
    before = previous(record)
    if args.action == 'rollback':
        return rollback(dev,path,record,args)
    check_release(dev,record)
    if args.action == 'confirm':
        need(record['stage'] in ('started','confirming') and args.confirmed_desktop and record.get('tag')
             and record.get('tag') == record.get('observed_tag'), 'Confirm an interactive desktop first')
        status(dev,record)
        save(path,record,'confirming')
        slot(dev,record,'commit')
        save(path,record,'committed')
        return
    need(args.action == 'apply' and record['stage']=='upgrade-ready','Expected a staged upgrade')
    check_release(dev,before)
    stop(dev,before,args.shutdown_guest)
    save(path,record,'holding')
    slot(dev,record,'hold')
    save(path,record,'held')
    if record['replace_guest']:
        save(path,record,'updating-guest')
        install(dev,record)
    save(path,record,'trial')
    if args.no_start:
        return
    try:
        start(dev,path,record)
    except (ValueError, subprocess.CalledProcessError):
        # Never replay writes or interrupt a live boot on missing ADB/frame receipts.
        try:
            dev.shell(IDLE, True)
        except subprocess.CalledProcessError:
            print('Uncertain boot. Selection held. Inspect the guest before rollback.')
            raise
        print('Launch failed before a guest was left running. Restoring the previous kit.')
        rollback(dev,path,record,args)
        raise
