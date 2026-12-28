#!/usr/bin/perl -T
# SPDX-License-Identifier: MIT
# One local Data-volume reading and a narrow metadata-only installer inventory.
use strict;
use warnings;
use Fcntl qw(:mode);
use Errno qw(ENOENT);

die "usage: /usr/bin/perl -T guest-space.pl\n" if @ARGV;
%ENV = (PATH => '/usr/bin:/bin', LC_ALL => 'C');
my $data = '/System/Volumes/Data';
my $owner = 0;
my $tmp = "$data/private/var/tmp";
my $unknown = 'unknown';

sub data_available {
    open my $df, '-|', '/bin/df', '-kP', $data or return;
    my @report = <$df>;
    return unless close($df) && @report == 2;
    # An unmounted Data directory resolves to the system root. Do not silently
    # substitute that filesystem or a possibly unrelated home volume.
    my ($size, $used, $avail) = $report[1] =~
        m{^/dev/disk[0-9]+(?:s[0-9]+)+\s+([0-9]{1,15})\s+([0-9]{1,15})\s+([0-9]{1,15})\s+[0-9]+%\s+\Q$data\E\s*\z};
    return unless defined($avail) && $size > 0 && $avail <= $size && $used <= $size;
    return 0 + $avail;
}

my $free = data_available();
my $level = !defined($free) ? 'unknown' : $free <= 262144 ? 'critical'
          : $free <= 1048576 ? 'warn' : 'above-threshold';
my $state = 'unknown';
my %blocks = (payload => 0, kit => 0);
my %count = (payload => 0, kit => 0);

sub inventory {
    my @volume = lstat $data;
    return unless @volume && S_ISDIR($volume[2]) && $volume[4] == $owner;
    my $dev = $volume[0];
    for my $dir ("$data/private", "$data/private/var", $tmp) {
        my @st = lstat $dir;
        return unless @st && $st[0] == $dev && S_ISDIR($st[2]) && $st[4] == $owner;
        return if ($st[2] & 0022) && !($dir eq $tmp && ($st[2] & 01000));
    }
    opendir(my $dh, $tmp) or return;
    $state = 'measured';
    while (1) {
        $! = 0;
        my $name = readdir $dh;
        if (!defined $name) { $state = 'partial' if $!; last }
        my ($kind, $path);
        if ($name =~ /\Ayudi-install-bundle-[a-f0-9]{12}\.[a-zA-Z0-9]{8}\z/) {
            # Only the known archive. Never recurse through extracted files.
            my @stage = lstat "$tmp/$name";
            unless (@stage && $stage[0] == $dev && S_ISDIR($stage[2]) &&
                    $stage[4] == $owner && ($stage[2] & 07777) == 0700) {
                $state = 'partial'; next;
            }
            ($kind, $path) = ('payload', "$tmp/$name/payload.tar.gz");
        } elsif ($name =~ /\Akit-[a-f0-9]{32}\.sh(?:\.b64|\.gz)?\z/) {
            ($kind, $path) = ('kit', "$tmp/$name");
        } else {
            next;
        }
        my @f = lstat $path;
        next if !@f && $! == ENOENT && $kind eq 'payload';
        unless (@f && $f[0] == $dev && S_ISREG($f[2]) && $f[3] == 1 &&
                $f[4] == $owner && !($f[2] & 0022) && defined $f[12] && $f[12] >= 0) {
            $state = 'partial'; next;
        }
        ++$count{$kind};
        $blocks{$kind} += $f[12];  # Darwin st_blocks uses 512-byte units.
    }
    $state = 'partial' unless closedir $dh;
}

inventory() if defined $free;
print 'YUDI_GUEST_SPACE1 data=', $level, ' data_available_kib=', ($free // $unknown),
      " host_available_kib=unknown staging=$state";
for my $k (qw(payload kit)) {
    my $empty = $state eq 'unknown' || ($state eq 'partial' && !$count{$k});
    print " ${k}_files=", $empty ? $unknown : $count{$k},
          " ${k}_allocated_kib=", $empty ? $unknown : int(($blocks{$k} + 1) / 2);
}
print " reclaimable_kib=unknown\n";
exit(defined($free) ? 0 : 1);
