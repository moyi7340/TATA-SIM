from store import *
from voice import calls
import telegram_bridge
import pdu,modem,re,alerts
from fastapi import HTTPException
health=dict(mode='demo' if mock else 'serial',online=mock,signal=-85 if mock else None,voice_verified=False,model='SIM7600 · 模拟' if mock else '待连接',version='1.10.0')
def fail(status,code): raise HTTPException(status,code)
def number(s):
    s=re.sub(r'[ ()-]','',s)
    if not re.fullmatch(r'\+?[0-9]{3,15}',s): fail(422,'INVALID_NUMBER')
    return s
def otp(s):
    if not re.search('验证码|校验码|动态码|驗證碼|code|otp|密码',s,re.I): return None
    return next((v for v in re.findall(r'(?<![A-Za-z0-9])[A-Za-z0-9]{4,8}(?![A-Za-z0-9])',s) if any(c.isdigit() for c in v)),None)

def thread_preferences():
    # Keep the actual numbers inside a single encrypted object, never in an
    # event name, URL, key, or a persistent browser preference.
    key=digest('tatasim.sms.threads.v1')
    return get(key) or dict(id=key,pins=[],arch=[],version=0)

def set_thread(peer,kind,enabled):
    prefs=thread_preferences()
    values=prefs[kind]
    if (peer in values)!=enabled:
        if enabled:values.insert(0,peer)
        else:values.remove(peer)
        prefs['version']+=1
        save('threads',prefs)
    return prefs

def incoming(peer,body,created=None,**extra):
    set_thread(peer,'arch',False)
    mute=any(not c.get('deleted') and c.get('peer')==peer and c.get('blocked') for c in items('contact',-1))
    x=dict(peer=peer,content=body,direction='in',status='received',code=otp(body),read=False,muted=mute,**extra)
    if created: x['created']=created
    return save('sms',x,'sms.received')

def receive(raw):
    try: peer,body,stamp,ref,total,index=pdu.deliver(raw)
    except (ValueError,IndexError,UnicodeError): return False
    with tx():
        if not sql('insert or ignore into seen values(?)',digest(raw.upper())).rowcount: return True
        if ref:
            group=digest(peer+'|'+ref+'|'+str(total))
            part=get(group)
            if not part or part.get('complete') or time.time()-part['created']>86400:
                part=dict(id=group,parts={},message=uid())
            part['parts'][str(index)]=body
            complete=len(part['parts'])==total
            part['complete']=complete
            save('segments',part)
            body=''.join(part['parts'].get(str(i),'[…]') for i in range(1,total+1))
            msg=incoming(peer,body,id=part['message'],segments=total,incomplete=not complete)
            if not complete: return True
        else: msg=incoming(peer,body)
        telegram_bridge.queue_message(msg)
    if not msg['muted']: alerts.emit('sms',msg['id'])
    return True

def enqueue(peer,body,key):
    peer=number(peer)
    if not body.strip() or len(body)>1600: fail(422,'INVALID_CONTENT')
    d,chunks=pdu.parts(body)
    cost=len(chunks)
    if cost>10: fail(422,'TOO_LONG')
    h=digest(peer+'|'+body)
    row=sql('select * from requests where key=?',key).fetchone()
    if row:
        if row['hash']!=h: fail(409,'KEY_CONFLICT')
        return get(row['id'])
    if not health['online']: fail(503,'MODEM_OFFLINE')
    for seconds,limit in [(60,10),(86400,100)]:
        if sql('select coalesce(sum(cost),0) from queue where at>?',time.time()-seconds).fetchone()[0]+cost>limit: fail(429,'SMS_LIMIT')
    set_thread(peer,'arch',False)
    x=save('sms',dict(peer=peer,content=body,direction='out',read=True,status='queued',encoding='UCS-2' if d else 'GSM-7',segments=cost,refs=[]))
    sql('insert into requests values(?,?,?)',key,h,x['id'])
    sql('insert into queue values(?,?,?,?)',x['id'],'queued',time.time(),cost)
    return x

def state(id,status):
    x=get(id)
    x['status']=status
    sql('update queue set state=? where id=?',status,id)
    save('sms',x,'sms.'+status)
def recover():
    with tx():
        for r in sql("select id from queue where state='sending'").fetchall(): state(r[0],'unknown')
        if not mock:
            for r in sql("select id from queue where state='queued'").fetchall(): state(r[0],'failed')
        if mock and not get('seed'):
            save('internal',dict(id='seed'))
            for i,(n,b) in enumerate([('10010','您的本月账单已生成，登录中国联通 App 即可查看。'),('95588','您的验证码为 583291，5 分钟内有效，请勿向他人透露。'),('+8613900006666','周末几点到？我去接你。'),('10690001','登录验证码 829105，请勿转发。')]):
                m=incoming(n,b,time.time()-[45,126,2320,86400][i])
                if i==3: m['read']=True;save('sms',m)
            save('contact',dict(name='陈晨',peer='+8613900006666',blocked=False))
        policy()

def setpolicy(on,minutes,by='system'):
    old=get('policy') or {}
    if on and not mock and (not calls.available or not health['online']): fail(409,'VOICE_UNVERIFIED')
    x=save('policy',dict(id='policy',contacts_only=old.get('contacts_only',False),enabled=on,sim_id='sim-1',expires_at=now(time.time()+60*minutes) if on and minutes else None,version=old.get('version',0)+1,effective_at=now(),closing_after_call=False),'call.policy.updated')
    save('audit',dict(by=by,enabled=on,version=x['version']))
    return x
def policy():
    x=get('policy')
    if not x or x.get('expires_at') and now()>=x['expires_at']: return setpolicy(False,None)
    return x
def worker(stop):
    port=None
    scan=0
    while not stop.wait(.08 if calls.call else .2):
        try:
            with tx(): policy()
            if not mock:
                if not port:
                    port=modem.Modem(os.environ['AT_PORT'])
                    calls.setup(port)
                calls.tick(port,policy)
                if calls.call:
                    if (port.scan or time.time()>scan) and calls.call['status']=='connected':
                        port.scan=True
                        scan=time.time()+15
                        port.ring=False
                        port.poll(receive)
                    continue
                if time.time()>scan:
                    port.check_sim()
                    health.update(model=port.model,signal=port.signal(),online=True,**port.network())
                    scan=time.time()+15
                    port.scan=True
                port.poll(receive)
                if port.ring or calls.call:continue
            with tx():
                if calls.call:continue
                row=sql("select id from queue where state='queued' order by at limit 1").fetchone()
                if not row: continue
                id=row[0]
                x=get(id)
                if not mock and time.time()-x['created']>120:
                    state(id,'failed')
                    continue
                state(id,'sending')
                calls.busy=True
            def reference(ref):
                with tx():
                    x=get(id)
                    x['refs'].append(ref)
                    save('sms',x)
            result='unknown'
            try:
                if mock:
                    stop.wait(.42)
                    result='submitted'
                else: result=port.send(x['peer'],x['content'],reference)
            finally:
                calls.busy=False
                with tx(): state(id,result)
                if result!='submitted': alerts.emit('failed',id)
        except Exception as exc:
            print('gateway:',type(exc).__name__,flush=True)
            health.update(online=False,signal=None)
            calls.available=False
            calls.disconnect(port,'modem_fault')
            if port: port.port.close()
            port=None
            scan=0
            stop.wait(4)

    if port:
        calls.disconnect(port,'shutdown')
        port.port.close()
