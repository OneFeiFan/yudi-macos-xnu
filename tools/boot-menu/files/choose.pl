#!/usr/bin/perl
# SPDX-License-Identifier: MIT
# Ordinary user only. The explicit menu can dial one local REC alias.
# No system configuration, listener, terminal prompts or credentials in argv.
package YudiFiles;
use strict;
use warnings;
use Fcntl qw(:DEFAULT :mode SEEK_SET);
use Socket qw(AF_UNIX AF_INET SOCK_STREAM sockaddr_family sockaddr_in inet_ntoa SHUT_WR
              SOL_SOCKET SO_DONTROUTE SO_ERROR);
use IO::Select;
use Errno qw(EINPROGRESS ENOENT EEXIST);
use IO::Socket::UNIX;
use IO::Handle;
use Digest::SHA;
use constant LIMIT => 64 * 1024 * 1024;
my ($stage, $inode, $published, $dialog);

sub choose {
    my ($send) = @_;
    my $pick = $send ?
        'set itemPath to POSIX path of (choose file with prompt "选择一份要发给平板的文件")' :
        'set itemPath to POSIX path of (choose file name with prompt "为接收的副本选择一个新路径" default name "收到的文件")';
    my $confirm = $send ? '发送' : '接收';
    my $code = $pick . "\n" .
        'set grant to display dialog "请输入平板本次显示的 16 位授权码" default answer "" with hidden answer buttons {"取消", "' .
        $confirm . '"} default button 2 cancel button 1 giving up after 75' . "\n" .
        'if gave up of grant then error number -128' . "\n" .
        'return itemPath & linefeed & text returned of grant';
    my $text = dialog($code);
    die unless $text =~ m{\A(/[^\x00-\x1f\x7f]+)\n([0-9a-f]{16})\n?\z};
    return ($1, $2);
}

sub dialog {
    my ($code) = @_;
    my $pid = open(my $reply, '-|');
    die unless defined $pid;
    if (!$pid) {
        open STDERR, '>', '/dev/null' or exit 1;
        exec '/usr/bin/osascript', '-e', $code or exit 1;
    }
    $dialog = $pid;
    my $text = do { local $/; <$reply> };
    my $confirmed = close $reply;
    $dialog = undef;
    die unless $confirmed && defined $text;
    return $text;
}

sub pick_one {
    # System dialogs own the path and secret. Never paste either into a script.
    my $answer = dialog(<<'APPLESCRIPT');
try
    set action to button returned of (display dialog "请先在平板端授权一份文件，再选择本次操作。" with title "yudi 文件交换" buttons {"取消", "发送副本", "接收副本"} cancel button 1)
    if action is "发送副本" then
        set direction to "send"
        set itemPath to POSIX path of (choose file with prompt "选择一份要发送到平板的文档")
    else
        set direction to "receive"
        set itemPath to POSIX path of (choose file name with prompt "为副本选择未使用的名称" default name "收到的文件")
    end if
    set approval to display dialog "请输入本次平板授权码。确认后仅传输这份文件。" default answer "" with hidden answer buttons {"取消", action} default button 2 cancel button 1 giving up after 75
    if gave up of approval then error number -128
    return direction & linefeed & itemPath & linefeed & (text returned of approval)
on error number -128
    return "cancel"
end try
APPLESCRIPT
    die "cancelled\n" if $answer =~ /\Acancel\n?\z/;
    die unless $answer =~ m{\A(send|receive)\n(/[^\x00-\x1f\x7f]+)\n([0-9a-fA-F]{16})\n?\z};
    return ($1, $2, lc $3);
}

sub system_text {
    my (@args) = @_;
    die unless $^O eq 'darwin';
    local $ENV{LC_ALL}='C';
    open(my $cmd, '-|', @args) or die;
    my $text = do { local $/; <$cmd> };
    close $cmd or die;
    return $text;
}

sub guest_address {
    return $_[0] =~ /\A192\.168\.77\.(?:2|1[6-9]|2[0-9]|3[01])\z/;
}

sub local_route {
    # Consult only the literal route. Never use the default uplink or a VPN.
    my $route=system_text('/sbin/route','-n','get','192.168.77.4');
    die if $route =~ /\b(?:GATEWAY|REJECT|BLACKHOLE)\b/;
    my ($dev)=$route =~ /^\s*interface:\s*(en[0-9]+)\s*$/m or die;
    my $iface=system_text('/sbin/ifconfig',$dev);
    die unless $iface =~ /^\Q$dev\E:.*<[^>]*\bUP\b/m;
    my @ips=($iface =~ /^\s*inet\s+(\d+\.\d+\.\d+\.\d+)\s+netmask\s+0xffffff00\b/gm);
    my @matches=grep {guest_address($_)} @ips;
    die unless @matches==1;
    if ($matches[0] eq '192.168.77.2') {
        die unless $iface =~ /^\s*ether\s+02:58:4e:55:00:01\s*$/mi;
    }
    return ($dev,$matches[0]);
}

sub link_socket {
    my ($ip)=@_;
    die unless $^O eq 'darwin' && guest_address($ip);
    socket(my $fd,AF_INET,SOCK_STREAM,0) or die;
    setsockopt($fd,SOL_SOCKET,SO_DONTROUTE,pack('i',1)) or die;
    bind($fd,sockaddr_in(0,pack('C4',split /\./,$ip))) or die;
    my $flags=fcntl($fd,F_GETFL,0);
    die unless defined $flags && fcntl($fd,F_SETFL,$flags|O_NONBLOCK);
    unless (connect($fd,sockaddr_in(8080,pack('C4',192,168,77,4)))) {
        die unless $! == EINPROGRESS && IO::Select->new($fd)->can_write(5);
        my $error=getsockopt($fd,SOL_SOCKET,SO_ERROR);
        die unless defined $error && !unpack('i',$error);
    }
    fcntl($fd,F_SETFL,$flags) or die;
    my $peer=getpeername($fd) or die;
    my $local=getsockname($fd) or die;
    my ($port,$remote)=sockaddr_in($peer);
    my (undef,$source)=sockaddr_in($local);
    die unless $port==8080 && inet_ntoa($remote) eq '192.168.77.4' && inet_ntoa($source) eq $ip;
    return $fd;
}

sub connect_rec {
    my ($dev,$ip)=local_route();
    my $socket=link_socket($ip);
    my ($active,$actual)=local_route();
    die unless $dev eq $active && $ip eq $actual;
    # libslirp 4.7 special_ethaddr followed by the alias IPv4 bytes.
    # Check after the handshake but before writing any token or file data.
    my $arp=system_text('/usr/sbin/arp','-n','192.168.77.4');
    die unless $arp =~ /\(192\.168\.77\.4\) at 52:55:c0:a8:4d:0?4 on \Q$dev\E\b/i;
    return $socket;
}

sub transport {
    my ($mode) = @_;
    if ($mode eq '--private-socket') {
        my @st = stat '.';
        my @sock = lstat 'selected.sock';
        die unless @st && @sock && ($st[2] & 0777) == 0700 && $st[4] == $> &&
            S_ISSOCK($sock[2]) && $sock[4] == $>;
        return IO::Socket::UNIX->new(Type => SOCK_STREAM, Peer => 'selected.sock');
    }
    die unless $mode eq '--channel-fd';
    open my $conn, '+<&=', 3 or die;
    my $peer = getpeername($conn) or die;
    # A caller can still supply the original preconnected guest socket.
    if (sockaddr_family($peer) == AF_INET) {
        my ($port, $remote) = sockaddr_in($peer);
        my (undef, $local) = sockaddr_in(getsockname($conn));
        die unless $port == 8080 && inet_ntoa($remote) eq '192.168.77.4' &&
                   guest_address(inet_ntoa($local));
    } else { die unless sockaddr_family($peer) == AF_UNIX; }
    return $conn;
}

sub enter_parent {
    my ($path) = @_;
    die unless $path =~ m{\A/[^\x00-\x1f\x7f\\]+\z};
    my @parts = split m{/}, substr($path, 1), -1;
    for (@parts) { die if $_ eq '' || $_ eq '.' || $_ eq '..' || length > 255; }
    my $leaf = pop @parts;
    chdir '/' or die;
    for my $dir (@parts) {
        sysopen(my $parent, $dir, O_RDONLY|O_NOFOLLOW|O_NONBLOCK) or die;
        die unless -d $parent;
        chdir $parent or die;
    }
    return $leaf;
}
sub put {
    my ($out, $data) = @_;
    my $n = 0;
    while ($n < length($data)) {
        my $count = syswrite($out, $data, length($data)-$n, $n);
        die unless $count;
        $n += $count;
    }
}
sub copy_exact {
    my ($in, $out, $size) = @_;
    my $hash = Digest::SHA->new(256);
    while ($size) {
        my $n = sysread($in, my $buf, $size > 32768 ? 32768 : $size);
        die unless $n;
        $hash->add($buf);
        put($out, $buf) if defined $out;
        $size -= $n;
    }
    return $hash->hexdigest;
}
sub at_end {
    my ($in) = @_;
    my $n = sysread($in, my $unused, 1);
    die unless defined $n && !$n;
}
sub same_temp {
    return 0 unless defined $stage && defined $inode;
    my @id = lstat $stage;
    return @id && $id[0] == $inode->[0] && $id[1] == $inode->[1] && S_ISREG($id[2]);
}
sub durable { $_[0]->sync or die; }
sub chosen_dir {
    my ($dir, $path, $leaf) = @_;
    # Walk the original selection again, rejecting symlinks at each level.
    # Always restore the held directory for private stage cleanup.
    my $matches = eval {
        my $name = enter_parent($path);
        my @want = stat $dir;
        my @here = stat '.';
        @want && @here && $leaf eq $name &&
            $want[0] == $here[0] && $want[1] == $here[1];
    };
    chdir $dir or die;
    die "moved\n" unless $matches;
}
sub chosen_file {
    my ($fd, $leaf, $size) = @_;
    my @want = stat $fd;
    my @here = lstat $leaf;
    die unless @want && @here && S_ISREG($here[2]) &&
        $here[0] == $want[0] && $here[1] == $want[1] &&
        $here[3] == 1 && $here[7] == $size;
}
sub receive {
    my ($socket, $path, $leaf, $size, $digest) = @_;
    sysopen(my $dir, '.', O_RDONLY) or die;
    my $name = ".yudi-receive-$$-" . int(rand 1e9);
    sysopen(my $out, $name, O_RDWR|O_CREAT|O_EXCL|O_NOFOLLOW, 0600) or die;
    $inode = [stat $out];
    $stage = $name;
    die unless copy_exact($socket, $out, $size) eq $digest;
    at_end($socket);
    durable($out);
    sysseek($out, 0, SEEK_SET) or die;
    die unless copy_exact($out, undef, $size) eq $digest;
    at_end($out);
    chosen_dir($dir, $path, $leaf);
    chosen_file($out, $name, $size);
    # If cancelled between link and its return, treat publication as uncertain.
    $published = 1;
    if (!link($name, $leaf)) {
        my $exists = $! == EEXIST;
        $published = 0;
        die $exists ? "exists\n" : "publish\n";
    }
    same_temp() && unlink($name) or die;
    $stage = undef;
    durable($dir);
    # Retain the open inode until the final check, even across a directory
    # rename. Never remove or overwrite a published directory entry.
    sysseek($out, 0, SEEK_SET) or die;
    die unless copy_exact($out, undef, $size) eq $digest;
    at_end($out);
    chosen_dir($dir, $path, $leaf);
    chosen_file($out, $leaf, $size);
    close $out or die;
    close $dir or die;
}
sub transfer {
    my ($socket, $send, $choice) = @_;
    my ($path, $token) = $choice ? @$choice : choose($send);
    die unless $token =~ /\A[0-9a-f]{16}\z/;
    my $leaf = enter_parent($path);
    my ($source, $hash, $size) = (undef, '', 0);
    if ($send) {
        sysopen($source, $leaf, O_RDONLY|O_NONBLOCK|O_NOFOLLOW) or die;
        my @st = stat $source;
        die unless @st && S_ISREG($st[2]) && $st[3] == 1 && $st[7] <= LIMIT;
        $size = $st[7];
        $hash = copy_exact($source, undef, $size);
        at_end($source);
        sysseek($source, 0, SEEK_SET) or die;
    } else {
        die "exists\n" if lstat $leaf;
        die unless $! == ENOENT;
    }
    if ($choice) {
        $socket=eval { connect_rec() };
        die "unavailable\n" unless $socket;
    }
    my $method = $send ? 'PUT' : 'GET';
    put($socket, "$method /v1/file HTTP/1.1\r\nHost: 192.168.77.4:8080\r\n" .
        "Authorization: Bearer $token\r\nContent-Length: $size\r\n" .
        ($send ? "X-Yudi-SHA256: $hash\r\n" : '') . "Connection: close\r\n\r\n");
    if ($send) {
        die unless copy_exact($source, $socket, $size) eq $hash;
        at_end($source);
    }
    shutdown($socket, SHUT_WR) or die;
    my $header = '';
    until ($header =~ /\r\n\r\n\z/) {
        die if length($header) >= 512;
        sysread($socket, my $byte, 1) or die;
        $header .= $byte;
    }
    die unless $header =~ m{\AHTTP/1.1 (201 Created|200 OK)\r\nContent-Length: (0|[1-9][0-9]{0,7})\r\nX-Yudi-SHA256: ([0-9a-f]{64})\r\nConnection: close\r\n\r\n\z};
    my ($status, $bytes, $digest) = ($1, $2, $3);
    if ($send) {
        die unless $status eq '201 Created' && $bytes == 0 && $digest eq $hash;
        at_end($socket);
    } else {
        die unless $status eq '200 OK' && $bytes <= LIMIT;
        receive($socket, $path, $leaf, $bytes, $digest);
    }
}
sub run {
    my ($action, $mode) = @_;
    my $menu = defined $mode && $mode eq '--rec' && defined $action && $action eq 'menu';
    die unless $menu || (defined $action && ($action eq 'send' || $action eq 'receive') && defined $mode);
    umask 0077;
    local $SIG{PIPE} = 'IGNORE';
    local $SIG{ALRM} = local $SIG{TERM} = local $SIG{INT} = local $SIG{HUP} = sub {
        kill 'TERM', $dialog if $dialog;
        die "cancel\n";
    };
    my $socket;
    my $ok = eval {
        alarm 90;
        if ($menu) {
            my ($direction,$path,$code)=pick_one();
            transfer(undef,$direction eq 'send',[$path,$code]);
        } else {
            $socket = transport($mode);
            die unless $socket;
            transfer($socket, $action eq 'send');
        }
        1;
    };
    my $reason=$@;
    alarm 0;
    close $socket if $socket;
    if ($dialog) { kill 'TERM', $dialog; waitpid $dialog, 0; }
    unlink $stage if same_temp();
    if ($menu) {
        return 0 if $ok;
        return 3 if $published;
        return 4 if $reason eq "cancelled\n";
        return 5 if $reason eq "unavailable\n";
        return 6 if $reason eq "exists\n";
        return 1;
    }
    print $ok ? "FILE4 confirmed\n" : $published ? "FILE4 uncertain\n" : "FILE4 unconfirmed\n";
    return $ok ? 0 : $published ? 3 : 1;
}
unless (caller) {
    # No privilege escalation. Only run in the active macOS login session.
    exit 2 unless @ARGV == 2 && $^O eq 'darwin' && $> >= 501 && $< == $> &&
        (stat '/dev/console')[4] == $>;
    my $rc = run(@ARGV);
    exit 0 if $rc == 4;
    my $note = $rc == 5 ? '文件通道未就绪。请检查平板端本次授权和虚拟网络后重新选择。' :
        $rc == 6 ? '已有同名文件，请选择其他名称。' :
        $rc == 3 ? '副本可能已经保存，但未能核对最终位置和内容。请在访达检查后再决定是否重试。' :
        $rc ? '传输未确认，请检查目标，已有文件不会被覆盖。' :
        $ARGV[0] eq 'menu' ? '已完成本次文件传输，请在接收端查看新副本。' :
        $ARGV[0] eq 'send' ? '平板已确认收到副本。' : '已保存到你选择的位置。';
    system '/usr/bin/osascript', '-e', 'on run args',
        '-e', 'display notification (item 1 of args) with title "yudi"',
        '-e', 'end run', $note;
    exit $rc;
}
1;
