"""Exercise libslirp entirely in memory, without connecting a NIC."""
from ipaddress import IPv4Address
from pathlib import Path
import struct
import subprocess
import sys


def discover():
    hw = bytes.fromhex('020000000002')
    body = bytearray(236)
    struct.pack_into('!BBBxIxxH', body, 0, 1, 1, 6, 0x19283746, 0x8000)
    body[28:34] = hw
    body += bytes.fromhex('63825363 350101 3703010306 ff')
    udp = struct.pack('!4H', 68, 67, 8 + len(body), 0) + body
    ip = bytearray(struct.pack('!BBHHHBBHII', 0x45, 0, 20 + len(udp), 7, 0, 64, 17, 0, 0, 0xffffffff))
    value = sum(struct.unpack('!10H', ip))
    value = (value >> 16) + (value & 0xffff)
    struct.pack_into('!H', ip, 10, 0xffff ^ value)
    return b'\xff'*6 + hw + b'\x08\x00' + ip + udp


def check_offer(binary, dns):
    result = subprocess.run([Path(binary).resolve(), dns, '--dhcp-fixture'],
                            input=discover(), capture_output=True, check=True, timeout=5)
    packet = result.stdout
    if packet[58:62] != IPv4Address('192.168.77.2').packed or packet[46:50].hex() != '19283746':
        raise ValueError('Wrong DHCP offer or transaction')
    options = packet[282:]
    for value in [bytes.fromhex('350102'), b'\x03\x04' + IPv4Address('192.168.77.1').packed,
                  b'\x06\x04' + IPv4Address(dns).packed]:
        if value not in options:
            raise ValueError('Missing DHCP option: ' + value.hex())
    print('Matched offline DHCP offer including lease, gateway and DNS', dns)


def main(binary):
    check_offer(binary, '192.0.2.123')
    # Same release, two launches. DNS must follow the active network, not
    # the first resolver in the dump or the IP from the earlier launch.
    for active, address in [(120, '192.168.0.7'), (121, '10.42.1.3')]:
        listing = (f'Active default network: {active}\n'
                   'network{120} DnsAddresses: [ /192.168.0.7 ]\n'
                   'network{121} DnsAddresses: [ /::1, /10.42.1.3 ]\n')
        chosen = subprocess.run(['sh', Path(__file__).with_name('runtime.sh'), '--pick-dns'],
                                text=True, input=listing, capture_output=True, check=True, timeout=5)
        dns = chosen.stdout.strip()
        if dns != address:
            raise ValueError('Resolver mismatch after network change')
        check_offer(binary, dns)


if __name__ == '__main__':
    main(sys.argv[1])
