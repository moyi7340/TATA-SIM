"""Dedicated Cloudflare Access entry point. Never listens on a TCP interface."""
import asyncio
import contextlib
import hashlib
import json
import os
import re
import socket
import stat
import time
import unicodedata
from collections import deque
from pathlib import Path

import httpx
import jwt
import uvicorn
from starlette.requests import Request
from starlette.responses import FileResponse, HTMLResponse, JSONResponse
from starlette.websockets import WebSocket, WebSocketDisconnect

import media
import alerts
from phone_auth import Devices, COOKIE, RENEW_AFTER

HERE = Path(__file__).resolve().parent
SOCKET = Path('/run/tatasim-web/mobile.sock')
ASSETS = {
    '/appearance.js':'text/javascript', '/ui.css':'text/css',
    '/voice.js':'text/javascript', '/mobile.js':'text/javascript',
    '/messages.js':'text/javascript', '/messages.css':'text/css',
    '/phone-audio.js':'text/javascript', '/apple-touch-icon.png':'image/png',
    '/manifest.webmanifest':'application/manifest+json',
}
API = re.compile(
    r'/api/v1/(?:auth/revoke|device/(?:status|backup)|contacts(?:/[a-f0-9]{64})?|'
    r'push/(?:status|bind|native|web|test)|'
    r'sms/(?:send|read|preferences|messages(?:/[a-f0-9]{32}(?:/read)?)?)|'
    r'calls/(?:active|history|policy|dial|media/[a-f0-9]{32}|'
    r'[a-f0-9]{32}/(?:answer|reject|hangup|dtmf)))'
)
NEVER_CACHE = {
    'cache-control':'private, no-store, max-age=0',
    'cloudflare-cdn-cache-control':'no-store',
    'x-frame-options':'DENY', 'referrer-policy':'no-referrer',
    'x-content-type-options':'nosniff',
    'permissions-policy':'microphone=(self), camera=(), geolocation=()',
    'strict-transport-security':'max-age=2592000',
}


def incoming_identity(gw, peer):
    """Called under the gateway lock with only the current modem-supplied peer."""
    if not isinstance(peer,str):
        return None
    number=re.sub(r'[ ()-]','',peer)
    if re.fullmatch(r'00[1-9][0-9]{6,14}',number):
        number='+'+number[2:]
    if not re.fullmatch(r'(?:\+[1-9][0-9]{2,14}|[0-9]{3,15})',number) or not number.strip('0'):
        return None
    identity={'number':number}
    # Prefer a full exact match. Only try complete country-specific equivalents,
    # never a suffix of a longer number or a name supplied by the caller.
    equivalents=[]
    for code,pattern in [('86',r'1[3-9][0-9]{9}'),('1',r'[2-9][0-9]{2}[2-9][0-9]{6}')]:
        part=re.fullmatch(r'(?:\+?'+code+r')?('+pattern+r')',number)
        if part:
            local=part[1]
            equivalents.extend(['+'+code+local,code+local,local,'00'+code+local])
    def matched_name(candidate):
        record=gw.get(gw.digest('contact'+candidate))
        if (not record or record.get('deleted') or record.get('kind')!='contact'
                or record.get('peer')!=candidate or not isinstance(record.get('name'),str)):
            return ''
        cleaned=''.join(c for c in record['name'] if unicodedata.category(c) not in ('Cc','Cf'))
        return ' '.join(cleaned.split())[:50]
    name=matched_name(number)
    if not name and equivalents:
        names={matched_name(n) for n in set(equivalents) if n!=number}
        names.discard('')
        if len(names)==1:
            name=names.pop()
    if name and name!=number:
        identity['name']=name
    return identity


class Access:
    """Validate the signature, issuer, app audience and exact user, including for WSS."""
    def __init__(self, config):
        team, self.host = config['team'], config['host']
        self.email, self.aud = config['email'].lower(), config['aud']
        label = r'[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?'
        if not (re.fullmatch(label, team) and re.fullmatch(label+r'(?:\.'+label+r'){2,}', self.host)
                and re.fullmatch('[a-f0-9]{64}', self.aud) and
                re.fullmatch(r'[^@\s*]+@[^@\s*]+', self.email)):
            raise ValueError('Invalid Cloudflare settings')
        self.origin = 'https://' + self.host
        self.issuer = 'https://' + team + '.cloudflareaccess.com'
        self.keys = {}
        self.updated = self.attempted = -1e9
        self.lock = asyncio.Lock()

    async def key(self, kid):
        async with self.lock:
            now = time.monotonic()
            if kid in self.keys and now-self.updated < 1800:
                return self.keys[kid]
            if now-self.attempted < 15:
                raise ValueError('No current key')
            self.attempted = now
            async with httpx.AsyncClient(trust_env=False,timeout=5) as client:
                response = await client.get(self.issuer+'/cdn-cgi/access/certs')
                response.raise_for_status()
                self.keys = {k['kid']:jwt.PyJWK(k,algorithm='RS256').key for k in
                             response.json()['keys'] if k['kty']=='RSA' and k.get('use','sig')=='sig'}
            self.updated = now
            return self.keys[kid]

    def permits(self, req):
        if req.headers.getlist('host') != [self.host]:
            return None
        origins = req.headers.getlist('origin')
        if origins and origins != [self.origin]:
            return None
        if (req.scope['type']=='websocket' or req.method not in ('GET','HEAD')) and not origins:
            return None
        if req.headers.get('sec-fetch-site') in ('cross-site','same-site') and req.scope.get('path') not in ('/','/phone/'):
            return False
        return True

    async def verify(self, req):
        if not self.permits(req):
            return None
        values = req.headers.getlist('cf-access-jwt-assertion')
        if len(values)!=1 or len(values[0])>12000:
            return None
        try:
            header = jwt.get_unverified_header(values[0])
            if header.get('alg') != 'RS256':
                return None
            public_key = await self.key(header['kid'])
            claims = jwt.decode(values[0], public_key, algorithms=['RS256'], audience=self.aud,
                                issuer=self.issuer, options={'require':['exp','iat','email','aud','iss','sub']})
            if (claims['email'].casefold() == self.email and isinstance(claims['sub'],str) and claims['sub']
                    and isinstance(claims['exp'],int) and isinstance(claims['iat'],int)):
                claims['_ticket']=hashlib.sha256(values[0].encode()).hexdigest()
                return claims
        except (ValueError,KeyError,TypeError,AttributeError,httpx.HTTPError,jwt.PyJWTError):
            pass
        return None


class CloudSite:
    """Cookie authentication is confined to this host. LAN clients still use bearer tokens."""
    def __init__(self, gateway, settings):
        self.gw = gateway
        self.access = Access(settings)
        self.devices = Devices(self.access)
        # No path is exempted by default. Only the dedicated device namespace
        # can use a previously approved credential without a new Access JWT.
        self.device_entry = settings.get('device_entry')=='/phone/'
        self.attempts = deque()
        self.streams = 0
        self.headers = dict(NEVER_CACHE)
        self.headers['content-security-policy'] = (
            "default-src 'self'; base-uri 'none'; object-src 'none'; frame-ancestors 'none'; "
            "form-action 'self'; style-src 'self' 'unsafe-inline'; script-src 'self' 'unsafe-inline'; "
            "connect-src 'self' wss://"+self.access.host+"; img-src 'self' blob: data:; media-src 'self' blob:"
        )

    async def validate(self, req, claims):
        data=self.devices.open(req,claims)
        if not data:
            return None
        try:
            uid=await asyncio.to_thread(self.gw.auth,'Bearer '+data['token'])
        except self.gw.HTTPException:
            return None
        return (uid,data)

    async def renew(self,response,req,found,claims):
        if found:
            uid,session=found
            if time.time()-session['issued']>=RENEW_AFTER or req.scope['path']=='/':
                await asyncio.to_thread(self.devices.touch,uid,req.headers.get('user-agent',''),claims)
                self.devices.save(response,session)
        return response

    def response(self, code, status):
        return JSONResponse({'code':code},status,headers=self.headers)

    async def __call__(self, scope, receive, send):
        ws=scope['type']=='websocket'
        req=(WebSocket if ws else Request)(scope,receive,send)
        device=self.device_entry and scope['path'].startswith('/phone/')
        claims=None if device else await self.access.verify(req)
        if (device and not self.access.permits(req)) or (not device and not claims):
            if ws:
                return await req.close(1008)
            return await self.response('ACCESS_REQUIRED',403)(scope,receive,send)
        found=None
        if device:
            # Strip the fixed prefix only after verifying the host and origin,
            # and never interpret nested paths or encoded separators as enrollment.
            path=scope['path'][len('/phone'):]
            raw=scope.get('raw_path') or scope['path'].encode()
            if (raw!=scope['path'].encode() or '//' in path or '\\' in path
                    or any(s in ('.','..') for s in path.split('/'))):
                if ws:
                    return await req.close(1008)
                return await self.response('NOT_FOUND',404)(scope,receive,send)
            scope=dict(scope,path=path,raw_path=path.encode())
            req=(WebSocket if ws else Request)(scope,receive,send)
            if path=='/notify-worker.js' and not ws and req.method in ('GET','HEAD'):
                # Public, static and data-free. Browsers update workers even after sign-out.
                return await FileResponse(HERE/'notify-worker.js',media_type='text/javascript',
                    headers=dict(self.headers,**{'service-worker-allowed':'/phone/'}))(scope,receive,send)
            keys=req.headers.getlist('x-tata-call-key')
            if keys:
                key=keys[0] if len(keys)==1 and req.headers.get('origin')==self.access.origin else ''
                owner=await asyncio.to_thread(alerts.owner,key)
                if ws:
                    if not owner or path!='/api/v1/calls/media/stream':
                        return await req.close(1008)
                    return await self.socket(req,None,key)
                if not owner:
                    return await self.response('UNAUTHORIZED',401)(scope,receive,send)
                response=await self.native(req,key,owner)
                return await response(scope,receive,send)
            found=await self.validate(req,None)
            if not found:
                if ws:
                    return await req.close(1008)
                if path=='/' and req.method in ('GET','HEAD'):
                    # This small sign-in page contains no gateway or user data.
                    return await FileResponse(HERE/'welcome.html',media_type='text/html',headers=self.headers)(scope,receive,send)
                return await self.response('UNAUTHORIZED',401)(scope,receive,send)
            if path=='/api/v1/auth/pair':
                if ws:
                    return await req.close(1008)
                return await self.response('NOT_FOUND',404)(scope,receive,send)
        if ws:
            return await self.socket(req,claims)
        path=scope['path']
        if req.method in ('GET','HEAD') and path in ASSETS:
            return await FileResponse(HERE/path[1:],media_type=ASSETS[path],headers=self.headers)(scope,receive,send)
        if req.method in ('GET','HEAD') and path=='/':
            head = ('<link rel="apple-touch-icon" href="/apple-touch-icon.png">'
                    '<link rel="manifest" href="/manifest.webmanifest">'
                    '<meta name="apple-mobile-web-app-capable" content="yes">'
                    '<meta name="apple-mobile-web-app-title" content="TATA SIM">'
                    '<script src="/mobile.js?v=200"></script>')
            html = (HERE/'live.html').read_text().replace('<!--mobile-head-->',head)
            if device:
                html=html.replace('src="/','src="/phone/').replace('href="/','href="/phone/')
            else:
                found=await self.validate(req,claims)
                if found and self.device_entry:
                    # A same-origin document hop sends the Strict cookie even on
                    # the first load after an email verification redirect.
                    html='<!doctype html><meta charset="utf-8"><title>TATA SIM</title><script>location.replace("/phone/")</script><a href="/phone/">打开已配对设备</a>'
            res=HTMLResponse(html,headers=self.headers)
            await self.renew(res,req,found,claims)
            return await res(scope,receive,send)
        if claims and not device and path=='/api/v1/auth/pair' and req.method=='POST':
            return await (await self.pair(req,claims))(scope,receive,send)
        if path=='/api/v1/mobile/version' and req.method=='GET':
            found=found or await self.validate(req,claims)
            if not found:
                return await self.response('UNAUTHORIZED',401)(scope,receive,send)
            with self.gw.lock:
                seq=self.gw.sql('SELECT coalesce(max(seq),0) FROM events').fetchone()[0]
            response=JSONResponse({'seq':seq,'device':found[0][:8]},headers=self.headers)
            await self.renew(response,req,found,claims)
            return await response(scope,receive,send)
        if not API.fullmatch(path) or req.method not in ('GET','POST','PUT','DELETE'):
            return await self.response('NOT_FOUND',404)(scope,receive,send)
        session = self.devices.open(req,claims)
        if not session:
            return await self.response('UNAUTHORIZED',401)(scope,receive,send)
        if req.method not in ('GET','HEAD') and req.headers.get('content-type','').split(';')[0]!='application/json':
            return await self.response('INVALID_REQUEST',415)(scope,receive,send)
        # Pass through to the same in-process API and its real policy/idempotency checks.
        # The browser's Authorization, Cookie, forwarding and Access headers never cross this boundary.
        forwarded = [(k,v) for k,v in scope['headers'] if k in
                     (b'content-type',b'content-length',b'idempotency-key')]
        forwarded += [(b'authorization',b'Bearer '+session['token'].encode()),(b'host',b'localhost')]
        async def reply(message):
            if message['type']=='http.response.start':
                message['headers'] += [(k.encode(),v.encode()) for k,v in self.headers.items()]
                if message['status']==401 or (path=='/api/v1/auth/revoke' and message['status']==200):
                    message['headers'].append((b'set-cookie',(COOKIE+'=; Secure; HttpOnly; SameSite=Strict; Path=/; Max-Age=0').encode()))
            await send(message)
        await self.gw.app(dict(scope,headers=forwarded), receive,reply)

    async def pair(self, req, claims):
        now = time.monotonic()
        while self.attempts and self.attempts[0]<now-60:
            self.attempts.popleft()
        if len(self.attempts)>=6:
            return self.response('RATE_LIMIT',429)
        self.attempts.append(now)
        if req.headers.get('content-type','').split(';')[0]!='application/json':
            return self.response('INVALID_REQUEST',415)
        try:
            raw=b''
            async for part in req.stream():
                if len(raw)+len(part)>1024:
                    return self.response('INVALID_REQUEST',413)
                raw+=part
            body=json.loads(raw)
        except (ValueError,TypeError):
            return self.response('INVALID_REQUEST',400)
        if not isinstance(body,dict) or body.get('confirmed') is not True or len(body)!=1:
            return self.response('CONFIRM_REQUIRED',400)
        # Only accepted on the Access-protected origin after signed email validation.
        # Neither a client-selected recipient nor a LAN pairing code is accepted.
        found=await self.validate(req,claims)
        agent=req.headers.get('user-agent','')
        if found:
            await asyncio.to_thread(self.devices.touch,found[0],agent,claims)
            session=found[1]
        else:
            session=await asyncio.to_thread(self.devices.create,claims,agent)
        if not session:
            return self.response('VERIFY_AGAIN',409)
        res=JSONResponse({'paired':True,'next':'/phone/' if self.device_entry else '/'},headers=self.headers)
        return self.devices.save(res,session)

    def active_incoming(self,owner):
        calls=self.gw.calls
        x=calls.call
        if not x or x.get('direction')!='in' or calls.end_reason:
            return None
        if x['status']!='ringing' and (not calls.link or calls.link.owner!=owner):
            return None
        return {'id':x['id'],'status':x['status'],'audio_ready':calls.available}

    async def native(self,req,key,owner):
        # A lock-screen client can request identity only for the exact incoming
        # call it is handling. It cannot look up arbitrary numbers or contacts.
        path=req.scope['path']
        if req.method=='GET':
            with self.gw.lock:
                active=self.active_incoming(owner)
                if path=='/api/v1/calls/active':
                    if alerts.owner(key)!=owner:
                        return self.response('UNAUTHORIZED',401)
                    if active and req.headers.getlist('x-tata-caller-for')==[active['id']]:
                        caller=incoming_identity(self.gw,self.gw.calls.call.get('peer'))
                        if caller:
                            active['caller']=caller
                    return JSONResponse(active,headers=self.headers)
                media_id=re.fullmatch(r'/api/v1/calls/media/([0-9a-f]{32})',path)
                if active and media_id:
                    return JSONResponse(self.gw.ready(media_id[1],owner),headers=self.headers)
        op=re.fullmatch(r'/api/v1/calls/([0-9a-f]{32})/(answer|reject|hangup|dtmf)',path)
        if req.method!='POST' or not op:
            return self.response('INCOMING_ONLY',403)
        if req.headers.get('content-type','').split(';')[0]!='application/json':
            return self.response('INVALID_REQUEST',415)
        try:
            raw=b''
            async for part in req.stream():
                if len(raw)+len(part)>512:
                    return self.response('INVALID_REQUEST',413)
                raw+=part
            body=json.loads(raw)
            if not isinstance(body,dict) or set(body)-{'session','tone','confirmed'}:
                return self.response('INVALID_REQUEST',400)
            x=self.gw.Dial(**body)
            with self.gw.lock:
                if alerts.owner(key)!=owner:
                    return self.response('UNAUTHORIZED',401)
                active=self.active_incoming(owner)
                if not active or active['id']!=op[1]:
                    return self.response('CALL_ENDED',409)
                if (op[2] in ('answer','reject'))!=(active['status']=='ringing'):
                    return self.response('STATUS_CHANGED',409)
                if op[2]=='answer' and body.get('confirmed') is not True:
                    return self.response('CONFIRM_REQUIRED',409)
                self.gw.action(op[1],op[2],x,owner)
                return JSONResponse({'ok':True},headers=self.headers)
        except self.gw.HTTPException as exc:
            return self.response(exc.detail,exc.status_code)
        except (ValueError,TypeError):
            return self.response('INVALID_REQUEST',400)

    async def socket(self, ws, claims, call_key=None):
        probe=ws.scope['path']=='/api/v1/calls/media/check'
        if not probe and ws.scope['path']!='/api/v1/calls/media/stream':
            return await ws.close(1008)
        session=None if call_key else self.devices.open(ws,claims)
        if (not call_key and not session) or self.streams>=4:
            return await ws.close(1008)
        auth=None if call_key else 'Bearer '+session['token']
        try:
            if call_key:
                owner=await asyncio.to_thread(alerts.owner,call_key)
                with self.gw.lock:
                    incoming=self.active_incoming(owner)
                if not owner or not incoming or incoming['status']!='ringing':
                    return await ws.close(1008)
            else:
                owner=await asyncio.to_thread(self.gw.auth,auth)
            if not probe and (not self.gw.current()['enabled'] or not self.gw.calls.available):
                return await ws.close(1008)
        except self.gw.HTTPException:
            return await ws.close(1008)
        if self.streams>=4 or len(media.sessions)>=4:
            return await ws.close(1013)
        self.streams+=1
        bridge=None
        try:
            await ws.accept()
            if probe:
                # This route never creates a call session or touches AT, USB or the microphone.
                for _ in range(8):
                    ping=await asyncio.wait_for(ws.receive_bytes(),3)
                    if len(ping)!=320:
                        return await ws.close(1008)
                    await ws.send_bytes(ping)
                return await ws.close()
            bridge=MobileBridge(owner)
            media.sessions[bridge.id]=bridge
            await ws.send_json({'id':bridge.id,'encoding':'pcm_s16le','rate':8000,'samples':160})
            async def still_allowed():
                if call_key:
                    if await asyncio.to_thread(alerts.owner,call_key)!=owner:
                        return False
                    with self.gw.lock:
                        return (self.active_incoming(owner) or {}).get('id')==incoming['id']
                return ((claims is None or claims['exp']>time.time()) and
                        await asyncio.to_thread(self.gw.auth,auth)==owner)
            await bridge.exchange(ws,still_allowed)
        except (WebSocketDisconnect,asyncio.TimeoutError,KeyError,RuntimeError,OSError,self.gw.HTTPException):
            pass
        finally:
            self.streams-=1
            if bridge:
                media.sessions.pop(bridge.id,None)
                if not bridge.dead:
                    bridge.fault='media_lost'
                    bridge.end.set()
                    bridge.up.clear()
                    bridge.down.clear()
            with contextlib.suppress(WebSocketDisconnect,RuntimeError,OSError):
                await ws.close()


class MobileBridge(media.Bridge):
    """20 ms signed PCM frames over the same authenticated WebSocket as the web app."""
    def __init__(self,owner):
        super().__init__(owner)
        self.frames=0

    def ready(self):
        now=time.monotonic()
        return (not self.dead and not self.fault and self.frames>=3 and
                now-self.mic<2 and now-self.last_play<2)

    async def exchange(self, ws, still_allowed):
        async def capture():
            burst=0
            start=time.monotonic()
            while not self.dead:
                frame=await asyncio.wait_for(ws.receive_bytes(),5)
                if len(frame)!=320:
                    return
                now=time.monotonic()
                if now-start>=1:
                    start,burst=now,0
                burst+=1
                if burst>100:
                    return
                self.frames+=1
                self.mic=now
                if self.worker:
                    self.up.append(frame)

        async def playback():
            due=check=time.monotonic()
            while not self.dead:
                await asyncio.sleep(max(0,due-time.monotonic()))
                now=time.monotonic()
                if not self.claimed and now-self.created>25:
                    return
                if now>=check:
                    if not await still_allowed():
                        return
                    check=now+4
                await asyncio.wait_for(ws.send_bytes(self.down.popleft() if self.down else bytes(320)),2)
                self.last_play=time.monotonic()
                due=max(due+.02,self.last_play)
        tasks=[asyncio.create_task(capture()),asyncio.create_task(playback())]
        try:
            done,_=await asyncio.wait(tasks,return_when=asyncio.FIRST_COMPLETED)
            for task in done:
                task.result()
        finally:
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks,return_exceptions=True)


class SocketServer(uvicorn.Server):
    # The main HTTPS server owns signals and the singleton modem lifespan.
    def capture_signals(self):
        return contextlib.nullcontext()


async def serve(gateway, config_path):
    import grp
    with socket.socket(socket.AF_UNIX,socket.SOCK_STREAM) as listener:
        try:
            settings=json.loads(Path(config_path).read_text())
            site=CloudSite(gateway,settings)
            group=grp.getgrnam('tatasim-tunnel').gr_gid
            if SOCKET.exists() and stat.S_ISSOCK(SOCKET.lstat().st_mode):
                SOCKET.unlink()
            listener.bind(str(SOCKET))
            os.chown(SOCKET,-1,group)
            os.chmod(SOCKET,0o660)
            listener.listen(64)
            opts=uvicorn.Config(site,lifespan='off',access_log=False,proxy_headers=False,
                                log_config=None,ws_max_size=2048,ws_max_queue=12,
                                ws_per_message_deflate=False,limit_concurrency=48,
                                server_header=False,timeout_graceful_shutdown=3)
            print('Private mobile socket ready',flush=True)
            await SocketServer(opts).serve(sockets=[listener])
        except (Exception,SystemExit) as exc:
            # A misconfigured private listener must never stop the local phone or SMS worker.
            print('Private mobile listener disabled:',type(exc).__name__,flush=True)
