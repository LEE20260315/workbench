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
def call(path,obj=None,tok=None,method=None):
    m=method or ('POST' if obj is not None else 'GET')
    h={'Content-Type':'application/json'}
    if tok:h['Authorization']='Bearer '+tok
    data=json.dumps(obj).encode() if obj is not None else None
    req=u.Request(BASE+path,data=data,headers=h,method=m)
    try: r=u.urlopen(req,timeout=30); return r.status, r.read().decode()
    except urllib.error.HTTPError as e: return e.code, e.read().decode()[:120]
    except Exception as e: return -1, str(e)[:120]
def J(path,tok):
    req=u.Request(BASE+path,headers={'Authorization':'Bearer '+tok}); return json.loads(u.urlopen(req,timeout=30).read())
def login(name,code):
    s,b=call('/api/login',{'name':name,'code':code}); return (json.loads(b)['token'] if s==200 else None)
def mid(name): return {m['name']:m['id'] for m in MEMBERS}.get(name)
R=[]
def t(step,cond,detail=''): R.append((step,'PASS' if cond else 'FAIL',str(detail)[:90]))

# member ids
bt0=login('负责人',CODE['负责人'])
boss=bt0
d0=J('/api/bootstrap',boss); MEMBERS=d0['members']
ID={m['name']:m['id'] for m in MEMBERS}

# ===== PHASE A: 负责人发起 =====
s,b=call('/api/task/add',{'title':'WF季度资产盘点ZZZ','category':'资产','owners':[ID['负责人']],'collaborators':[ID['成员乙'],ID['王婕']],'nodes':[{'name':'盘点表下发','member_id':ID['成员乙']},{'name':'实地盘点','member_id':ID['刘忠光']},{'name':'结果汇总','member_id':ID['李嘉颖']}],'description':'工作流测试','links':[{'name':'模板','url':'https://example.com/t.xlsx'}],'priority':'高','due_date':'2026-12-28'},boss)
TID=json.loads(b)['task_id'] if s==200 else None
t('A1 负责人发起任务',s==200 and TID, s)

def sees(tok):
    dd=J('/api/bootstrap',tok); return any(x['id']==TID for x in dd['tasks'])
for nm in ['负责人','成员乙','王婕','刘忠光','李嘉颖']:
    tk=login(nm,{'负责人':CODE['负责人'],'成员乙':CODE['成员乙'],'王婕':CODE['王婕'],'刘忠光':CODE['刘忠光'],'李嘉颖':CODE['李嘉颖'],'黄霭霖':CODE['黄霭霖'],'刘剑华':CODE['刘剑华'],'何海荣':CODE['何海荣']}[nm])
    t(f'A2 {nm} 应看到任务', bool(tk) and sees(tk), tk and 'seen' or 'login-fail')
for nm in ['何海荣','刘剑华','黄霭霖']:
    tk=login(nm,{'刘剑华':CODE['刘剑华'],'黄霭霖':CODE['黄霭霖'],'何海荣':CODE['何海荣']}[nm])
    t(f'A3 {nm} 不应看到任务', bool(tk) and not sees(tk), tk and ('LEAK' if sees(tk) else 'ok'))

# ===== PHASE B: 成员乙(主办) 操作 =====
tang=login('成员乙',CODE['成员乙'])
d=J('/api/bootstrap',tang); T=[x for x in d['tasks'] if x['id']==TID][0]
node_tang=[n for n in T['nodes'] if n['member_id']==ID['成员乙']][0]
s,_=call('/api/node/toggle',{'id':node_tang['id'],'done':True},tang); t('B1 成员乙勾选自己节点',s==200,s)
s,_=call('/api/comment',{'task_id':TID,'body':'成员乙：盘点表已下发到各部门'},tang); t('B2 成员乙回复',s==200,s)
s,_=call('/api/task/status',{'id':TID,'status':'doing'},tang); t('B3 成员乙(主办)推进状态',s==200,s)
s,_=call('/api/task/delete',{'id':TID},tang); t('B4 成员乙删任务被拒',s==403,s)
s,_=call('/api/member/add',{'name':'x'},tang); t('B5 成员乙加人被拒',s==403,s)
node_liu=[n for n in T['nodes'] if n['member_id']==ID['刘忠光']][0]
s,_=call('/api/node/toggle',{'id':node_liu['id'],'done':True},tang); t('B6 成员乙改他人节点被拒(IDOR)',s==403,s)

# 刘忠光 节点+回复
liu=login('刘忠光',CODE['刘忠光'])
s,_=call('/api/node/toggle',{'id':node_liu['id'],'done':True},liu); t('B7 刘忠光勾选自己节点',s==200,s)
s,_=call('/api/comment',{'task_id':TID,'body':'刘忠光：实地盘点完成，差异3项'},liu); t('B8 刘忠光回复',s==200,s)
lij=login('李嘉颖',CODE['李嘉颖'])
s,_=call('/api/comment',{'task_id':TID,'body':'李嘉颖：收到，正在汇总'},lij); t('B9 李嘉颖回复',s==200,s)

# ===== PHASE C: 负责人汇总 =====
dd=J('/api/bootstrap',boss); T=[x for x in dd['tasks'] if x['id']==TID][0]
t('C1 评论数=3',T.get('comment_count')==3,T.get('comment_count'))
t('C2 节点完成2/3',sum(1 for n in T['nodes'] if n['done'])==2, f"{sum(1 for n in T['nodes'] if n['done'])}/{len(T['nodes'])}")
t('C3 状态=doing',T['status']=='doing',T['status'])
acts=J('/api/activity?task_id=%d'%TID,boss)
actors=set(a.get('actor') for a in acts)
t('C4 活动日志含多操作人', len(acts)>=5 and len(actors)>=3, f"n={len(acts)} actors={len(actors)}")
s,_=call('/api/task/pin',{'id':TID,'pinned':True},boss); t('C5 负责人置顶',s==200,s)
s,_=call('/api/task/status',{'id':TID,'status':'review'},boss); t('C6 推进到待验收',s==200,s)

# ===== PHASE D: 清理 + 级联 =====
s,_=call('/api/task/delete',{'id':TID},boss); t('D1 删除任务',s==200,s)
gone=all(x['id']!=TID for x in J('/api/bootstrap',boss)['tasks']); t('D2 删除后不可见',gone)
cc=J('/api/comments?task_id=%d'%TID,boss); t('D3 评论已级联清理',len(cc)==0,len(cc))
ac=J('/api/activity?task_id=%d'%TID,boss); t('D4 活动已级联清理',len(ac)==0,len(ac))

# ===== PHASE E: 对抗性边界 =====
long='测'*600
s,b=call('/api/task/add',{'title':long,'owners':[ID['负责人']],'collaborators':[],'nodes':[]},boss)
sid=json.loads(b).get('task_id') if s==200 else None
t('E1 超长标题可处理',s==200,s)
if sid:
    tt=[x for x in J('/api/bootstrap',boss)['tasks'] if x['id']==sid][0]
    t('E1b 超长标题回读一致',tt['title']==long,len(tt['title']))
    call('/api/task/delete',{'id':sid},boss)
s,b=call('/api/task/add',{'title':'emoji🎯&符号<>&"\'','owners':[ID['负责人']],'collaborators':[],'nodes':[{'name':'','member_id':ID['成员乙']},{'name':'ok节点','member_id':ID['成员乙']}]},boss)
sid=json.loads(b).get('task_id') if s==200 else None
if sid:
    tt=[x for x in J('/api/bootstrap',boss)['tasks'] if x['id']==sid][0]
    t('E2 特殊字符标题存储正确',tt['title']=='emoji🎯&符号<>&"\'')
    t('E2b 空名节点被过滤',len(tt['nodes'])==1,len(tt['nodes']))
    s,_=call('/api/comment',{'task_id':sid,'body':'x'*3000},boss)
    cb=J('/api/comments?task_id=%d'%sid,boss)
    t('E3 超长评论截断<=2000',cb and len(cb[0]['body'])<=2000, len(cb[0]['body']) if cb else 'none')
    call('/api/task/delete',{'id':sid},boss)
s,_=call('/api/task/add',{'title':'','owners':[1]},boss); t('E4 空标题拒绝',s==400,s)
s,_=call('/api/task/status',{'id':999999,'status':'doing'},boss); t('E5 不存在任务改状态(不崩)',s in(200,404,400,500) and s!=500,s)
s,_=call('/api/task/pin',{'id':999999,'pinned':True},boss); t('E6 不存在任务置顶(不崩)',s!=500,s)

open(r'C:\Users\MR.Dong\.qwenworkcn\workspace\2026-12-21\mxwzpkmiypxry7v8\wf.txt','w',encoding='utf-8').write('\n'.join(f'{a}: {b}  {c}' for a,b,c in R))
fails=[a for a,b,c in R if b=='FAIL']
print(f'{len(R)-len(fails)}/{len(R)} PASS; FAILS={fails}')
