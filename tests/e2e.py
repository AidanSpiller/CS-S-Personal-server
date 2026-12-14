#!/usr/bin/env python3
"""End-to-end run against a test server loaded with tests/build_e2e.sh output.
usage: e2e.py <host> <port> <rcon-password>   (map must be surf_beginner)"""
import sys,os,time,re
sys.path.insert(0,os.path.join(os.path.dirname(os.path.abspath(__file__)),'..'))
from surfkit.rcon import Rcon
host,port,pw=sys.argv[1],int(sys.argv[2]),sys.argv[3]
def r(c):
    with Rcon(host,port,pw) as x: return x.run(c)
fails=0
def check(name,ok,detail=''):
    global fails; fails+=not ok; print(('PASS ' if ok else 'FAIL ')+name+(f'   [{detail}]' if detail else ''))
def res():
    t=r('st_result'); m=re.search(r'timer=(\d) time=([\d.]+) stage=(\d+) practice=(\d) map_wr=([\d.]+) checkpoints=(\d+)',t)
    return dict(zip(('timer','time','stage','practice','wr','cps'),map(float,m.groups()))),t
def watching(): return re.search(r'watching=(.*)',r('st_info')).group(1)
def run(hold):
    r('st_say sm_r'); time.sleep(1.5)
    r('st_goto 0 0 0'); time.sleep(1.5); r('st_leave 1500'); time.sleep(hold)
    for s in range(2,8): r(f'st_goto 2 0 {s}'); time.sleep(.9); r('st_leave 1500'); time.sleep(hold)
    r('st_goto 1 0 0'); time.sleep(2.5)
r('st_join'); time.sleep(3)
check('player joins and picks a team',  'alive=1' in r('st_team 3')); time.sleep(3)
run(1.2); a,t=res(); print(t)
check('map record saved', a['wr']>0, f"{a['wr']}s")
stages=[(int(s),float(w),int(p)) for s,w,p in re.findall(r'stage (\d+): wr=([\d.]+) replay=(\d)',t)]
check('every stage has its own record', len(stages)==7 and all(w>0 for _,w,_ in stages))
check('every stage has its own replay', all(p for *_,p in stages))
check('map replay saved','map replay=1' in t)
run(0.8); b,_=res(); check('faster run beats the record', 0<b['wr']<a['wr'], f"{a['wr']} -> {b['wr']}")
run(1.6); c,_=res(); check('slower run leaves it alone', abs(c['wr']-b['wr'])<.002)
r('st_say sm_srep 3'); time.sleep(2.5); w1=watching(); check('!srep 3 spectates stage 3', 'S3' in w1 or 'Stage 3' in w1, w1)
r('st_say sm_srep 5'); time.sleep(2.5); w2=watching(); check('!srep 5 switches stage', ('S5' in w2 or 'Stage 5' in w2), w2)
r('st_say sm_wrep'); time.sleep(2.5); w3=watching(); check('!wrep spectates the map record', w3!='none', w3)
r('st_team 3'); time.sleep(2); r('st_goto 2 0 4'); time.sleep(1)
r('st_say sm_saveloc'); time.sleep(.5); p1=re.search(r'pos=(\S+ \S+)',r('st_info')).group(1)
r('st_goto 2 0 6'); time.sleep(.6); p2=re.search(r'pos=(\S+ \S+)',r('st_info')).group(1)
r('st_say sm_tele'); time.sleep(.6); p3=re.search(r'pos=(\S+ \S+)',r('st_info')).group(1); d,_=res()
check('!saveloc and !tele return to the saved spot', d['cps']>=1 and p1==p3!=p2, f'{p1} / {p2} / {p3}')
check('!tele run cannot set records (practice mode)', d['practice']==1)
check('round never ended','round_ends=0' in r('st_info'))
print('\n%s'%('ALL PASSED' if not fails else f'{fails} FAILED')); sys.exit(bool(fails))
