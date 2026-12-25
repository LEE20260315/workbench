import json, urllib.request as u, urllib.error
from concurrent.futures import ThreadPoolExecutor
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
    data=json.dumps(obj).encode() if obj is not None else None
    req=u.Request(BASE+path,data=data,headers=h)
    try: r=u.urlopen(req,timeout=30); return r.status, r.read().decode()
    except urllib.error.HTTPError as e: return e.code, e.read().decode()[:120]
def J(path,tok): return json.loads(u.urlopen(u.Request(BASE+path,headers={'Authorization':'Bearer '+tok}),timeout=30).read())
def login(n,c):
    s,b=call('/api/login',{'name':n,'code':c}); return json.loads(b)['token'] if s==200 else None
R=[]
def t(name,ok,d=''): R.append((name,'PASS' if ok else 'FAIL',str(d)[:80]))

boss=login('负责人',CODE['负责人']); d=J('/api/bootstrap',boss); ID={m['name']:m['id'] for m in d['members']}
tang=login('成员乙',CODE['成员乙']); liu=login('刘忠光',CODE['刘忠光']); lij=login('李嘉颖',CODE['李嘉颖'])
# create task with 3 nodes for 3 members
s,b=call('/api/task/add',{'title':'CONC并发测试ZZZ','owners':[ID['负责人']],'collaborators':[ID['成员乙']],
  'nodes':[{'name':'节点-成员乙','member_id':ID['成员乙']},{'name':'节点-刘忠光','member_id':ID['刘忠光']},{'name':'节点-李嘉颖','member_id':ID['李嘉颖']}]},boss)
TID=json.loads(b)['task_id'] if s==200 else None
t('建并发任务',bool(TID),TID)
T=[x for x in J('/api/bootstrap',boss)['tasks'] if x['id']==TID][0]
node_by={n['member_id']:n['id'] for n in T['nodes']}

def toggle(tok,mid): return call('/api/node/toggle',{'id':node_by[mid],'done':True},tok)
def comment(tok,nm): return call('/api/comment',{'task_id':TID,'body':nm+'并发评论'},tok)
def adv(tok,st): return call('/api/task/status',{'id':TID,'status':st},tok)

# fire concurrently
with ThreadPoolExecutor(max_workers=8) as ex:
    futs=[]
    for nm,tok in [('成员乙',tang),('刘忠光',liu),('李嘉颖',lij)]:
        futs.append(ex.submit(toggle,tok,ID[nm]))
        futs.append(ex.submit(comment,tok,nm))
    futs.append(ex.submit(adv,tang,'doing'))
    futs.append(ex.submit(adv,boss,'review'))
    results=[f.result() for f in futs]
codes=[r[0] for r in results]
t('并发操作无500/无失败', all(c in (200,) for c in codes), codes)

# verify integrity
T2=[x for x in J('/api/bootstrap',boss)['tasks'] if x['id']==TID][0]
done=sum(1 for n in T2['nodes'] if n['done'])
t('并发勾选无丢失(3/3完成)', done==3, f"{done}/3")
cc=J('/api/comments?task_id=%d'%TID,boss)
bodies=[c['body'] for c in cc]
t('并发评论无丢失(3条不同)', len(cc)==3 and len(set(bodies))==3, f"n={len(cc)}")
t('状态最终有效(未损坏)', T2['status'] in ('doing','review'), T2['status'])
acts=J('/api/activity?task_id=%d'%TID,boss)
t('活动日志记录到多人', len(set(a.get('actor') for a in acts))>=3, f"actors={len(set(a.get('actor') for a in acts))}")

# concurrent creates: 10 tasks at once
def mk(i): return call('/api/task/add',{'title':f'CONC批量{i}ZZZ','owners':[ID['负责人']],'collaborators':[],'nodes':[]},boss)
with ThreadPoolExecutor(max_workers=10) as ex:
    ids=[json.loads(ex.submit(mk,i).result()[1]).get('task_id') for i in range(10)]
uniq=set(x for x in ids if x)
t('并发创建10任务ID唯一', len(uniq)==10, f"uniq={len(uniq)}")
# cleanup all created
for x in ids:
    if x: call('/api/task/delete',{'id':x},boss)
call('/api/task/delete',{'id':TID},boss)
left=[x['id'] for x in J('/api/bootstrap',boss)['tasks'] if 'ZZZ' in x['title']]
t('并发测试数据已清理', len(left)==0, left)

open(r'C:\Users\MR.Dong\.qwenworkcn\workspace\2026-12-21\mxwzpkmiypxry7v8\conc.txt','w',encoding='utf-8').write('\n'.join(f'{a}: {b} {c}' for a,b,c in R))
print('\n'.join(f'{a}: {b} {c}' for a,b,c in R))
