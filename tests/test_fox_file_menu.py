#!/usr/bin/env python3
"""FILE-6. Only mock the macOS UI/route/dial boundary. No real IP traffic."""
import os
from pathlib import Path
import runpy
import socket
import struct
import subprocess
import unittest

FLOW = runpy.run_path(str(Path(__file__).with_name("test_fox_file_flow.py")))
ONCE, LINK = FLOW["ONCE"], FLOW["LINK"]
EN = bytes.fromhex("02584e550001")
WLAN = bytes.fromhex("020000000007")
GATEWAY = bytes([192,168,77,1])

# Run the real picker parser and client. Substitute all Darwin interaction.
# An unexpected dial on cancel / local rejection is visible as a nonempty read.
PICK = r"""
use strict;
require $ARGV[0];
my ($mode,$path,$grant,$addr,$fault)=map { chomp; $_ } <STDIN>;
my $iface = $addr eq '192.168.77.17' ? 'en1' : 'en0';
my $tries = 0;
*YudiFiles::dialog = sub {
    die unless $_[0] =~ /choose file name/ && $_[0] =~ /hidden answer/;
    return "cancel\n" if $fault eq 'cancel';
    return "$mode\n$path\n$grant\n";
};
*YudiFiles::system_text = sub {
    my $cmd=join(' ', @_);
    if ($cmd eq '/sbin/route -n get 192.168.77.4') {
        return "interface: utun9\nflags: <UP,GATEWAY,DONE>\n" if $fault eq 'vpn';
        return "interface: en2\n" if $fault eq 'moved' && $tries;
        return "interface: $iface\nflags: <UP,DONE,STATIC>\n";
    }
    if ($cmd eq "/sbin/ifconfig $iface") {
        my $mac=$iface eq 'en1' ? '02:00:00:00:00:07' : '02:58:4e:55:00:01';
        return "$iface: flags=8863<UP,BROADCAST,RUNNING> mtu 1500\n\tether $mac\n".
            "\tinet $addr netmask 0xffffff00 broadcast 192.168.77.255\n";
    }
    if ($cmd eq '/usr/sbin/arp -n 192.168.77.4') {
        return "(192.168.77.4) at 0:1:2:3:4:5 on $iface\n" if $fault eq 'wrong';
        return "? (192.168.77.4) at 52:55:c0:a8:4d:4 on $iface ifscope [ethernet]\n";
    }
    die;
};
*YudiFiles::link_socket = sub {
    die if $tries++ || $_[0] ne $addr;
    open my $fd,'+<&=',3 or die;
    print STDERR "dial\n";
    return $fd;
};
exit YudiFiles::run('menu','--rec');
"""


class Menu(FLOW["FlowPeer"]):
    guest_log = b""
    wifi = os.getenv("YUDI_FILES_WIFI") == "1"

    def lease(self, mac, number, *, offer_only=False):
        packet=bytearray(LINK["DISCOVER"]())
        packet[6:12]=packet[70:76]=mac
        ip=GATEWAY[:3]+bytes([number])
        self.eth.send(packet)
        offer=self.eth.recv(2048)
        self.assertEqual((offer[58:62],offer[70:76],offer[282:285]),(ip,mac,b"\x35\x01\x02"))
        if offer_only:
            return ip
        packet[282:285]=bytes.fromhex("3501033204")+ip+b"\x36\x04"+GATEWAY
        struct.pack_into("!H", packet,16,len(packet)-14)
        struct.pack_into("!H", packet,38,len(packet)-34)
        struct.pack_into("!H", packet,24,0)
        struct.pack_into("!H", packet,24,LINK["check"](packet[14:34]))
        self.eth.send(packet)
        ack=self.eth.recv(2048)
        self.assertEqual((ack[58:62],ack[70:76],ack[282:285]),(ip,mac,b"\x35\x01\x05"))
        return ip

    def configure(self):
        self.first=self.lease(EN,16 if self.wifi else 2)
        if self.wifi:
            self.second=self.lease(WLAN,17)
        self.address(EN,self.first)

    def guest(self, action, token, path, fault="", addr=None):
        relay, child = socket.socketpair(socket.AF_UNIX)
        relay.settimeout(6)
        self.addCleanup(relay.close)
        with child:
            args=["/usr/bin/perl","-e",PICK,ONCE["FILES"]/"choose.pl"]
            p=subprocess.Popen(ONCE["command"](child.fileno(),-1,args),
                               cwd=self.dir,stdin=subprocess.PIPE,stdout=subprocess.PIPE,
                               stderr=subprocess.PIPE,pass_fds=(child.fileno(),))
        def cleanup():
            if p.poll() is None:
                p.kill()
                p.wait()
            for f in (p.stdin,p.stdout,p.stderr):
                f.close()
        self.addCleanup(cleanup)
        p.stdin.write(b"\n".join([action.encode(),os.fsencode(path),token.upper(),
                                  (addr or socket.inet_ntoa(self.addr)).encode(),fault.encode(),b""]))
        p.stdin.close()
        if not fault:
            self.assertEqual(p.stderr.readline(),b"dial\n")
        return relay,p

    def connect(self):
        if self.wifi:
            self.reject(self.frame(addr=FLOW["FROM"]))
            self.reject(self.frame(addr=GATEWAY[:3]+b"\x20"))
            self.reject(self.frame(client=EN if self.client==WLAN else WLAN))
        else:
            self.reject(self.frame(addr=GATEWAY[:3]+b"\x10"))
        super().connect()
        if self.wifi:
            other,peer=(self.second,WLAN) if self.client==EN else (self.first,EN)
            self.reject(self.frame(self.seq,self.ack,24,b"stale",addr=other,client=peer))

    def test_menu_import_export(self):
        self.transfer(True)
        old=self.port
        self.port+=1
        if self.wifi:
            self.address(WLAN,self.second)
        self.transfer(False,old_port=old)
        print("verified addresses",socket.inet_ntoa(self.first),socket.inet_ntoa(self.addr))

    def test_cancel_name_and_direct_route(self):
        p,token=self.start("send",fd=True,arm=self.arm,ttl=15)
        self.assertEqual(self.control("G"),FLOW["WAIT"])
        for fault,rc,dials in (("cancel",4,0),("exists",6,0),("vpn",5,0),
                               ("wrong",5,1),("moved",5,1),("reserved",5,0)):
            path=self.src if fault=="exists" else self.dst
            relay,g=self.guest("receive",token,path,fault,
                               "192.168.77.3" if fault=="reserved" else None)
            self.assertEqual(g.wait(timeout=5),rc)
            self.assertEqual(g.stderr.read(),b"dial\n"*dials)
            self.assertEqual(g.stdout.read(),b"")
            self.assertEqual(relay.recv(1),b"")
            self.assertEqual(self.control("S"),FLOW["WAIT"])
            self.assertFalse(self.dst.exists())
            self.assertEqual(self.src.read_bytes(),FLOW["DATA"])
        self.assertEqual(self.control("X"),FLOW["REVOKED"])
        p.stdin.close()
        self.check_status(p,1)

    @unittest.skipUnless(wifi,"WIFI-10 only")
    def test_offer_without_ack(self):
        third=bytes.fromhex("020000000008")
        offered=self.lease(third,18,offer_only=True)
        p,_=self.start("send",fd=True,arm=self.arm)
        self.assertEqual(self.control("G"),FLOW["WAIT"])
        self.reject(self.frame(addr=offered,client=third))
        self.assertEqual(self.control("S"),FLOW["WAIT"])
        self.assertEqual(self.control("X"),FLOW["REVOKED"])
        p.stdin.close()
        self.check_status(p,1)


if __name__=="__main__":
    unittest.main()
