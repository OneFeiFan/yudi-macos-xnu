# SPDX-License-Identifier: MIT
"""Bound early B scans on top of the ordered YWA2 supplicant projection."""
from pathlib import Path
import runpy

HERE = Path(__file__).resolve().parent
BASE = runpy.run_path(str(HERE.parent / 'stage.py'))
checked, replace = BASE['checked'], BASE['replace']


def apply(folder):
    """Patch only a new, disposable switch/stage.py projection."""
    folder = Path(folder).resolve()
    if BASE['ROOT'] / 'out' not in folder.parents:
        raise ValueError('use a disposable output in out/')
    source = folder / 'scan-run.inc'
    permit = folder / 'permit.inc'
    raw = checked(source, 'd3f9ab721de0e38897b29994c894619fc212f99dce4d239ddb3206769b8dfb94')
    original = checked(permit, '0bba2c3aef2d04b0ab7f70b82ff096d690d4f45e088c8792ff30a766b1764396')
    checked(folder / 'leave-producer.inc',
            '267ba08fa147d9446465a4d4036b947ec3a3e83c538ec595505d9519fbe7d212')
    state = replace(original, '    struct yw_key first,scan;',
                    '    struct yw_key first,scan,waiting;\n    unsigned drain_polls,busy;\n    int64_t scan_until;')
    raw = replace(raw, original, state)
    tick = 'static void yw_tick(void *ctx, void *unused)\n{'
    raw = replace(raw, tick, (HERE / 'gate.inc').read_text() + '\n' + tick)
    raw = replace(raw, '    ys_begin(&job);', '''    unsigned gate=ys_scan_gate(&job);
    if (gate==YW_PENDING) return;
    if (gate==YW_READY) ys_begin(&job);''')
    raw = replace(raw, '    answer->key = job.key;', '''    answer->key = job.key;
    if (gate!=YW_READY) {
        operation=(struct yw_scan){.fd=-1};
        answer->status=YW_ERROR;
        publishing=1;
        yw_publish();
        return;
    }''')
    raw = replace(raw, '    int r = yw_scan_step(&operation);',
                  '''    const int starting=operation.phase==YW_START;
    int r = yw_scan_step(&operation);''')
    raw = replace(raw, '    answer->status = r == 1 ? YW_READY : YW_ERROR;',
                  '''    // FAIL-BUSY from SCAN only. Re-observe the live slot on the next
    // turn; never rerun an association or reuse partial results.
    if (starting && r==-EBUSY && yw_pair.phase==YS_SECOND && yw_once.pending &&
        yw_same(yw_pair.waiting,answer->key) && yw_same(yw_pair.scan,answer->key) &&
        yw_pair.busy<2 && now_ms()<yw_pair.scan_until) {
        ++yw_pair.busy;
        yw_drop();
        return;
    }
    answer->status = r == 1 ? YW_READY : YW_ERROR;''')
    raw = replace(raw, '        yw_publish();\n    }\n}\n\nstatic void yw_start(',
                  '''        yw_publish();
    } else if (yw_pair.phase==YS_SECOND && yw_same(yw_pair.waiting,job.key) &&
               operation.until_ms>yw_pair.scan_until) {
        operation.until_ms=yw_pair.scan_until;
    }
}

static void yw_start(''')
    source.write_text(raw)
    permit.write_text(state)
    return folder


def stage(output):
    return apply(BASE['stage'](output))
