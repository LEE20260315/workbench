import json, urllib.request as u, urllib.error
import os
# 硬编码口令已于 2026-12-23 移除；运行旧测试前设置这些环境变量（或改用 tests/prelaunch 的 env 约定）。
CODE = {
    '负责人': os.environ.get('WB_QA_BOSS_CODE', ''),
    '成员乙': os.environ.get('WB_QA_TANG_CODE', ''),
    '王婕': os.environ.get('WB_QA_WANG_CODE', ''),
    '刘忠光': os.environ.get('WB_QA_LIU_CODE', ''),
    '李嘉颖': os.environ.get('WB_QA_LIJ_CODE', ''),
    '黄霭霖': os.environ.get('WB_QA_HUANG_CODE', ''),
    '刘剑华': os.environ.get('WB_QA_LIUJ_CODE', ''),
    '何海荣': os.environ.get('WB_QA_HEH_CODE', ''),
}
BASE='https://8u2e7d4y.qwenwork.host'
def call(path,obj=None,tok=None):
    h={'Content-Type':'application/json'}
    if tok:h['Authorization']='Bearer '+tok
    req=u.Request(BASE+path,data=(json.dumps(obj).encode() if obj is not None else None),headers=h)
    try: r=u.urlopen(req,timeout=30); return r.status, r.read().decode()
    except urllib.error.HTTPError as e: return e.code, e.read().decode()[:120]
def J(path,tok): return json.loads(u.urlopen(u.Request(BASE+path,headers={'Authorization':'Bearer '+tok}),timeout=30).read())
def login(n,c):
    s,b=call('/api/login',{'name':n,'code':c}); return json.loads(b)['token'] if s==200 else None
R=[]
def t(name,ok,d=''): R.append((name,'PASS' if ok else 'FAIL',str(d)[:80]))
boss=login('负责人',CODE['负责人']); d=J('/api/bootstrap',boss); TID_ID={m['name']:m['id'] for m in d['members']}
tang_id=TID_ID['成员乙']; base_total=len(d['tasks'])
try:
    # promote 成员乙 to boss
    s,_=call('/api/member/update',{'member_id':tang_id,'role':'boss'},boss); t('提升成员乙为负责人',s==200,s)
    tang=login('成员乙',CODE['成员乙']); dt=J('/api/bootstrap',tang)
    t('成员乙现在是boss',dt['role']=='boss' and dt['isBoss']==True, dt['role'])
    t('成员乙可见全部任务', len(dt['tasks'])==base_total, f"{len(dt['tasks'])}/{base_total}")
    # self-demotion guard: 负责人 demote self
    s,b=call('/api/member/update',{'member_id':TID_ID['负责人'],'role':'member'},boss)
    t('禁止自我降级(400)', s==400, f"{s} {b[:40]}")
    # demote another boss (成员乙) by 负责人 -> allowed
    s,_=call('/api/member/update',{'member_id':tang_id,'role':'member'},boss); t('降级成员乙回成员',s==200,s)
    tang2=login('成员乙',CODE['成员乙']); dt2=J('/api/bootstrap',tang2)
    t('成员乙恢复成员(只见自己)', dt2['isBoss']==False and len(dt2['tasks'])<base_total, f"{dt2['role']} {len(dt2['tasks'])}")
finally:
    # ensure 成员乙 back to member
    call('/api/member/update',{'member_id':tang_id,'role':'member'},boss)
open(r'C:\Users\MR.Dong\.qwenworkcn\workspace\2026-12-21\mxwzpkmiypxry7v8\role.txt','w',encoding='utf-8').write('\n'.join(f'{a}: {b} {c}' for a,b,c in R))
print('\n'.join(f'{a}: {b} {c}' for a,b,c in R))
