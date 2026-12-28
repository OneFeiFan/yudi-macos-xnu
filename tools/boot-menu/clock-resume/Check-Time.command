#!/usr/bin/perl
# SPDX-License-Identifier: MIT
# Foreground macOS checker. No writes, time-setting commands or sockets.
package YudiClock;
use strict;
use warnings;
use utf8;
use Time::Local qw(timegm);
use constant LAG => 10;       # Same ambiguity threshold as power-wake/guest.h.
use constant ROUNDS => 18;    # One normal 15 s host sample, plus scheduling slack.

sub offset {
    my ($text) = @_;
    return unless $text =~ /\A([+-])(0[0-9]|1[0-4])([0-5][0-9])\z/;
    return if ($2 == 14 && $3 != 0) || $text eq '-0000';
    return ($1 eq '-' ? -1 : 1) * ($2*3600 + $3*60);
}

sub stamp {
    # Force a fresh system timezone lookup after each resume.
    open my $f, '-|', '/bin/date', '+%s %z %Y-%m-%d %H:%M:%S' or return;
    my $line = <$f>;
    return unless close($f) && defined($line);
    return parse_date($line);
}

sub parse_date {
    my ($line)=@_;
    return unless $line =~ /\A([0-9]{1,12}) ([+-][0-9]{4}) ([0-9]{4}-[0-9]{2}-[0-9]{2} [0-9]{2}:[0-9]{2}:[0-9]{2})\n?\z/;
    my ($utc,$zone,$local) = (0+$1,$2,$3);
    return unless defined offset($zone);
    return {utc=>$utc, zone=>$zone, local=>$local};
}

sub decode {
    my ($lines) = @_;
    my %v;
    for (@$lines) {
        next unless /"YudiPower(HostUTC|GuestUTC|Uptime|SuspendGap)"/;
        my $key=$1;
        return if exists $v{$key};
        return unless /\A[ |\t]*"YudiPower$key"\s*=\s*([A-Za-z0-9]+)\s*\z/;
        my $value=$1;
        if ($key eq 'SuspendGap') {
            return unless $value eq 'Yes' || $value eq 'No';
            $v{$key}=0+($value eq 'Yes');
        } else {
            return unless $value =~ /\A[0-9]{1,10}\z/ && $value<=4294967295;
            return if !$value && $key ne 'GuestUTC';
            $v{$key}=0+$value;
        }
    }
    return keys(%v)==4 ? \%v : undef;
}

sub power {
    open my $f, '-|', '/usr/sbin/ioreg','-r','-c','XnuInput','-d','1','-l' or return;
    my @lines=grep { /"YudiPower/ } <$f>;
    return unless close($f);
    return decode(\@lines);
}

sub wait_tick { sleep 1 }

sub fresh {
    # A value left in IORegistry before sleep may still look recent to a
    # stopped guest clock. First observe an advancing host BOOTTIME sample.
    my $first=power();
    return unless $first;
    print "进入检查时已有宿主挂起提示，无法确定发生时刻。\n" if $first->{SuspendGap};
    print "正在等待新一组宿主读数，通常需要 15 秒。\n";
    for (1..ROUNDS) {
        wait_tick();
        my $next=power();
        next unless $next;
        return if $next->{Uptime} < $first->{Uptime};
        next if $next->{Uptime} == $first->{Uptime};
        # guest.h publishes four separate properties. Reject a torn read.
        my $again=power();
        next unless $again;
        next if grep { $next->{$_} != $again->{$_} } keys %$next;
        return $next;
    }
    return;
}

sub minute {
    my ($text) = @_;
    return unless $text =~ /\A(20[0-9]{2})-([0-9]{2})-([0-9]{2}) ([0-9]{2}):([0-9]{2}) ([+-][0-9]{4})\z/;
    my ($y,$mo,$d,$h,$m,$z)=($1,$2,$3,$4,$5,$6);
    my $off=offset($z);
    return unless defined $off;
    my $sec=eval { timegm(0,$m,$h,$d,$mo-1,$y) };
    return unless defined $sec;
    return {utc=>$sec-$off,zone=>$z};
}

sub prompt {
    my ($msg)=@_;
    print $msg;
    my $s=<STDIN>;
    return unless defined $s;
    $s =~ s/\r?\n$//;
    return $s;
}

sub compare {
    my ($old,$now)=@_;
    my $flags=0;
    if ($now->{utc} < $old->{utc}) {
        print "macOS 时间倒退。请为新版本另存不同文件名，核对后再同步。\n";
        $flags=1;
    }
    if ($old->{zone} ne $now->{zone}) {
        print "时区偏移从 $old->{zone} 变为 $now->{zone}。请核对地区和夏令时。\n";
    }
    my ($a,$b)=($old->{power},$now->{power});
    if (!$a || !$b || $b->{Uptime}<=$a->{Uptime}) {
        print "没有连续的宿主读数，无法核对跨时段走时。\n";
        return $flags || 2;
    }
    my $elapsed=$b->{Uptime}-$a->{Uptime};
    my $host=$b->{HostUTC}-$a->{HostUTC}-$elapsed;
    my $guest=$b->{GuestUTC}-$a->{GuestUTC}-$elapsed;
    print "宿主开机计时前进 $elapsed 秒。相对这段时长，宿主 UTC 差 $host 秒，macOS 接收时 UTC 差 $guest 秒。\n";
    if (abs($host)>LAG || abs($guest)>LAG) {
        print "检测到走时差异。校时、挂起或收包延迟均可能造成差异。\n";
        $flags=1;
    }
    return $flags;
}

sub sample {
    my ($ask)=@_;
    my $p=fresh();
    my $s=stamp();
    if (!$s) { print "无法读取 macOS 本地时间。\n";return; }
    print "macOS 本地时间 $s->{local}，UTC 偏移 $s->{zone}。\n";
    my $code=3;
    if (!$p || abs($s->{utc}-$p->{GuestUTC})>LAG) {
        print "未取得新鲜的宿主时间，仍可独立核对 macOS。\n";
    } else {
        $s->{power}=$p;
        print "最近采样间隔出现宿主挂起迹象。\n" if $p->{SuspendGap};
        my $diff=$p->{GuestUTC}-$p->{HostUTC};
        print "macOS 接收时 UTC 减去宿主采样时 UTC 为 $diff 秒。\n";
        if (abs($diff)>LAG) {
            print "两侧时间差超过 10 秒，也可能是消息延迟。请用独立设备核对。\n";
            $code=1;
        }
    }
    if ($ask) {
        my $text=prompt("查看已核准的独立时钟，输入当前当地时间和预期偏移，格式 YYYY-MM-DD HH:MM +0800。直接回车跳过。\n> ");
        if (defined($text) && length($text)) {
            my $end=stamp();
            my $ref=minute($text);
            if ($end && $end->{utc}<$s->{utc}) {
                print "输入期间 macOS 时间倒退。请检查文件时间顺序。\n";
                $code=1;
            } elsif (!$end || !$ref || $end->{utc}-$s->{utc}>120 ||
                $end->{zone} ne $s->{zone}) {
                print "参考格式无效，或输入期间时间不稳定。请重新核对。\n";
                $code=2 if $code!=1;
            } else {
                # Reference display was read somewhere between the two
                # guest samples. Account for whole-minute and second rounding.
                my $low=$s->{utc}-$ref->{utc}-60;
                my $high=$end->{utc}-$ref->{utc}+1;
                if ($low>0 || $high<0) {
                    print "macOS 与参考 UTC 不符，差值范围为 $low 至 $high 秒。\n";
                    $code=1;
                } else {
                    print "在输入耗时和分钟精度内，未发现 UTC 冲突。\n";
                    $code=0 if $code==3;
                }
                if ($s->{zone} ne $ref->{zone}) {
                    print "macOS 时区偏移 $s->{zone} 与预期 $ref->{zone} 不同。\n";
                    $code=1;
                }
            }
        }
    }
    print "缺少独立参考，两侧可能一起偏时。\n" if $code==3;
    $s->{code}=$code;
    return $s;
}

sub run {
    my ($mode)=@_;
    my $one=sample($mode ne '--snapshot');
    return 2 unless $one;
    my %result=($one->{code}=>1);
    if ($mode eq '--pair') {
        my $ack=prompt("将此窗口留在前台或最小化。完成断网、唤醒或重连后回车再测。输入其他内容取消。\n> ");
        return 2 unless defined($ack) && !length($ack);
        my $two=sample(1);
        return 2 unless $two;
        $result{$two->{code}}=1;
        $result{compare($one,$two)}=1;
    }
    if ($result{1}) {
        print "请先另存工作副本，再到系统设置的“通用 → 日期与时间”核对。\n";
        return 1;
    }
    return 2 if $result{2};
    return 3 if $result{3};
    return 0;
}

sub main {
    binmode STDOUT, ':encoding(UTF-8)';
    $|=1;
    delete @ENV{qw(TZ TZDIR)};
    $ENV{LC_ALL}='C';
    if ($^O ne 'darwin' || $<==0 || $< != $> || @_>1 || (@_ && $_[0] !~ /\A--(?:snapshot|pair)\z/)) {
        print "请以 macOS 普通用户运行 Check-Time.command，可选 --snapshot 或 --pair。\n";
        return 2;
    }
    return run(@_ ? $_[0] : '');
}

exit main(@ARGV) unless caller;
1;
