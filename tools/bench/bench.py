#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""The hosted macOS kernel with Apple's own drivers, in a virtual ARM machine.

  bench.py setup [tools|macos|linux|root|rec ...]   prepare out/bench, all stages by default
  bench.py run [wifi|input|share|disk|memory|sleep|sound|bluetooth|trackpad|usb ...]   build this checkout's drivers, boot and check
  bench.py where 0xfffffff0...                      name addresses of the last collection
"""
from hashlib import sha256, pbkdf2_hmac
from pathlib import Path
import json
import os
import re
import runpy
import shutil
import struct
import subprocess as sp
import sys
import uuid

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
WORK = Path(os.environ.get('BENCH_WORK', ROOT/'out/bench')).absolute()
DVM, LINUX, SHARE, KO = WORK/'dvm', WORK/'linux', WORK/'share', WORK/'ko'
XNU = ROOT/'source/xnulinux'
NATIVE = ROOT/'tools/boot-menu/wifi/native'
AUDIO = ROOT/'tools/boot-native/audio-owner'
STOCK_SHA = '01332067965f721b7e6984348510b717ff346d253d7639212dcd9f6c6161afaf'  # 26B123
DVM_URL, DVM_REV = 'https://github.com/Droid-VM/macOS-DroidVM.git', 'abe33e0f0c7e36de2bee5d0b0ccc720104ea1fd5'
FKI_URL = 'https://codeload.github.com/OneFeiFan/gki-kernel-5.10-xiaomi-pad6max/tar.gz/'
CLT = 'https://swcdn.apple.com/content/downloads/14/48/052-59890-A_I0F5YGAY0Y/p9n40hio7892gou31o1v031ng6fnm9sb3c/CLTools_Executables.pkg'
NET_REV = 'IONetworkingFamily-188'
SCENARIOS = ('wifi', 'input', 'share', 'disk', 'memory', 'sleep', 'sound', 'bluetooth', 'trackpad', 'usb')
NEED = {'clang-21': 'clang-21 lld-21 llvm-21 (apt.llvm.org)', 'aarch64-linux-gnu-gcc': 'gcc-aarch64-linux-gnu',
        'qemu-system-aarch64': 'qemu-system-arm', 'mkfs.hfsplus': 'hfsprogs', 'cmake': 'cmake ninja-build', 'autoreconf': 'autoconf automake libtool',
        'unifdef': 'unifdef', 'tcsh': 'tcsh', 'pax': 'pax', '7z': 'p7zip-full', 'bison': 'bison', 'flex': 'flex', 'cpio': 'cpio', 'go': 'golang',
        'rcodesign': 'rcodesign (github.com/indygreg/apple-platform-rs)', 'dpkg-deb': 'dpkg', 'curl': 'curl'}
CROSS = dict(ARCH='arm64', CROSS_COMPILE='aarch64-linux-gnu-')


def die(why):
    sys.exit('bench: '+str(why))


def sh(command, cwd=None, log=None, **env):
    env = dict(os.environ, **env)
    env['PATH'] += ':/usr/lib/llvm-21/bin'
    r = sp.run(['bash', '-ec', command], cwd=cwd, env=env, stdout=sp.PIPE, stderr=sp.STDOUT)
    text = r.stdout.decode(errors='replace')
    if log:
        (WORK/log).write_text(text)
    if r.returncode:
        die(command[:200]+'\n'+text[-3000:])
    return text


def digest(p):
    return sha256(Path(p).read_bytes()).hexdigest()


def once(name, function):
    stamp = WORK/'stamps'/name
    if not stamp.exists():
        print('bench: '+name, flush=True)
        function()
        stamp.parent.mkdir(exist_ok=True)
        stamp.touch()


# ---- setup -----------------------------------------------------------------
def tools():
    os.environ['PATH'] += ':/usr/lib/llvm-21/bin'
    missing = [v for k, v in NEED.items() if not shutil.which(k)]
    if missing:
        die('install: '+', '.join(missing)+', then also: libbsd-dev uuid-dev')


def hosted_patches():
    """What vm-xnu-rebuild.sh applies, and the tablet's segmented memory."""
    text = (XNU/'scripts/vm-xnu-rebuild.sh').read_text()
    steps = text[text.index('P="$src/xnu-patches"'):text.index('if [ "${YUDI_FKI_LOANS:-0}"')]
    tree = DVM/'out/k27/xnu'
    sh(f'src={XNU}; T={tree}\n'+steps, XNU_HOST_EVENTS='1')
    for p in ('0001-linux64-exclude-unowned-ranges', '0002-linux64-host-pages-in-holes', 'guest-service'):
        sh(f'git apply {XNU}/fki-memory/{p}.patch', tree)
    for h in ('loan.h', 'guest-loan.h', 'guest-exchange.h', 'guest-service.h'):
        shutil.copy(XNU/'fki-memory'/h, tree/'EXTERNAL_HEADERS/linux64')


def runtime():
    """Only the kernel-extension runtime out of Apple's command line tools."""
    import lzma
    pkg, out = WORK/'clt.pkg', DVM/'toolchains/linux/appleclang/apple-tools'
    out.mkdir(parents=True, exist_ok=True)
    sh(f'curl -fsS -o {pkg} {CLT}')
    with pkg.open('rb') as f:
        f.seek(130201)
        if f.read(4) != b'pbzx':
            die('unexpected layout of the command line tools')
        flags, = struct.unpack('>Q', f.read(8))
        p = sp.Popen(['cpio', '-id', '--no-absolute-filenames', '--quiet', '*libclang_rt.cc_kext*'], cwd=out, stdin=sp.PIPE)
        while flags & 0x1000000:
            flags, n = struct.unpack('>QQ', f.read(16))
            d = f.read(n)
            p.stdin.write(lzma.decompress(d) if d.startswith(b'\xfd7zXZ\0') else d)
        p.stdin.close()
        p.wait()
    pkg.unlink()


def build_xnu():
    sh('bash k27/build-kernel27.sh', DVM, 'xnu.log', JOBS=str(os.cpu_count()), XNU_VIRTUAL_TIMER_ONLY='1')


def macos():
    stock = Path(os.environ.get('STOCK', ''))
    if not (DVM/'out/kc/kc27.bin').exists() and (not stock.is_file() or digest(stock) != STOCK_SHA):
        die('set STOCK to the decompressed kernel collection of 26B123')
    once('dvm', lambda: sh(f'git init -q {DVM}; cd {DVM}; git fetch -q --depth 1 {DVM_URL} {DVM_REV}; git checkout -q FETCH_HEAD'))
    sys.path.insert(0, str(DVM/'scripts'))
    before = os.getcwd()
    os.chdir(DVM)
    g = runpy.run_path(str(DVM/'scripts/setup-env.py'), run_name='env')['toolchain'].__globals__
    lock, run, jobs = g['LOCK'], g['run'], str(os.cpu_count())
    g['X'].mkdir(parents=True, exist_ok=True)
    linux, sdk, sources = DVM/lock['toolchain']['linux'], DVM/lock['toolchain']['sdk'], DVM/'toolchains/linux-sources'
    tool = g['COMPAT']/'scripts/setup-linux.py'
    once('sdk-ios', lambda: g['git_pinned'](lock['git']['ios-sdks']))
    once('ld64', lambda: (run(sys.executable, tool, 'fetch', '--sources', sources), run(
        sys.executable, tool, 'build', '--sources', sources, '--sdk', sdk, '--output', linux, '--llvm-bin', lock['host']['llvm']['bin'], '--jobs', jobs)))

    def wrappers():
        bin26 = linux/'bin26'
        bin26.mkdir(exist_ok=True)
        for name in ('xcrun', 'target-clang', 'target-clang++', 'target-iig', 'plutil', 'ditto'):
            if not (bin26/name).is_symlink():
                (bin26/name).symlink_to(g['COMPAT']/'linux/darwin-tool.py')
        c, st = json.loads((linux/'bin/linux-toolchain.json').read_text()), json.loads((sdk/'SDKSettings.json').read_text())
        c.update(lock['toolchain']['bin26'], sdk=str(sdk), sdk_version=st['Version'], sdk_settings_sha256=digest(sdk/'SDKSettings.json'))
        (bin26/'linux-toolchain.json').write_text(json.dumps(c, indent=2)+'\n')
        archive = g['download'](lock['downloads']['macosx-sdk'])
        sh(f"tar -C {DVM}/toolchains/sdks -xf {archive} --wildcards '*/SDKSettings.*' '*/Kernel.framework/*' '*/usr/include/TargetConditionals.h' '*/usr/include/Availability*'")
        Path(archive).unlink()
    once('wrappers', wrappers)

    def tree():
        for name in ('refer-libdispatch', 'refer-libplatform', 'refer-AvailabilityVersions', 'ArmCpu', 'ArmDTPlatform'):
            g['git_pinned'](lock['git'][name])
        for name in ('ArmCpu', 'ArmDTPlatform'):
            (g['X']/'un/build/platform-12377-arm64e'/name).mkdir(parents=True, exist_ok=True)
        g['kernel_tree'](), g['gunyah_mk'](), g['inc_hid']()
    once('xnu-source', tree)
    once('xnu-headers', lambda: g['fakeroot'](g['X']/'fakeroot', int(jobs)))
    once('kdk', lambda: (g['kdk'](), shutil.rmtree(g['X']/'kdk-cache', ignore_errors=True)))
    once('runtime', runtime)
    once('hosted-patches', hosted_patches)

    def kernel():
        (DVM/'out/kc').mkdir(parents=True, exist_ok=True)
        if stock.is_file():
            shutil.copy(stock, DVM/'out/kc/kc27.bin')
        build_xnu()
        sh('python3 k27/kc27-layout.py out/kc/kc27.bin out/k27/kernel-k27.macho --write k27/segaddrs.sh', DVM)
        build_xnu()
        for p in ('kc-compact-prelink', 'kc-preserve-checks'):
            sh(f'patch -s -p1 --forward < {XNU}/scripts/{p}.patch', DVM)
    once('xnu', kernel)

    def headers():
        net, inc = DVM/'out/k27'/NET_REV, DVM/'out/k27/netinc'
        if not net.exists():
            sh(f'git clone -q --depth 1 --branch {NET_REV} https://github.com/apple-oss-distributions/IONetworkingFamily.git {net}')
        (inc/'IOKit').mkdir(parents=True, exist_ok=True)
        mac = DVM/'toolchains/sdks/MacOSX26.1.sdk'
        kernel_headers = mac/'System/Library/Frameworks/Kernel.framework/Headers'
        links = {'IOKit/network': net, 'HIDDriverKit': kernel_headers/'HIDDriverKit',
                 'TargetConditionals.h': mac/'usr/include/TargetConditionals.h',
                 **{'IOKit/'+d: kernel_headers/'IOKit'/d for d in ('hid', 'hidsystem', 'hidevent', 'graphics', 'storage')}}
        for name, to in links.items():
            if not to.exists():
                die(f'{to} is missing')
            (inc/name).unlink(missing_ok=True)
            (inc/name).symlink_to(to)
    once('driver-headers', headers)
    once('iokit-calls', iokit)
    os.chdir(before)


def iokit():
    """User-side stubs of the kernel's own interface definitions."""
    out = WORK/'mig'
    out.mkdir(exist_ok=True)
    xnu, sdk = DVM/'out/k27/xnu/osfmk', DVM/'toolchains/sdks/ios-sdks/iPhoneOS26.5.sdk'
    for d in ('device/device', 'mach/mach_host'):
        b = d.split('/')[1]
        sh(f'clang-21 --target=arm64-apple-ios26.0 -E -x c -DIOKIT=1 -D__MACH30__ -DTARGET_OS_OSX=1 -DMACH_USER -I{xnu} -isysroot {sdk} {xnu}/{d}.defs > {b}.i; '
           f'{DVM}/toolchains/linux/toolchain/bin/migcom -user {b}User.c -header {b}.h -server /dev/null -sheader /dev/null < {b}.i', out)
    if not (WORK/'hfsplus').exists():
        sh(f'rm -rf hp; git clone -q --depth 1 https://github.com/planetbeing/libdmg-hfsplus.git hp; cd hp; '
           f'cmake -DCMAKE_POLICY_VERSION_MINIMUM=3.5 . ; make hfsplus; cp hfs/hfsplus {WORK}/hfsplus', WORK)


def linux():
    def source():
        rev = os.environ.get('BENCH_FKI') or json.loads((ROOT/'manifests/native-rec.json').read_text())['fki']
        LINUX.mkdir(parents=True, exist_ok=True)
        skip = ' '.join(f"--exclude='*/{d}/*'" for d in (
            'Documentation', 'tools/testing', 'arch/x86', 'arch/arm', 'arch/powerpc', 'arch/mips', 'arch/s390', 'arch/sparc', 'drivers/gpu/drm/amd'))
        sh(f'curl -fsSL {FKI_URL}{rev} | tar -xz -C {LINUX} --strip-components=1 {skip}')
    once('linux-source', source)
    tree = LINUX/'source' if (LINUX/'source').is_dir() else LINUX
    once('linux-config', lambda: sh(f'sh {HERE}/linux/config.sh {tree}'))
    once('linux', lambda: sh(f'make -j{os.cpu_count()} Image; make modules_prepare; [ -f Module.symvers ] || cp vmlinux.symvers Module.symvers', tree, 'linux.log', **CROSS))


def root():
    def base():
        out, apt = SHARE/'root', WORK/'apt'
        shutil.rmtree(out, ignore_errors=True)
        out.mkdir(parents=True)
        at = 'http://cdimage.ubuntu.com/ubuntu-base/releases/24.04/release/'
        name = sorted(set(re.findall(r'ubuntu-base-24\.04[.\d]*-base-arm64\.tar\.gz', sh('curl -fsSL '+at))))[-1]
        sh(f'curl -fsSL {at}{name} | tar -xz -C {out}')
        for d in ('lists', 'cache/archives/partial'):
            (apt/d).mkdir(parents=True, exist_ok=True)
        (apt/'sources.list').write_text(''.join(f'deb [arch=arm64 trusted=yes] http://ports.ubuntu.com/ubuntu-ports {s} main universe\n' for s in ('noble', 'noble-updates')))
        o = ' '.join(f'-o {x}' for x in ('APT::Architecture=arm64', 'APT::Architectures::=arm64', f'Dir::Etc::sourcelist={apt}/sources.list', 'Dir::Etc::sourceparts=-',
                                        f'Dir::State::lists={apt}/lists', f'Dir::Cache={apt}/cache', f'Dir::State::status={out}/var/lib/dpkg/status'))
        sh(f'apt-get {o} update; apt-get {o} install -y --no-install-recommends --download-only '
           'mksh iproute2 iptables hostapd iw ethtool libslirp0 busybox-static tcpdump kmod')
        # Real files in place of links, whatever the extraction made of those.
        sh(f'for d in {apt}/cache/archives/*.deb; do dpkg-deb -x "$d" .; done; rm -rf {apt} usr/share/doc usr/share/man usr/share/locale; mkdir -p bin sbin bench; '
           'for n in sh:usr/bin/dash mksh:usr/bin/mksh busybox:usr/bin/busybox ip:usr/bin/ip; do f=${n#*:}; [ -s "$f" ] && [ ! "$f" -ef "bin/${n%%:*}" ] && cp --remove-destination "$f" "bin/${n%%:*}"; done; '
           'for n in iptables iptables-restore iptables-save; do cp --remove-destination usr/sbin/xtables-legacy-multi usr/sbin/$n; done', out)
    once('root', base)


def rec():
    station = Path(os.environ.get('STATION', '')).absolute()
    out = SHARE/'rec'

    def build():
        if not (station/'sys').is_dir():
            die('set STATION to the folder made by tools/boot-menu/wifi/build.sh')
        out.mkdir(parents=True, exist_ok=True)
        cli = WORK/'cli'
        shutil.rmtree(cli, ignore_errors=True)
        shutil.copytree(station/'wpa', cli, symlinks=True)
        sh("make clean; sed -i '/CONFIG_READLINE/d' .config; CFLAGS='-O1 -w' LDFLAGS=-static make CC=aarch64-linux-gnu-gcc wpa_cli", cli/'wpa_supplicant')
        shutil.copy(cli/'wpa_supplicant/wpa_cli', out/'real_cli')
        shutil.rmtree(cli)
    once('rec-cli', build)


# ---- run -------------------------------------------------------------------
def keep():
    rows = [x for f in (DVM/'configs/kc-keep.txt', XNU/'xnu-patches/kc-keep-extra.txt') for x in f.read_text().split('\n') if x and x[0] != '#']
    di = next(x for x in (DVM/'k27/try.sh').read_text().splitlines() if x.startswith('DI_KEXTS="')).split('"')[1].split()
    return rows+di


def kext(name, source, spec, *flags):
    folder = WORK/'kexts'
    folder.mkdir(exist_ok=True)
    sh(f'python3 scripts/build-native-kext.py {name} {source} -I {DVM}/out/k27/netinc -I {XNU}/kexts/include {" ".join(flags)} --obj k27-obj', DVM)
    spec = dict(spec, objects=str(DVM/spec['objects']))
    (folder/(name+'.json')).write_text(json.dumps(spec))
    return folder/(name+'.json')


def drivers():
    out = []
    for name in ('XnuCPU', 'XnuDisk', 'XnuEAN', 'XnuEthernet', 'XnuInput'):
        src = XNU/'kexts'/name
        out.append(kext(name, src/(name+'.cpp'), json.loads((src/(name+'.json')).read_text()),
                        *(('-I', str(src), '-D', 'YUDI_REC_PEN=1') if name == 'XnuInput' else ())))
    return out


def listener():
    spec = json.loads((XNU/'kexts/XnuInput/XnuInput.json').read_text())
    spec.pop('vtable')
    spec.update(name='BenchTap', bundle='org.xnulinux.driver.BenchTap', objects='out/x12377/native-kexts/BenchTap/objects.json', personalities={
        'BenchTap': dict(CFBundleIdentifier='org.xnulinux.driver.BenchTap', IOClass='BenchTap', IOProviderClass='IOHIDEventService', IOMatchCategory='BenchTap'),
        'BenchPower': dict(CFBundleIdentifier='org.xnulinux.driver.BenchTap', IOClass='BenchPower', IOProviderClass='IOPMPowerSource', IOMatchCategory='BenchPower'),
        'BenchSleep': dict(CFBundleIdentifier='org.xnulinux.driver.BenchTap', IOClass='BenchSleep', IOProviderClass='IOResources', IOResourceMatch='IOKit', IOMatchCategory='BenchSleep')})
    return kext('BenchTap', HERE/'guest/BenchTap.cpp', spec)


def sound_driver():
    src = XNU/'kexts/XnuShm'
    return kext('XnuShm', src/'XnuShm.cpp', json.loads((src/'XnuShm.json').read_text()), '-I', str(AUDIO), '-I', str(XNU/'xnu-patches/include'))


def bluetooth_driver():
    src = XNU/'kexts/XnuBluetooth'
    return kext('XnuBluetooth', f"{src/'XnuBluetooth.cpp'} {src/'QbtTty.c'}", json.loads((src/'XnuBluetooth.json').read_text()), '-I', str(src), '-I', str(XNU/'xnu-patches/include'))


def usb_driver():
    src = XNU/'kexts/XnuUsb'
    return kext('XnuUsb', f"{src/'XnuUsb.cpp'} {src/'channel.cpp'}", json.loads((src/'XnuUsb.json').read_text()), '-I', str(src), '-I', str(XNU/'xnu-patches/include'))


def usb_stick():
    """32 MiB, each word says where it is."""
    import array
    words = array.array('I', bytes(32 << 20))
    for m in range(1, 17):
        base = m << 20
        words[base//4:base//4+(1 << 18)] = array.array('I', [(base+i*4*2654435761) & 0xffffffff for i in range(1 << 18)])
    words[:3] = array.array('I', b'BENCH STICK\0')
    (SHARE/'stick').write_bytes(words.tobytes())


def pad_frames():
    """Two fingers that move apart, then a click with one."""
    out = SHARE/'pad'
    shutil.rmtree(out, ignore_errors=True)
    out.mkdir()
    e = lambda c, v: struct.pack('<HHI', 0x5952, c, v)
    (out/'hello').write_bytes(e(0x4000, 2880 | 1800 << 16))
    frames = [(((3, 1300-20*i, 900), (4, 1500+20*i, 900)), 0) for i in range(45)]+[((), 0)]+[(((5, 1440, 600),), int(3 < i < 9)) for i in range(15)]+[((), 0)]
    for i, (fingers, button) in enumerate(frames):
        (out/f'frame-{i:03}').write_bytes(b''.join(e(n, x | y << 16) for n, x, y in fingers)+e(0x8000 | button, 1000+10*i))


def sound_check(pcm):
    """Every frame of both runs, in order, once. The fade is undone by looking at where it has ended."""
    got = list(struct.iter_unpack('<2h', pcm))
    s16 = lambda v: (v+32768) % 65536-32768
    problems, first = [], 0
    for run, n in ((1, 72000), (2, 24000)):
        want = [(s16(f*7+run), s16(f >> 4 ^ 0x55aa)) for f in range(first, first+n)]
        part, got = got[:n], got[n:]
        bad = sum(a != b for a, b in zip(part[9600:], want[9600:]))
        if len(part) != n or bad:
            problems.append(f'run {run}: {len(part)} of {n} frames, {bad} wrong')
        first += n
    return problems+([f'{len(got)} frames too many'] if got else [])


def wifi_driver(specs):
    """The station driver takes the place of XnuEthernet, as in pair.py."""
    out = ROOT/'out/bench-wifi'
    shutil.rmtree(out, ignore_errors=True)
    kit, work = out/'kit', out/'work'
    (kit/'drivers').mkdir(parents=True)
    work.mkdir()
    for f in specs:
        shutil.copy(f, kit/'drivers')
    shutil.copy(XNU/'kexts/XnuEthernet/XnuEthernet.json', kit/'drivers')
    for name, to in (('out', DVM/'out'), ('scripts', DVM/'scripts'), ('kernel-k27.macho', DVM/'out/k27/kernel-k27.macho')):
        (kit/name).symlink_to(to)
    (kit/'kernel.json').write_text(json.dumps(dict(drivers=[f.stem for f in specs], keep=keep(), stock_sha256=STOCK_SHA)))
    folder = runpy.run_path(str(NATIVE/'stage.py'))['guest'](out/'tree')
    try:
        runpy.run_path(str(folder/'controller-abi.py'))['compile_probe'](
            kit, DVM/'out/kc/kc27.bin', DVM, DVM/'out/k27'/NET_REV, work, skywalk=True)
    except ValueError as e:  # it counts the tablet's display and GPU drivers as well
        if 'expected eight drivers' not in str(e):
            raise
    return [f if f.stem != 'XnuEthernet' else work/'probe.json' for f in specs]


def link(specs, *extra):
    out = WORK/'kc.bin'
    sh(f'python3 -B {NATIVE}/nfs-layout.py out/kc/kc27.bin out/k27/kernel-k27.macho {out} --keep {" ".join(keep())} '
       f'com.apple.filesystems.nfs com.apple.kext.triggers {" ".join(extra)} --native {" ".join(map(str, specs))}', DVM, 'kc.log', PYTHONPATH='scripts')
    (SHARE/'fw').mkdir(parents=True, exist_ok=True)
    shutil.copy(out, SHARE/'fw/kc.bin')


def host_modules():
    """xnu.ko with the memory, console and Wi-Fi channel patches of the tablet."""
    tree = LINUX/'source' if (LINUX/'source').is_dir() else LINUX
    shutil.rmtree(KO, ignore_errors=True)
    src = KO/'xnulinux'
    for d in ('xnu-ko', 'xnu-patches', 'fki-memory'):
        shutil.copytree(XNU/d, src/d)
    for h in ('shared_scanout.h', 'iosurface_import.h'):
        shutil.copy(XNU/h, src)
    ko, out = src/'xnu-ko', ROOT/'out/bench-rec'
    for h in (XNU/'fki-memory').glob('*.h'):
        shutil.copy(h, ko)
    shutil.rmtree(out, ignore_errors=True)
    channel = Path(runpy.run_path(str(NATIVE/'stage.py'))['rec'](out/'tree'))
    wifi = ROOT/'tools/boot-menu/wifi'
    for p in (XNU/'fki-memory/xnu-ko.patch', XNU/'fki-memory/host-service.patch', XNU/'fki-memory/sleep-input.patch', wifi/'scan-host.patch', wifi/'after-disk.patch'):
        sh(f'patch -s --batch --fuzz=0 -p1 -d {ko} -i {p}')
        if p.name == 'scan-host.patch':
            for h in ('scan-abi.h', 'scan-slot.h', 'scan-host.h', 'leave-slot.h'):
                shutil.copy(channel/h, ko)
            if os.environ.get('BENCH_RUSH'):
                # Eight busy processors, where this machine has one at a time: for 0.6 s in
                # every 5 no report of the station gets through, as if REC had lost the race
                # for the slot or was not scheduled. That costs one heartbeat or two.
                text, at = (ko/'scan-host.h').read_text(), '        err = yw_station_publish('
                if text.count(at) != 1:
                    die('no place for the lost reports')
                lose = '        if (bench_lose == 2 || (bench_lose && fki_counter() * 10 / fki_counter_frequency() % 50 < 6)) { yw_leave(); return -EAGAIN; }\n'
                param = 'static unsigned int bench_lose = 1;   // 2: all of them\nmodule_param(bench_lose, uint, 0600);\n'
                op = 'static ssize_t yw_write('
                (ko/'scan-host.h').write_text(text.replace(at, lose+at).replace(op, param+op))
    for h in ('audio-abi.h', 'audio-state.h', 'audio-host.h'):
        shutil.copy(AUDIO/h, ko)
    sh(f'patch -s --batch --fuzz=0 -p1 -d {ko} -i {AUDIO}/audio-host.patch')
    shutil.copy(XNU/'kexts/include/wire-abi.h', ko)
    sh(f'{sys.executable} -IB {XNU}/fki-memory/wire-host.py {ko}/xnu_main.c')
    stub = KO/'stub'
    stub.mkdir()
    shutil.copy(HERE/'linux/stub.c', stub)
    (stub/'Makefile').write_text('obj-m := stub.o\n')
    for folder, name in ((ko, 'xnu.ko'), (stub, 'stub.ko')):
        sp.run(['make', '-C', tree, f'M={folder}', 'KBUILD_MODPOST_WARN=1', 'modules'], env=dict(os.environ, **CROSS), stdout=sp.DEVNULL, stderr=sp.DEVNULL)
        if not (folder/name).exists():
            die(name+' was not built')
        shutil.copy(folder/name, SHARE)


def rec_programs(which):
    rec, station = SHARE/'rec', os.environ.get('STATION')
    if which == 'share':
        tmp = WORK/'share-host'
        shutil.rmtree(tmp, ignore_errors=True)
        shutil.copytree(ROOT/'tools/boot-menu/rec-tools/host', tmp)
        shutil.copy(HERE/'linux/share.go.in', tmp/'bench.go')
        sh(f'go build -trimpath -o {SHARE}/share-bench .', tmp, CGO_ENABLED='0', GOOS='linux', GOARCH='arm64')
    if which != 'wifi':
        return
    if not station:
        die('set STATION to the folder made by tools/boot-menu/wifi/build.sh')
    station = Path(station).absolute()
    out, net = ROOT/'out/bench-station', WORK/'net'
    shutil.rmtree(out, ignore_errors=True)
    shutil.rmtree(net, ignore_errors=True)
    runpy.run_path(str(NATIVE/'build.py'))['wpa'](station, out)
    sh(f'{sys.executable} -IB {ROOT}/tools/boot-menu/share/stage.py {net}')
    lib, usr = SHARE/'root/usr/lib/aarch64-linux-gnu', station/'sys/usr'
    slirp = next(lib.glob('libslirp.so.0.*'))
    inc = [net, ROOT/'tools/boot-menu/files', usr/'include', usr/'include/aarch64-linux-gnu', usr/'include/slirp',
           *(p for p in (usr/'include/glib-2.0', usr/'lib/aarch64-linux-gnu/glib-2.0/include') if p.is_dir())]
    sh('aarch64-linux-gnu-gcc -O2 -w -fPIE -pie -DYUDI_REC_RESOLVER -DYUDI_WIFI_ROUTE=1 '+' '.join(f'-I{i}' for i in inc) +
       f' {net}/xnu_net.c {slirp} -Wl,--allow-shlib-undefined -o {rec}/xnu-net')
    for f in ('link.sh', 'lease.sh', 'wpa_supplicant'):
        shutil.copy(out/f, rec)
    shutil.copy(net/'guest.sh', rec)


def cdhash(path):
    d = path.read_bytes()
    n, o = struct.unpack_from('<I', d, 16)[0], 32
    for _ in range(n):
        c, s = struct.unpack_from('<2I', d, o)
        if c == 0x1d:
            off, = struct.unpack_from('<I', d, o+8)
            break
        o += s
    for i in range(struct.unpack_from('>I', d, off+8)[0]):
        t, x = struct.unpack_from('>2I', d, off+12+i*8)
        if (t == 0 or 0x1000 <= t < 0x1006) and d[off+x+37] == 2:  # the code directory with SHA-256 is the one that counts
            return sha256(d[off+x:off+x+struct.unpack_from('>I', d, off+x+4)[0]]).digest()[:20]
    die('unsigned program')


def guest(name):
    """The first process, on a RAM disk with its hash in the trust cache."""
    out, fw = WORK/'guest', SHARE/'fw'
    out.mkdir(exist_ok=True)
    fw.mkdir(parents=True, exist_ok=True)
    src, mig, sdk = HERE/'guest', WORK/'mig', DVM/'toolchains/sdks/ios-sdks/iPhoneOS26.5.sdk'
    cc = 'clang-21 --target=arm64-apple-ios26.0 -O1 -fno-builtin -fno-stack-protector'
    for f in (src/'mem.c', src/'iokit.c', mig/'deviceUser.c', mig/'mach_hostUser.c'):
        sh(f'{cc} -isysroot {sdk} -w -DIOKIT=1 -D_FORTIFY_SOURCE=0 -I{src} -I{mig} -c {f} -o {out}/{f.stem}.o')
    pmk = lambda word: ','.join(map(str, pbkdf2_hmac('sha1', word, b'BenchWpa', 4096, 32)))
    sh(f"{cc} -ffreestanding -nostdlib -Wall -Wno-unused-function -DPMK_GOOD='{pmk(b'benchsecret')}' -DPMK_BAD='{pmk(b'wrongsecret')}' "
       f"-DPRIVATE={os.environ.get('BENCH_PRIVATE', '1')} -DWATCH={os.environ.get('BENCH_WATCH', '18')} -DWANT={os.environ.get('BENCH_WANT', '1600')}{' -DNAP -DREJOIN=0' if os.environ.get('BENCH_NAP') else ''}{' -DRUSH -DREJOIN=0' if os.environ.get('BENCH_RUSH') else ''} -I{src} -c {src}/{name}.c -o {out}/init.o")
    sh(f'{DVM}/toolchains/linux/toolchain/bin/aarch64-apple-darwin-ld -arch arm64 -static -e start -dead_strip -platform_version ios 26.0 26.0 '
       f'-adhoc_codesign -o init init.o mem.o iokit.o deviceUser.o mach_hostUser.o; '
       f'rcodesign sign --entitlements-xml-path {src}/ent.plist --binary-identifier com.apple.bench init', out)
    image = fw/'root.img'
    with image.open('wb') as f:
        f.truncate(24 << 20)
    sh(f'mkfs.hfsplus -v root {image}')
    for a in [('mkdir', d) for d in ('/dev', '/private', '/private/var', '/private/tmp', '/System', '/usr', '/sbin')]+[
            ('add', str(out/'init'), '/sbin/launchd'), ('chmod', '100755', '/sbin/launchd')]:
        sp.run([WORK/'hfsplus', image, *a], check=True, stdout=sp.DEVNULL)
    (fw/'root.img.tc').write_bytes(struct.pack('<I', 1)+uuid.uuid4().bytes+struct.pack('<I', 1)+cdhash(out/'init')+bytes([2, 0]))


def input_events():
    """What the display writes for keys, mouse, touchpad and pen (YudiPenWire.h)."""
    out = SHARE/'input'
    out.mkdir(exist_ok=True)
    e = lambda t, c, v: struct.pack('<HHi', t, c, v)
    syn = e(0, 0, 0)

    def pen(n, x, y, p, tx, ty, flags, distance):
        return b''.join(struct.pack('<HHI', 0x5950, i << 14 | n, v) for i, v in enumerate(
            (x | y << 16, p | (tx & 255) << 16 | (ty & 255) << 24, flags | distance << 8)))
    steps = [e(1, 125, 1)+e(1, 46, 1)+syn, e(1, 46, 0)+e(1, 125, 0)+syn,
             e(3, 0, 16384)+e(3, 1, 8192)+syn, e(1, 0x110, 1)+syn, e(1, 0x110, 0)+syn,
             e(1, 0x14a, 1)+e(2, 11, 30)+syn, e(2, 11, 60)+e(2, 12, -15)+syn, e(1, 0x14a, 0)+syn,
             pen(1, 8000, 16000, 0, 10, -20, 8, 40), pen(2, 8000, 16000, 1000, 10, -20, 9, 0), pen(3, 9000, 16500, 8192, 30, -20, 9, 0),
             pen(4, 10000, 17000, 16383, 45, 0, 11, 0), pen(5, 10000, 17000, 0, 0, 0, 0, 0)]
    # The battery of power.go: draining, on the charger, full, and nonsense.
    def power(*v):
        return b''.join(e(0x5951, i, x) for i, x in enumerate((*v, len(v)), 1))
    steps += [power(57, 0, 0, 290, 7743, -1150, 9800, 10000, 88, 3045), power(58, 1, 1, 85, 7900, 3000, 9800, 10000, 88, 3050),
              power(100, 1, 0, 0, 8600, 0, 9800, 10000, 88, 3000), power(101, 1, 0, 0, 8600, 0, 9800, 10000, 88, 3000)]
    # Volume, held and let go, and the others of power.go. Then a reset while one is down.
    steps += [e(1, c, v)+syn for c in (115, 114, 113, 164, 163, 165) for v in (1, 0)]+[e(1, 115, 1)+syn, e(0, 3, 0)]
    (out/'list').write_text(''.join(f'{i:02} step-{i}\n' for i in range(len(steps))))
    for i, b in enumerate(steps):
        (out/f'{i:02}').write_bytes(b)


def boot(name, **env):
    tree = LINUX/'source' if (LINUX/'source').is_dir() else LINUX
    shutil.rmtree(SHARE/'linux', ignore_errors=True)
    shutil.copytree(HERE/'linux', SHARE/'linux')
    (SHARE/'env.sh').write_text(''.join(f'{k}={v}\n' for k, v in dict(env, BENCH_SCENARIO=name).items()))
    ird = WORK/'initrd'
    shutil.rmtree(ird, ignore_errors=True)
    for d in ('bin', 'proc', 'sys', 'dev'):
        (ird/d).mkdir(parents=True)
    shutil.copy(SHARE/'root/usr/bin/busybox', ird/'bin/busybox')
    shutil.copy(HERE/'linux/init', ird)
    (ird/'init').chmod(0o755)
    sh(f'find . | cpio -o -H newc --quiet | gzip -1 > {WORK}/initrd.gz', ird)
    log = WORK/f'{name}.log'
    # Time follows the instructions: a slow computer does not run into the
    # deadlines of either system, and a run repeats.
    with log.open('wb') as f:
        try:
            sp.run(['qemu-system-aarch64', '-M', 'virt,gic-version=3', '-cpu', 'max,pauth-impdef=on', '-accel', 'tcg,thread=single',
                    '-icount', 'shift=0,sleep=off', '-smp', str(1+int(env.get('BENCH_CPUS', 1))), '-m', '2600', '-nographic', '-no-reboot', '-net', 'none',
                    '-kernel', tree/'arch/arm64/boot/Image', '-initrd', WORK/'initrd.gz', '-append', 'console=ttyAMA0 loglevel=8 panic=1 nokaslr',
                    '-fsdev', f'local,id=f,path={SHARE},security_model=none', '-device', 'virtio-9p-pci,fsdev=f,mount_tag=share'],
                   stdin=sp.DEVNULL, stdout=f, stderr=sp.STDOUT, timeout=int(os.environ.get('BENCH_TIMEOUT', 900)))
        except sp.TimeoutExpired:
            pass
    return log.read_bytes().replace(b'\r', b'').decode(errors='replace')


def verdict(name, text, wanted, expected_failures=()):
    """Every check passed, nothing broke and the scenario reached its end."""
    problems = [f'missing: {w}' for w in wanted if not re.search(w, text)]
    problems += [x.strip()[:200] for x in re.findall(r'BENCH: FAIL.*', text) if not any(re.search(e, x) for e in expected_failures)]
    problems += [x[:300] for x in re.findall(r'XNU panic:.*|Kernel panic - not syncing.*|Internal error: Oops.*|initproc failed.*', text)]
    if 'BENCH_END' not in text:
        problems.append('stopped before its end')
    print(f'{name}: '+('PASS' if not problems else 'FAIL'), flush=True)
    for p in problems:
        print('   '+p)
    if problems:
        for a in sorted(set(re.findall(r'(?:pc|lr|caller) +(0xfffffff0[0-9a-f]{8})', text)))[:6]:
            print('   '+a+' '+where(a))
        print(f'   log: {WORK}/{name}.log')
    return not problems


def where(address):
    sys.path.insert(0, str(DVM/'scripts'))
    from fileset_kc import Kernelcache
    if not hasattr(where, 'table'):
        kc = Kernelcache((SHARE/'fw/kc.bin').read_bytes())
        where.table = sorted((v, n, b) for b in kc.entries for n, k, _, _, v in kc.symbols(kc.macho(b)) if k & 0x0e == 0x0e and v)
    import bisect
    i = bisect.bisect_right([x[0] for x in where.table], int(address, 16))-1
    if i < 0:
        return '?'
    v, n, b = where.table[i]
    n = sp.run(['c++filt', '-_', n], capture_output=True, text=True).stdout.strip()
    return f'{b.split(".")[-1]}: {n[:120]}+{int(address, 16)-v:#x}'


def run(names):
    tools()
    for need in (SHARE/'root/usr/bin/busybox', DVM/'out/k27/kernel-k27.macho', WORK/'mig/device.h', WORK/'hfsplus'):
        if not need.exists():
            die(f'{need} is missing, run "bench.py setup" first')
    specs = drivers()
    host_modules()
    good = True
    for name in names:
        kexts, extra = specs, ()
        if name == 'wifi':
            kexts, extra = wifi_driver(specs)+([listener()] if os.environ.get('BENCH_NAP') else []), ('com.apple.iokit.IO80211Family',)
        if name in ('input', 'sleep'):
            kexts = specs+[listener()]
            input_events()
        if name == 'sound':
            kexts = specs+[sound_driver()]
            sh(f'aarch64-linux-gnu-gcc -O2 -Wall -Wextra -Werror -static -o {SHARE}/yudi-sound {ROOT}/tools/boot-menu/sound/yudi-sound.c -lm')
            (SHARE/'sound.pcm').unlink(missing_ok=True)
        if name == 'trackpad':
            pad_frames()
        if name == 'usb':
            kexts = specs+[usb_driver()]
            usb_stick()
            sh(f'aarch64-linux-gnu-gcc -O2 -Wall -static -o {SHARE}/xnu-usb {ROOT}/tools/boot-menu/usb/xnu-usb.c')
        if name == 'bluetooth':
            kexts = specs+[bluetooth_driver()]
            sh(f'go build -trimpath -o {SHARE}/bt-chip {HERE}/linux/bt-chip.go', CGO_ENABLED='0', GOOS='linux', GOARCH='arm64')
        link(kexts, *extra)
        rec_programs(name)
        guest(name)
        if name == 'wifi':
            nap = bool(os.environ.get('BENCH_NAP'))  # one join, sleep, and a second join
            pages, refusals = (3, 0) if nap else (8, 0) if os.environ.get('BENCH_RUSH') else (9, 2)
            text = boot(name)
            ok = verdict(name, text, ['BENCH: en2 up 0', 'BENCH: card 0 says ccmp 1 wpa2 1 sae 1, wpa1 0 wep 0 tkip 1', 'BENCH: DHCP request sent 342 answer 5', r'BENCH: \+\d+ s state 4', r'BENCH: before signal [1-9]\d* 0 dBm, rate [1-9]',
                          r'BENCH: joined signal 0 -\d+ dBm, rate 0: [1-9]\d* Mbit/s', 'BENCH: DONE'],
                         ('FAIL no address',))
            got, wrong = len(re.findall('BENCH: web .*from the internet', text)), len(re.findall('BENCH: FAIL no address', text))
            # Refused: the wrong password, and the first try after the access point threw us out.
            lost = [x for x in re.findall(r'BENCH: \+(\d+) s state (\d)', text) if x[1] != '4']
            # Right after a sleep macOS may still be joining again: that page is extra.
            if ok and (not pages <= got <= pages+nap or wrong != refusals or lost):
                ok = False
                print(f'wifi: FAIL {got} of {pages} pages, {wrong} of {refusals} refusals, link lost at {lost[:1]}')
            good &= ok
        elif name == 'input':
            good &= verdict(name, boot(name), [
                *(f'Buttons key page=12 usage={u:#x} {w}' for u in (0xe9, 0xea, 0xe2, 0xcd, 0xb5, 0xb6) for w in ('down', 'up')),
                '(?s)(Buttons key page=12 usage=0xe9 down.*?Buttons key page=12 usage=0xe9 up.*?){2}',
                'Keyboard key page=7 usage=0xe3 down', 'Keyboard key page=7 usage=0x6 up', 'Tablet pointer x=499 y=249 buttons=0x1',
                'Scroll scroll x=-500 y=2000 .* phase=0x2', 'Pen digitizer .* touch=0 .*pressure=0/', 'pressure=4000/65535 tilt=3640', 'pressure=32769/65535',
                'buttons=0x3 .*pressure=65535/65535', 'Pen digitizer .* range=0 .*pressure=0/',
                'battery .* 57/100 external=0 charging=0 full=0 minutes=290 mV=7743 mA=-1150 cycles=88 critical=0',
                'battery changed installed=1 58/100 external=1 charging=1 full=0 minutes=85 ', 'battery changed installed=1 100/100 external=1 charging=0 full=1 minutes=65535 ', 'BENCH: DONE'])
        elif name == 'share':
            good &= verdict(name, boot(name), ['BENCH: mount 0', 'ok   8 MB read back the same', 'ok   unmount', 'ok   700 MB used and intact', 'guest halted, run ended',
                                              'ok   the module unloads', 'ok   the file is there for Android'])
        elif name == 'memory':
            good &= verdict(name, boot(name), ['BENCH: ok .* intact', r'written free .* held in [1-9]\d* MiB', 'BENCH: DONE', 'guest halted, run ended'])
        elif name == 'sound':
            ok = verdict(name, boot(name), ['ok   sound memory 0, 65536 bytes', 'ok   it starts empty', 'ok   one reader only', r'played=96000 lost=0 starts=2',
                                            'BENCH: closed 0', 'BENCH: DONE', 'guest halted, run ended', 'ok   the module unloads'])
            pcm = SHARE/'sound.pcm'
            for p in sound_check(pcm.read_bytes()) if pcm.exists() else ['no sound came out']:
                ok = False
                print('   '+p)
            good &= ok
        elif name == 'usb':
            good &= verdict(name, boot(name), ['ok   macOS sees the stick', 'ok   of 32 MiB', 'ok   16 MiB read right', 'ok   single blocks', 'ok   a block written and read back', 'ok   gone when it is pulled',
                                              'ok   nothing left of it', 'guest halted, run ended', 'ok   the stick was written', 'ok   at the right place', 'ok   the module unloads'])
        elif name == 'trackpad':
            good &= verdict(name, boot(name), ["ok   Apple's trackpad driver has it", 'ok   a multitouch device for the gestures', 'ok   its size in hundredths of a millimetre',
                                              'ok   every frame is taken', 'ok   the properties were read', 'guest halted, run ended'])
        elif name == 'bluetooth':
            good &= verdict(name, boot(name), [r'BLTH \d+ exclusive 0 get 0 set 0 speed 0', 'ok   the service named bluetooth', 'ok   reset', 'ok   address', 'ok   the Broadcom question is answered here',
                                              'ok   2000 packets come back the same', 'ok   reset after another start', 'ok   nothing comes from a chip that is gone', 'ok   reset after the chip came back', 'BENCH: DONE', 'guest halted, run ended', 'ok   the module unloads'])
        elif name == 'sleep':
            amp = os.environ.get('BENCH_AMP', '')
            good &= verdict(name, boot(name, BENCH_CPUS='8' if amp else os.environ.get('BENCH_CPUS', '1'), BENCH_AMP=amp, BENCH_DUMP=os.environ.get('BENCH_DUMP', '')), [
                *(['YUDI_AMP E=0-3 P=4-7'] if amp else []),
                'asleep 1: 0 beats', 'asleep 2: 0 beats', 'asleep 3: 0 beats', 'XnuInput: power key, going to sleep', 'BENCH: back 3', 'ok   time stood still', 'ok   disk after waking', 'BENCH: DONE', 'guest halted, run ended'])
        elif name == 'disk':
            piece = lambda at: sha256(b''.join(struct.pack('<Q', (at+i)*0x9e3779b97f4a7c15 & 2**64-1) for i in range(0, 1 << 20, 8))).hexdigest()
            for size, sector in ((16777216, 4096), (16777728, 512)):
                wanted = [f'block {sector} ', 'ok   every size reads back', 'ok   nothing past the end', 'ok   flush', 'guest halted, run ended']
                wanted += [f'sha {o} {piece(o << 20)}' for o in (0, 5, size//1048576-1)]
                good &= verdict(name, boot(name, BENCH_DISK=size, BENCH_SECTOR=sector), wanted)
    return good


def main(args):
    if os.geteuid():
        die('run as root: the guest reads files with their owners')
    WORK.mkdir(parents=True, exist_ok=True)
    if args[:1] == ['setup']:
        stages = dict(tools=tools, macos=macos, linux=linux, root=root, rec=rec)
        for name in args[1:] or stages:
            if name not in stages:
                die('unknown stage '+name)
            stages[name]()
        print('bench: ready')
    elif args[:1] == ['run'] and all(a in SCENARIOS for a in args[1:]):
        sys.exit(0 if run(args[1:] or SCENARIOS) else 1)
    elif args[:1] == ['where'] and args[1:]:
        for a in args[1:]:
            print(a, where(a))
    else:
        sys.exit(__doc__)


if __name__ == '__main__':
    main(sys.argv[1:])
