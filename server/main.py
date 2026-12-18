from core import *
import media,voice
from fastapi import Request
import asyncio,shutil,contextlib,fcntl,sys
from fastapi import FastAPI,Depends,Header,WebSocket,APIRouter
from fastapi.responses import FileResponse,JSONResponse
from fastapi.middleware.trustedhost import TrustedHostMiddleware
from pydantic import BaseModel,Field
from typing import Literal

alerts.init()

@contextlib.asynccontextmanager
async def lifespan(app):
    with open(root/'service.lock','w') as f:
        fcntl.flock(f,fcntl.LOCK_EX|fcntl.LOCK_NB)
        if telegram_bridge.config:telegram_bridge.credentials()
        recover()
        stop=threading.Event()
        threads=[threading.Thread(target=t,args=(stop,),daemon=True) for t in (worker,alerts.run,alerts.incoming,telegram_bridge.run)]
        for t in threads:t.start()
        listener=None
        if not mock and os.getenv('TATA_CLOUD_CONFIG'):
            # The optional Tunnel endpoint shares the same modem, DB and active call.
            try:
                import cloud
                listener=asyncio.create_task(cloud.serve(sys.modules[__name__],os.environ['TATA_CLOUD_CONFIG']))
            except ImportError:
                print('Private mobile listener disabled: missing dependency',flush=True)
        try: yield
        finally:
            if listener:
                listener.cancel()
                await asyncio.gather(listener,return_exceptions=True)
            stop.set()
            for t in threads:t.join(2)

app=FastAPI(lifespan=lifespan,docs_url='/docs' if mock else None,redoc_url=None,openapi_url='/openapi.json' if mock else None)
prefix='/api/v1'
@app.get('/ui.css',include_in_schema=False)
def ui_styles():
    return FileResponse(Path(__file__).with_name('ui.css'),media_type='text/css',headers={'Cache-Control':'no-cache'})

@app.get('/appearance.js',include_in_schema=False)
def appearance_script():
    return FileResponse(Path(__file__).with_name('appearance.js'),media_type='text/javascript',headers={'Cache-Control':'no-cache'})

if not mock:
    @app.get('/messages.js',include_in_schema=False)
    def messages_script():
        return FileResponse(Path(__file__).with_name('messages.js'),media_type='text/javascript',headers={'Cache-Control':'no-store'})
    @app.get('/messages.css',include_in_schema=False)
    def messages_style():
        return FileResponse(Path(__file__).with_name('messages.css'),media_type='text/css',headers={'Cache-Control':'no-cache'})
    @app.get('/voice.js')
    def voice_script():return FileResponse(Path(__file__).with_name('voice.js'),media_type='text/javascript',headers={'Cache-Control':'no-store'})
    @app.get('/')
    def real_home():
        return FileResponse(Path(__file__).with_name('live.html'),headers={'Cache-Control':'no-store','X-Frame-Options':'DENY','Referrer-Policy':'no-referrer','Content-Security-Policy':"default-src 'self'; style-src 'self' 'unsafe-inline'; script-src 'self' 'unsafe-inline'; object-src 'none'; base-uri 'none'; frame-ancestors 'none'"})
if mock:
    app.add_middleware(TrustedHostMiddleware,allowed_hosts=['127.0.0.1','localhost','testserver'])
    @app.get('/')
    def home():return FileResponse(Path(__file__).with_name('index.html'))
    @app.post(prefix+'/demo')
    def demo(x_demo:str=Header()):
        if x_demo!='local': fail(403,'LOCAL_ONLY')
        with tx():
            token=secrets.token_urlsafe(32)
            sql("delete from clients where name='Mac Demo' and rowid not in (select rowid from clients order by rowid desc limit 10)")
            sql('insert into clients values(?,?,?,null)',digest(token),uid(),'Mac Demo')
            return {'token':token}

@app.exception_handler(HTTPException)
async def error(req,e):
    return JSONResponse(dict(code=e.detail,message=e.detail,request_id=uid(),retryable=e.status_code==503),status_code=e.status_code)
@app.exception_handler(__import__('fastapi').exceptions.RequestValidationError)
async def invalid(req,e): return await error(req,HTTPException(422,'INVALID_REQUEST'))
def auth(authorization:str=Header(default='')):
    with lock:
        r=sql('select id from clients where token=?',digest(authorization.removeprefix('Bearer '))).fetchone()
        if not r or not authorization.startswith('Bearer '): fail(401,'UNAUTHORIZED')
        return r[0]
api=APIRouter(prefix=prefix,dependencies=[Depends(auth)])
class Pair(BaseModel):
    code:str=Field(max_length=128)
    name:str=Field(default='iPhone',max_length=64)
@app.post(prefix+'/auth/pair')
def pair(x:Pair):
    with tx():
        if not sql('delete from pairing where hash=? and expires>?',digest(x.code),time.time()).rowcount:fail(401,'PAIR_FAILED')
        token=secrets.token_urlsafe(32)
        sql('insert into clients values(?,?,?,null)',digest(token),uid(),x.name)
        return dict(token=token)
@api.get('/auth/devices')
def devices():
    with lock:return [dict(r) for r in sql('select id,name from clients')]
@api.post('/auth/revoke')
def revoke(id:str=Depends(auth)):
    with tx():sql('delete from clients where id=?',id)
    return {}
@api.post('/auth/refresh')
def refresh(id:str=Depends(auth)):
    token=secrets.token_urlsafe(32)
    with tx():sql('update clients set token=? where id=?',digest(token),id)
    return dict(token=token)
class Push(BaseModel):token:str=Field(pattern='^[a-fA-F0-9]{32,256}$')
@api.post('/push/register')
def register(x:Push,id:str=Depends(auth)):
    with tx():sql('update clients set push=? where id=?',pack(x.token),id)
    return {}
@api.delete('/push')
def mute(id:str=Depends(auth)):
    with tx():sql('update clients set push=null where id=?',id)
    return {}
@api.get('/push/status')
def notification_state(id:str=Depends(auth)):
    return alerts.status(id)
@api.post('/push/bind')
def enable_native(x:alerts.Binding,id:str=Depends(auth)):
    return alerts.bind(id,x)
@api.post('/push/web')
def enable_web(x:alerts.WebSubscription,id:str=Depends(auth)):
    return alerts.subscribe(id,x)
@api.delete('/push/{channel}')
def unsubscribe(channel:Literal['web','native'],id:str=Depends(auth)):
    return alerts.unbind(id,channel)
class TestNotification(BaseModel):
    channel:Literal['alert','web']
@api.post('/push/test')
def notification_test(x:TestNotification,id:str=Depends(auth)):
    return alerts.test(id,x.channel)
@api.get('/device/status')
@api.get('/device/signal')
@api.get('/device/sim')
@api.get('/device/capabilities')
def status():
    with lock: pending=sql('select count(*) from forwarding').fetchone()[0]
    radio=None
    if not mock:
        try:
            info=json.loads(Path('/run/tatasim-radio.json').read_text())
            if 0 <= time.time()-info['checked'] < 900:radio=info
        except (OSError,ValueError,KeyError,TypeError):pass
    return dict(health,radio=radio,qmi_voice=not mock and os.path.exists(voice.qmi_client.SOCKET),voice_available=calls.available,telegram=bool(telegram_bridge.config),pending=pending,disk=round(shutil.disk_usage(root).free/2**30,1),at=now(),sim_id='sim-1',push=bool(alerts.apple_config()),backup=max([p.stem[5:] for p in (root/'backups').glob('daily*.enc')],default=None))
@api.post('/device/backup')
def snapshot():return dict(date=backup())

class Send(BaseModel):
    sim_id:Literal['sim-1']='sim-1'
    recipient:str=Field(max_length=32)
    content:str=Field(max_length=1600)
def idem(idempotency_key:str=Header(min_length=12,max_length=128)):return digest(idempotency_key)
@api.post('/sms/send',status_code=202)
def send(x:Send,key=Depends(idem)):
    with tx():return enqueue(x.recipient,x.content,key)
@api.get('/sms/messages')
@api.get('/sms/search')
def messages(before:float=1e12,limit:int=200,q:str='',peer:str=''):
    with lock:
        out=[]
        for row in sql("select value from objects where kind='sms' and created<? order by created desc",before):
            m=unpack(row[0])
            if not m.get('deleted') and (not peer or peer==m['peer']) and q.lower() in (m['peer']+m['content']).lower():out.append(m)
            if len(out)>=min(limit,500):break
        return out
@api.get('/sms/codes')
def codes():return [m for m in messages(limit=500) if m.get('code') and not m.get('incomplete')]
@api.get('/sms/conversations')
def conversations():
    groups={}
    for m in messages(limit=500):
        g=groups.setdefault(m['peer'],dict(last=m,unread=0))
        g['unread']+=not m['read']
    return list(groups.values())
def message(id):
    x=get(id)
    if not x or x['kind']!='sms' or x.get('deleted'):fail(404,'NOT_FOUND')
    return x
@api.get('/sms/messages/{id}')
def detail(id:str):
    with lock:return message(id)
class ThreadChange(BaseModel):
    id:str=Field(pattern=r'^[0-9a-f]{32}$')
    kind:Literal['pins','arch']
    enabled:bool=Field(strict=True)

def public_threads(prefs):
    return {key:prefs[key] for key in ('version','pins','arch')}

@api.get('/sms/preferences')
def preferences():
    with lock:return public_threads(thread_preferences())

@api.post('/sms/preferences')
def update_thread(change:ThreadChange):
    with tx():
        peer=message(change.id)['peer']
        return public_threads(set_thread(peer,change.kind,change.enabled))

class ReadBatch(BaseModel):
    ids:list[str]=Field(min_length=1,max_length=500)

@api.post('/sms/read')
def read_batch(batch:ReadBatch):
    # Only mark the specific messages that were displayed, not a newer arrival.
    if any(not re.fullmatch('[a-f0-9]{32}',n) for n in batch.ids):
        fail(422,'INVALID_ID')
    changed=0
    with tx():
        for item_id in dict.fromkeys(batch.ids):
            item=get(item_id)
            if (not item or item.get('kind')!='sms' or item.get('deleted') or
                item.get('direction')!='in' or item.get('read')):
                continue
            item['read']=True
            save('sms',item)
            changed+=1
    return {'changed':changed}

@api.post('/sms/messages/{id}/read')
def read(id:str):
    with tx():
        x=message(id)
        x['read']=True
        return save('sms',x)
@api.delete('/sms/messages/{id}')
def delete(id:str):
    with tx():
        x=message(id)
        if x['status'] in ('sending','queued'):fail(409,'BUSY')
        return save('sms',dict(id=id,deleted=True))
@api.post('/sms/messages/{id}/retry',status_code=202)
def retry(id:str,confirmed:bool=False,key=Depends(idem)):
    with tx():
        x=message(id)
        if x['status']!='failed' and not (confirmed and x['status']=='unknown'):fail(409,'CONFIRM_REQUIRED')
        return enqueue(x['peer'],x['content'],key)
@api.get('/contacts')
def contacts():
    with lock:return [c for c in items('contact',-1) if not c.get('deleted')]
class Contact(BaseModel):
    photo:str|None=Field(default=None,max_length=90000)
    name:str=Field(min_length=1,max_length=50)
    peer:str
    blocked:bool=False
@api.post('/contacts')
def add(x:Contact):
    with tx():
        peer=number(x.peer)
        key=digest('contact'+peer)
        photo=(get(key) or {}).get('photo') if x.photo is None else x.photo
        if photo:
            import base64
            try:
                if not photo.startswith('data:image/jpeg;base64,'): raise ValueError()
                raw=base64.b64decode(photo.split(',',1)[1],validate=True)
                if raw[:3]!=bytes([255,216,255]) or raw[-2:]!=bytes([255,217]):raise ValueError()
            except ValueError:fail(422,'INVALID_PHOTO')
        entry=dict(id=key,name=x.name,peer=peer,blocked=x.blocked)
        if photo:entry['photo']=photo
        return save('contact',entry)
@api.delete('/contacts/{id}')
def remove(id:str):
    with tx():
        if (get(id) or {}).get('kind')!='contact':fail(404,'NOT_FOUND')
        return save('contact',dict(id=id,deleted=True))
@api.get('/calls/policy')
def current():
    with tx():return policy()
class Policy(BaseModel):
    sim_id:Literal['sim-1']='sim-1'
    enabled:bool
    expected_version:int
    auto_close_minutes:Literal[15,30,60]|None=None
    hangup_active:bool=False
    contacts_only:bool|None=None
@api.put('/calls/policy')
def change(x:Policy,key=Depends(idem),client=Depends(auth)):
    with tx():
        h=digest(x.model_dump_json())
        row=sql('select * from requests where key=?',key).fetchone()
        if row:
            if h!=row['hash']:fail(409,'KEY_CONFLICT')
            return policy()
        if policy()['version']!=x.expected_version:fail(409,'STALE_POLICY')
        if x.contacts_only is not None:
            current=policy()
            if x.enabled!=current['enabled'] or x.auto_close_minutes or x.hangup_active:
                fail(409,'STALE_POLICY')
            current.update(contacts_only=x.contacts_only,version=current['version']+1,effective_at=now())
            sql('insert into requests values(?,?,?)',key,h,'policy')
            return save('policy',current,'call.policy.updated')
        if not x.enabled and calls.call:
            if calls.call['status']=='connected' and not x.hangup_active:fail(409,'CONFIRM_HANGUP')
            calls.end_reason='local_hangup'
        sql('insert into requests values(?,?,?)',key,h,'policy')
        return setpolicy(x.enabled,x.auto_close_minutes,client)
@api.get('/calls/history')
def history():
    with lock:return items('call')
@api.get('/calls/active')
def active(owner=Depends(auth)):return calls.snapshot(owner)
class Offer(BaseModel):
    sdp:str=Field(max_length=24000)
@api.post('/calls/media/offer')
async def offer(x:Offer,request:Request,owner=Depends(auth)):
    if not current()['enabled'] or not calls.available: fail(409,'CALLS_DISABLED')
    if len(media.sessions)>=4:fail(429,'MEDIA_BUSY')
    try:
        sdp=media.validate_sdp(x.sdp,request.client.host)
        return await asyncio.wait_for(media.Bridge(owner).negotiate(sdp),10)
    except Exception:fail(409,'MEDIA_SETUP')
@api.get('/calls/media/{session}')
def ready(session:str,owner=Depends(auth)):
    b=media.sessions.get(session)
    return {'ready':bool(b and b.owner==owner and b.ready())}
class Dial(BaseModel):
    route:Literal['at','qmi']='at'
    number:str=''
    session:str=''
    confirmed:bool=False
    tone:str=''
@api.post('/calls/dial')
def dial(x:Dial|None=None,key:str=Header(default='',alias='Idempotency-Key'),owner=Depends(auth)):
    with tx():
        if not policy()['enabled'] or not calls.available:fail(409,'CALLS_DISABLED')
        if not x or not x.confirmed or not 12<=len(key)<=128:fail(409,'CONFIRM_REQUIRED')
        if not health['online']:fail(503,'MODEM_OFFLINE')
        return calls.dial(x.number,x.session,owner,digest(key),x.route)
@api.post('/calls/{id}/{op}')
def action(id:str,op:Literal['answer','reject','hangup','dtmf'],x:Dial|None=None,owner=Depends(auth)):
    with tx():
        if op=='answer':
            if not policy()['enabled']:fail(409,'CALLS_DISABLED')
            if not x or not x.confirmed:fail(409,'CONFIRM_REQUIRED')
        return calls.action(id,op,x.session if x else '',owner,x.tone if x else '')
if mock:
    @api.post('/demo/sms')
    def simulate(x:Send):
        with tx():return incoming(number(x.recipient),x.content)
    @api.post('/demo/ring')
    def ring():
        with tx():return save('call',dict(peer='+8613900006666',status='missed' if policy()['enabled'] else 'blocked'))
@api.get('/sync')
def sync(after:int=0):
    with lock:
        return [dict(seq=r['seq'],type=r['kind'],resource_id=r['id'],occurred_at=r['at']) for r in sql('select * from events where seq>? and kind not like "audit.%" and kind not like "segments.%" order by seq limit 200',after)]
@api.websocket('/events',dependencies=[])
async def events(ws:WebSocket,after:int=0):
    await ws.accept()
    try:
        while True:
            auth(ws.headers.get('authorization',''))
            for event in sync(after):
                await ws.send_json(event)
                after=event['seq']
            await asyncio.sleep(.5)
    except HTTPException:await ws.close(1008)
    except Exception:return
app.include_router(api)
