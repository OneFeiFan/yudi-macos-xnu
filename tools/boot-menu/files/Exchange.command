#!/bin/sh
# SPDX-License-Identifier: MIT
# Finder entry point for the logged-in guest. No launch agent or listener.
set -eu
[ "$#" = 0 ] && [ "$(uname -s)" = Darwin ] || exit 2
unset PERL5LIB PERL5OPT PERLLIB PERL5DB
exec /usr/bin/perl -- "$(dirname "$0")/choose.pl" menu --rec
