# SPDX-License-Identifier: GPL-2.0-or-later
from pathlib import Path as P
import sys,subprocess as s
a=P(sys.argv[1]).read_text()
body=a.split('    // Yield the gate after a rejected copy,')[1].split('\n}',1)[0].split('\n',1)[1]
src='''#include <cassert>
#include <cstdint>
uint64_t mach_absolute_time(){return 123;}
void nanoseconds_to_absolutetime(uint64_t n,uint64_t*p){*p=n;}
struct Timer{ unsigned setTimeoutUS(unsigned us){return us;} };
unsigned arm(bool retrying, bool pending, unsigned fRefreshHz) {
 Timer t; Timer *fVBL=&t;
 struct{bool swap;} fRetry{pending};
 uint64_t fVBLDue;
''' +body+'''
}
int main(){for(unsigned hz=30;hz<=240;++hz){
  assert(arm(false,false,hz)==1000000/hz);
  assert(arm(false,true,hz)==1);
  assert(arm(true,true,hz)==1000000/hz);
  assert(arm(true,false,hz)==1000000/hz);
}}
'''
P('tests/timer.cpp').write_text(src)
s.run(['c++','-std=c++17','tests/timer.cpp','-o','tests/timer'],check=True)
s.run(['tests/timer'],check=True)
print('PASS actual timer fragment, 211 refresh rates, immediate retry bounded, original timing after retry')
