# SPDX-License-Identifier: MIT
"""Project the 26B123 family declarations for Clang's arm64e C++ ABI.

The first declaring class and method name matter even for inherited entries
which we never call. An asm label alone only fixes ordinary symbol resolution.
Never edit signed pointers or the linker's fixup records.
"""
import re

# Extents are exclusive. The controller already inherits the SDK Ethernet class.
LAYERS = (
    ('IOSkywalkInterface', 288), ('IOSkywalkNetworkInterface', 344),
    ('IOSkywalkEthernetInterface', 364), ('IO80211SkywalkInterface', 475),
    ('IO80211InfraInterface', 484),
)


def method(symbol, names):
    value, = names([symbol])
    if not re.fullmatch(r'\w+::\w+\([\w ,:*&]*\)( const)?', value):
        raise ValueError('unsupported family declaration ' + value)
    return value.split('::', 1)[1]


def reference(symbol, names, types):
    signature = method(symbol, names)
    args = signature.split('(', 1)[1].split(')', 1)[0]
    types.update(re.findall(r'\b[A-Za-z_]\w*', re.sub(r'\w+::\w+', '', args)))
    # No return type is encoded in the inherited method's link name.
    # Incomplete return and private access prevent calls through these declarations.
    return f'private: virtual YwAddressOnly {signature};'


def forwards(types):
    known = set('unsigned int long short char bool void const OSObject OSSymbol OSString '
                'IOService IOMemoryDescriptor apple80211_wme_ac IOSkywalkPacketQueue '
                'IOSkywalkPacketBufferPool IO80211SkywalkInterface apple80211_debug_command '
                'ether_addr ether_header __mbuf task'.split())
    return ''.join(f'struct {name};\n' for name in sorted(types - known))


def project(out, wlan, protocol, names, addresses, symbols):
    types = {'YwAddressOnly'}
    tail = out/'family-tail.inc'
    old = tail.read_text().splitlines()
    if len(old) != 71 or len(wlan) != 471 or len(protocol) != 684:
        raise ValueError('changed 26B123 controller or station extent')
    for i, line in enumerate(old, 400):
        if f' link_{i}()' in line:
            old[i-400] = reference(wlan[i], names, types)
    old.insert(0,'public: using IOEthernetController::setMulticastList;')
    tail.write_text('\n'.join(old)+'\n')
    (out/'controller-types.inc').write_text(forwards(types))
    types.clear()
    station = out/'station-abi.inc'
    lines = station.read_text().splitlines()
    inherited = lines.index(next(s for s in lines if ' link_272()' in s))
    first = 272
    parent = 'IOService'
    layers = []
    overrides = {owner: [] for owner, _ in LAYERS}
    for cls, end in LAYERS:
        family = 'IOSkywalkFamily' if cls.startswith('IOSky') else 'IO80211Family'
        start = addresses['com.apple.iokit.'+family, f'__ZTV{len(cls)}{cls}']+16
        if min(v for v in symbols if v > start) < start + 8 * end:
            raise ValueError('changed class extent '+cls)
        layers.append(f'class {cls} : public {parent} {{')
        if cls == 'IOSkywalkNetworkInterface':
            layers.append('public: struct RegistrationInfo; struct IOSkywalkTSOOptions;')
        for i in range(first, end):
            s = lines[inherited+i-272]
            if i == 483:
                if 'setMacAddress(' not in s:
                    raise ValueError('unexpected MAC address method')
                layers.append(s)
                continue
            sym = protocol[i]
            if f' link_{i}()' in s:
                s = reference(sym, names, types)
            else:
                if i == 293:
                    s = s.replace('bsdInterface()', 'getBSDInterface()')
                if i == 425:
                    s = s.replace('initRadio(', 'init(')
                    layers.append('public: using IOSkywalkEthernetInterface::init;')
                if method(sym, names) not in s:
                    raise ValueError('typed method changed at '+str(i))
            s = s.split(' __asm__(')[0].rstrip(';')
            owner = names([sym])[0].split('::',1)[0]
            if owner != cls:
                # The ABI uses the first declaration even when a later class
                # supplies the implementation. Let Clang emit both normally.
                overrides[owner].append(s.replace('virtual ', '')+' override;')
                s += ' = 0'
            layers.append(s+';')
        layers.extend(overrides[cls])
        layers.append('};')
        first, parent = end, cls
    (out/'station-parents.inc').write_text(forwards(types)+'\n'.join(layers)+'\n')
    station.write_text('\n'.join(lines[:inherited]+lines[inherited+484-272:])+'\n')

