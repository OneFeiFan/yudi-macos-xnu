# Anland daemon source

This directory contains the standalone Linux daemon and its shared protocol sources from Anland. The project is licensed under GPL version 3. See the accompanying LICENSE.

- Upstream project https://github.com/SuperTurtleDev/anland
- Local source snapshot ddf3a846412920aa9716b9f27f338bb09af9c1b1
- Last local commit touching the selected paths c1f3916fc10f1c13b862e0672b7d2ed5c7d7b80d
- Vendored paths daemon, libdisplay_daemon, and common

Build the daemon with the repository's tools/build.py components target. The result is an AArch64 Linux binary. The Android app, the deployed device daemon, and the display bridge each have their own build and compatibility requirements.
