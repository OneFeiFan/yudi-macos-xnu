# SPDX-License-Identifier: MIT
"""Project the ordered two-choice experiment over the pinned WPA station and REC writer."""
import hashlib
from pathlib import Path
import runpy

HERE=Path(__file__).resolve().parent
W=HERE.parent
ROOT=W.parents[2]


def checked(path,sha):
    raw=path.read_bytes()
    if path.is_symlink() or hashlib.sha256(raw).hexdigest()!=sha:
        raise ValueError('review input '+path.name)
    return raw.decode()


def replace(s,old,new):
    if s.count(old)!=1:
        raise ValueError('unexpected source boundary '+old[:44])
    return s.replace(old,new)


def writer():
    src=checked(W/'approve/yudi-approve.hpp',
                '870d280d5c56f98a923874dfe73fa572d48d25042ad7c93d3afb7b466583148b')
    src=replace(src,'    bool confirm() {','''    // A and B must be two independent, explicitly confirmed rows of the
    // same scan. Approval starts at A. Neither selection nor commit arms it.
    bool confirmFirst() {
        if(pair || !confirm()) return false;
        pair=true;
        first=index;
        committed=false;
        return true;
    }
    bool confirmSecond() {
        Source current;
        if(!pair || !valid() || !identify(current) || !(current==source) ||
           first>=rows.size() || rows[first].bssid==rows[index].bssid ||
           source.mac==rows[first].bssid || source.mac==rows[index].bssid) {
            clear();
            return false;
        }
        committed=true;
        return true;
    }
    bool confirm() {
        if(pair) return false;''')
    src=replace(src,'const auto& item=rows[index];','const auto& item=rows[pair?first:index];')
    src=replace(src,'string row="YWA1 "+source.boot','string row=(pair?"YWA2 ":"YWA1 ")+source.boot')
    src=replace(src,r'item.bssid+" "+item.name+"\n";','''item.bssid+" "+item.name;
        if(pair) row+=" "+rows[index].bssid+" "+rows[index].name;
        row+="\\n";''')
    src=replace(src,'        index=0;','        index=first=0;\n        pair=false;')
    return replace(src,'    size_t index=0;','    size_t index=0,first=0;\n    bool pair=false;')


def stage(output):
    output=Path(output).resolve()
    if ROOT/'out' not in output.parents or output.exists():
        raise ValueError('select a fresh projection in out/')
    folder=runpy.run_path(str(W/'lease/stage.py'))['stage'](output)
    runpy.run_path(str(W/'approve/producer/stage.py'))['apply'](folder)
    producer=folder/'scan-run.inc'
    source=checked(producer,'89610014a98f59735cd97882fd3355c4130426b2733c0683d26ec19177cd8bcc')
    dep=folder/'leave-producer.inc'
    body=checked(dep,'8ae80353005a5b68ccd50c4aae2de1253dee8016ecc90e41cfd71e7dded2d4ce')
    permit=checked(W/'approve/producer/permit.inc',
                   '6a430e405926079c9b8bce7cbdd02116364eb8bff109bd5c82125a012adaba4e').rstrip()
    new=replace(permit,'static int yw_take_selection(',
                (HERE/'switch.inc').read_text()+'\nstatic int yw_take_selection(')
    new=replace(new,'char line[192]','char line[288]')
    new=replace(new,'    if (tail || strcmp(v[0],"YWA1") ||',
                '''    int pair=!strcmp(v[0],"YWA2");
    if (pair) yw_pair.phase=YS_SPENT;
    if ((pair ? !tail : tail || strcmp(v[0],"YWA1")) ||''')
    new=replace(new,'    yw_once.ap=ap;', '''    if (pair && !ys_second(tail,&ap,mac)) return 0;
    yw_once.ap=ap;''')
    new=replace(new,'        yw_once.boot=reported.generation.boot;',
                '        ys_reset();\n        yw_once.boot=reported.generation.boot;')
    new=replace(new,'    if (!yw_once.pending || s->status!=YW_READY',
                '    if (!ys_scan_match(s) || !yw_once.pending || s->status!=YW_READY')
    new=replace(new,'    if (!yw_once.pending) return;', '''    if (!yw_once.pending) return;
    if (yw_pair.phase==YS_SECOND && (!yw_once.scan ||
        job->key.boot!=yw_once.boot || job->key.serial!=yw_once.scan+1)) return;''')
    new=replace(new,'    yw_lose_selection(sta);\n    if (job->target.len',
                '    ys_spend(job);\n    yw_lose_selection(sta);\n    if (job->target.len')
    source=replace(source,permit,new)
    source=replace(source,'#include "leave-producer.inc"',
                   'static void ys_request(const struct yw_depart *,const struct wpa_supplicant *);\nstatic void ys_depart(const struct yw_depart *,int);\n#include "leave-producer.inc"')
    body=replace(body,'    q.status=yw_disconnect_once(sta,&q);',
                 '    ys_request(&q,sta);\n    q.status=yw_disconnect_once(sta,&q);')
    body=replace(body,'        if (done && yw_depart_same',
                 '        ys_depart(&q,done);\n        if (done && yw_depart_same')
    source=replace(source,'    if (yw_once.profile) {\n        if (issue && yw_owner.owned) yw_once.admitted=1;',
                   '''    if (yw_once.profile && !yw_once.admitted) {
        if (issue && yw_owner.owned) { yw_once.admitted=1; ys_admitted(); }''')
    source=replace(source,'    if (ack.status) { yw_publish_link',
                   '    ys_turn(sta,access("/dev/xnu-wifi",F_OK)==0);\n    if (ack.status) { yw_publish_link')
    source=replace(source,'int scoped=yw_once.pending;',
                   'int scoped=yw_once.pending || yw_pair.phase!=YS_NONE;')
    source=replace(source,'    if (job.operation != YW_BEGIN) return;',
                   '    if (job.operation != YW_BEGIN) return;\n    ys_begin(&job);')
    source=replace(source,'        yw_cleanup_start();\n        yw_lose_selection(sta);',
                   '        yw_cleanup_start();\n        ys_end();\n        yw_lose_selection(sta);')
    source=replace(source,'    yw_cleanup_start();\n    struct wpa_supplicant *sta=',
                   '    yw_cleanup_start();\n    ys_end();\n    struct wpa_supplicant *sta=')
    dep.write_text(body)
    producer.write_text(source)
    (folder/'permit.inc').write_text(new+'\n')
    (folder/'yudi-approve.hpp').write_text(writer())
    return folder
