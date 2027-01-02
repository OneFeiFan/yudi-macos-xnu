# SPDX-License-Identifier: APSL-2.0
"""Put the wires of wire-host.h into xnu_main.c, beside the sound memory.

  python3 wire-host.py xnu-ko/xnu_main.c

For the exclusive host after sound-host.patch, for the one with borrowed memory
after audio-owner/audio-host.patch. A patch cannot serve both: what stands
around these lines differs.
"""
from pathlib import Path
import sys

AFTER = (
    ('#include "audio-host.h"\n', '#include "wire-host.h"\n'),
    ('\t\tra_host_query(&ra_owner, (struct linux64_buf_req *)a1);\n\t\treturn 0;\n\t}\n',
     '\tif (call == YUDI_LINUX64_WIRE && a2 == WIRE_ABI) {\t/* Bluetooth and USB */\n'
     '\t\twire_guest_call((struct linux64_buf_req *)a1);\n\t\treturn 0;\n\t}\n'),
    ('\tif (ra_start()) logs("xnu: optional REC audio unavailable");\n', '\tif (wire_start()) logs("xnu: Bluetooth or USB wire unavailable");\n'),
    ('\tra_withdraw();\n', '\twire_withdraw();\n'),
    ('\tra_finish();\n', '\twire_finish();\n'),
)


def insert(text):
    for line, more in AFTER:
        if text.count(line) != 1 or more in text:
            raise ValueError('unexpected source at '+line.strip())
        text = text.replace(line, line+more)
    return text


if __name__ == '__main__':
    path = Path(sys.argv[1])
    path.write_text(insert(path.read_text()))
