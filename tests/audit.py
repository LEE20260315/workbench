import json, urllib.request as u, urllib.error, urllib.parse
from playwright.sync_api import sync_playwright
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
OUT=r'C:\Users\MR.Dong\.qwenworkcn\workspace\2026-12-21\mxwzpkmiypxry7v8\outputs'
A=[]  # findings
def chk(cat,name,ok,detail=''):
    A.append({'cat':cat,'name':name,'pass':bool(ok),'detail':str(detail)[:160]})
def call(path,obj=None,tok=None,method=None,raw=None):
    m=method or ('POST' if (obj is not None or raw is not None) else 'GET')
    h={'Content-Type':'application/json'}
    if tok:h['Authorization']='Bearer '+tok
    data=(json.dumps(obj).encode() if obj is not None else (raw.encode() if raw else None))
    req=u.Request(BASE+path,data=data,headers=h,method=m)
    try:
        r=u.urlopen(req,timeout=25); return r.status, r.read().decode()
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode()
def jget(path,tok):
    return json.loads(u.urlopen(u.Request(BASE+path,headers={'Authorization':'Bearer '+tok}),timeout=25).read())
def login(name,code):
    s,b=call('/api/login',{'name':name,'code':code})
    return (json.loads(b)['token'] if s==200 else None)

# ===== 1. AUTH =====
chk('认证','错误口令被拒(401)', login('负责人','WRONG') is None)
boss=login('负责人',CODE['负责人']); chk('认证','负责人登录成功', bool(boss))
lij=login('李嘉颖',CODE['李嘉颖']); chk('认证','成员登录成功', bool(lij))
s,_=call('/api/bootstrap',None,None); chk('认证','未登录访问bootstrap被拒(401)', s==401, s)
if boss:
    forged=boss[:-4]+('AAAA' if boss[-4:]!='AAAA' else 'BBBB')
    s,_=call('/api/bootstrap',None,forged); chk('认证','伪造/篡改令牌被拒(401)', s==401, s)

# ===== 2. ROLE DATA ISOLATION =====
if boss and lij:
    bt=jget('/api/bootstrap',boss); lt=jget('/api/bootstrap',lij)
    chk('隔离','负责人见全部任务', len(bt['tasks'])>=24, len(bt['tasks']))
    chk('隔离','成员只见自己相关任务', len(lt['tasks'])<len(bt['tasks']), f"member={len(lt['tasks'])} boss={len(bt['tasks'])}")
    # member must not see others' emails
    others=[m for m in lt['members'] if m['id']!=lt['me']]
    leak=[m for m in others if m.get('email')]
    chk('隔离','成员看不到他人邮箱', len(leak)==0, f"{len(leak)} leaked")

# ===== 3. BOSS CRUD FLOW =====
newid=None
if boss:
    s,b=call('/api/task/add',{'title':'审计探针任务ZZZ','category':'其他','owners':[1],'collaborators':[],'nodes':[{'name':'探针节点','member_id':1}],'description':'审计','links':[{'name':'x','url':'https://ok.com'}]},boss)
    newid=json.loads(b).get('task_id') if s==200 else None
    chk('CRUD','负责人创建任务', s==200 and newid, s)
    if newid:
        d=jget('/api/bootstrap',boss); t=[x for x in d['tasks'] if x['id']==newid][0]
        chk('CRUD','新任务可见+含节点', len(t['nodes'])==1 and t['title']=='审计探针任务ZZZ')
        s2,_=call('/api/task/status',{'id':newid,'status':'doing'},boss); chk('CRUD','推进状态', s2==200, s2)
        s3,_=call('/api/task/pin',{'id':newid,'pinned':True},boss); chk('CRUD','置顶', s3==200, s3)
        s4,_=call('/api/comment',{'task_id':newid,'body':'审计评论'},boss); chk('CRUD','评论', s4==200, s4)
        d2=jget('/api/bootstrap',boss); t2=[x for x in d2['tasks'] if x['id']==newid][0]
        chk('CRUD','评论计数=1', t2.get('comment_count')==1, t2.get('comment_count'))
        s5,_=call('/api/task/delete',{'id':newid},boss); chk('CRUD','删除任务', s5==200, s5)
        gone=all(x['id']!=newid for x in jget('/api/bootstrap',boss)['tasks']); chk('CRUD','删除后不可见', gone)
        sc,bs=call('/api/comments?task_id=%d'%newid,boss); crows=json.loads(bs) if sc==200 else []
        chk('CRUD','删除级联清评论', len(crows)==0, f"{len(crows)} orphan")

# ===== 4. MEMBER PRIVILEGE ESCALATION (must be blocked) =====
if lij:
    s,_=call('/api/member/add',{'name':'黑客'},lij); chk('越权','成员加人被拒(403)', s==403, s)
    s,_=call('/api/task/add',{'title':'x','owners':[2]},lij); chk('越权','成员建任务被拒(403)', s==403, s)
    s,_=call('/api/task/delete',{'id':1005},lij); chk('越权','成员删任务被拒(403)', s==403, s)
    s,_=call('/api/task/pin',{'id':1005,'pinned':True},lij); chk('越权','成员置顶被拒(403)', s==403, s)
    s,_=call('/api/pending',None,lij); chk('越权','成员取全量待发送被拒(403)', s==403, s)
    # IDOR: toggle a node not belonging to lij
    bt=jget('/api/bootstrap',boss) if boss else None
    foreign=None
    if bt:
        for t in bt['tasks']:
            for n in t['nodes']:
                if n['member_id']!=lt['me']: foreign=n['id']; break
            if foreign: break
    if foreign:
        s,_=call('/api/node/toggle',{'id':foreign,'done':True},lij); chk('越权','成员改他人节点被拒(403)', s==403, s)

# ===== 5. INJECTION / XSS =====
s,_=call('/api/login',{'name':'负责人&active=eq.false','code':'x'}); chk('注入','PostgREST过滤注入无效', s in(401,400), s)
if boss:
    s,b=call('/api/task/add',{'title':'<script>alert(1)</script>','owners':[1],'collaborators':[],'nodes':[]},boss)
    xid=json.loads(b).get('task_id') if s==200 else None
    if xid:
        t=[x for x in jget('/api/bootstrap',boss)['tasks'] if x['id']==xid][0]
        chk('XSS','危险标题原样存储(前端需转义)', t['title']=='<script>alert(1)</script>')
        call('/api/task/delete',{'id':xid},boss)
    # link scheme rejection
    s,b=call('/api/task/add',{'title':'linkprobe','owners':[1],'collaborators':[],'nodes':[],'links':[{'name':'evil','url':'javascript:alert(1)'}]},boss)
    lid=json.loads(b).get('task_id') if s==200 else None
    if lid:
        t=[x for x in jget('/api/bootstrap',boss)['tasks'] if x['id']==lid][0]
        chk('XSS','javascript:链接被过滤', len(t.get('links',[]))==0, t.get('links'))
        call('/api/task/delete',{'id':lid},boss)

# ===== 6. VALIDATION =====
if boss:
    s,_=call('/api/task/add',{'title':'   ','owners':[1]},boss); chk('校验','空标题被拒', s==400, s)
    s,_=call('/api/task/status',{'id':1005,'status':'bogus'},boss); chk('校验','非法状态被拒', s==400, s)
    s,_=call('/api/comment',{'task_id':1005,'body':'  '},boss); chk('校验','空评论被拒', s==400, s)

# ===== 7. REMINDERS SCOPE =====
if boss and lij:
    sb,bb=call('/api/reminders/preview',None,boss); bi=json.loads(bb).get('items',[]) if sb==200 else []
    sl,bl=call('/api/reminders/preview',None,lij); li=json.loads(bl).get('items',[]) if sl==200 else []
    chk('提醒','负责人预览含多成员', len(bi)>=len(li), f"boss={len(bi)} member={len(li)}")
    chk('提醒','成员只收到自己的', all(i.get('name')=='李嘉颖' for i in li), f"{len(li)}")

# ===== 8. UI SMOKE (boss) =====
errs=[]
with sync_playwright() as pw:
    br=pw.chromium.launch(); ctx=br.new_context(viewport={'width':1440,'height':900}); pg=ctx.new_page()
    pg.on('pageerror',lambda e: errs.append(str(e)[:120]))
    pg.goto(BASE+'/',wait_until='domcontentloaded'); pg.wait_for_timeout(700)
    pg.evaluate("(t)=>localStorage.setItem('wb_token',t)",boss or '')
    pg.goto(BASE+'/',wait_until='domcontentloaded'); pg.wait_for_timeout(2000)
    pg.evaluate("()=>{var t=document.querySelector('.tab[data-v=board]');if(t)t.click();}"); pg.wait_for_timeout(500)
    pg.evaluate("()=>{var c=document.querySelector('.tt.clkrow');if(c)c.click();}"); pg.wait_for_timeout(500)
    chk('UI','看板渲染+点行开详情+无JS报错', pg.evaluate("()=>document.getElementById('mDetail').classList.contains('on')") and not errs, errs)
    pg.screenshot(path=OUT+r'\audit_final.png', clip={'x':0,'y':0,'width':1440,'height':640})
    br.close()

# summary
passed=sum(1 for x in A if x['pass']); total=len(A)
res={'summary':f'{passed}/{total} PASS','findings':A}
open(r'C:\Users\MR.Dong\.qwenworkcn\workspace\2026-12-21\mxwzpkmiypxry7v8\audit.txt','w',encoding='utf-8').write(json.dumps(res,ensure_ascii=False,indent=1))
print(f'{passed}/{total} PASS; FAILS:', [x['name'] for x in A if not x['pass']])
