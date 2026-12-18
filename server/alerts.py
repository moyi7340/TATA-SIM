"""Private iOS/Web Push. Nothing on the serial thread waits for the network."""
import base64
import concurrent.futures
import functools
import json
import os
import queue
import re
import secrets
import struct
import threading
import time
from pathlib import Path
from urllib.parse import urlsplit

import httpx
import jwt
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF
from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field
from typing import Literal
import store as s

BUNDLE = 'com.example.tatasim'
CONTACT = 'https://sim.example.invalid/phone/'
P256 = ec.SECP256R1()
messages = queue.Queue(maxsize=256)
rings = queue.Queue(maxsize=8)
TEXT = {'sms':'收到一条新短信', 'failed':'请检查短信发送状态', 'missed':'有一个未接来电',
        'incoming':'有电话打入，轻点打开接听', 'test':'通知测试成功'}
_cache_lock = threading.Lock()
_cache = {}
_local = threading.local()


def init():
    # Encrypted payloads, hashes for lookups. Deleting a device also loses its call key.
    with s.tx():
        s.sql('''CREATE TABLE IF NOT EXISTS push_devices(
            client TEXT PRIMARY KEY, secret TEXT UNIQUE, alert TEXT UNIQUE, voip TEXT UNIQUE,
            data BLOB NOT NULL, version TEXT NOT NULL)''')
        s.sql('''CREATE TABLE IF NOT EXISTS web_push(
            client TEXT PRIMARY KEY, destination TEXT UNIQUE, data BLOB NOT NULL, version TEXT NOT NULL)''')
        s.sql('CREATE TABLE IF NOT EXISTS push_config(name TEXT PRIMARY KEY, data BLOB NOT NULL)')
        s.sql('''CREATE TABLE IF NOT EXISTS push_result(
            client TEXT, channel TEXT, result TEXT, stamp INTEGER, PRIMARY KEY(client,channel))''')
        s.sql('''CREATE TRIGGER IF NOT EXISTS drop_notifications AFTER DELETE ON clients BEGIN
            DELETE FROM push_devices WHERE client=old.id;
            DELETE FROM web_push WHERE client=old.id;
            DELETE FROM push_result WHERE client=old.id; END''')
        for table in ('push_devices','web_push','push_result'):
            s.sql('DELETE FROM '+table+' WHERE client NOT IN (SELECT id FROM clients)')


class Binding(BaseModel):
    model_config = ConfigDict(extra='forbid')
    bundle: Literal['com.example.tatasim']
    environment: Literal['development','production']
    # This key is generated independently of the web login and is scoped to incoming calls.
    call_key: str = Field(pattern='^[0-9a-f]{64}$')
    alert: str = Field(default='',pattern='^(?:[0-9a-f]{2}){16,128}$|^$')
    voip: str = Field(default='',pattern='^(?:[0-9a-f]{2}){16,128}$|^$')


class WebSubscription(BaseModel):
    model_config = ConfigDict(extra='forbid')
    endpoint: str = Field(max_length=2048)
    p256dh: str = Field(pattern='^[A-Za-z0-9_-]{87}$')
    auth: str = Field(pattern='^[A-Za-z0-9_-]{22}$')


def require_client(client):
    if not s.sql('SELECT 1 FROM clients WHERE id=?',client).fetchone():
        raise HTTPException(401,'UNAUTHORIZED')


def environment():
    return os.getenv('APNS_ENV','development')


@functools.lru_cache(maxsize=2)
def read_apple_key(path, modified):
    key=serialization.load_pem_private_key(Path(path).read_bytes(),password=None)
    if not isinstance(key,ec.EllipticCurvePrivateKey) or not isinstance(key.curve,ec.SECP256R1):
        raise ValueError('Not an ES256 key')
    return key


def apple_config():
    try:
        file=os.environ['APNS_KEY']
        team,kid=os.environ['TEAM_ID'],os.environ['KEY_ID']
        if (os.environ.get('BUNDLE_ID')!=BUNDLE or environment() not in ('development','production')
                or not all(re.fullmatch('[A-Z0-9]{10}',x) for x in (team,kid))):
            return None
        modified=Path(file).stat().st_mtime_ns
        return team,kid,read_apple_key(file,modified)
    except (KeyError,OSError,ValueError,TypeError):
        return None


def bind(client, x):
    if x.environment!=environment():
        raise HTTPException(409,'PUSH_ENVIRONMENT')
    if not x.voip and not x.alert:
        raise HTTPException(422,'NO_PUSH_TOKEN')
    if x.voip==x.alert:
        raise HTTPException(422,'TOKEN_CONFLICT')
    alert,voip=[s.digest(t) if t else None for t in (x.alert,x.voip)]
    key=s.digest(x.call_key)
    with s.tx():
        require_client(client)
        # A reinstall, token change or new pairing must not leave a second recipient.
        s.sql('DELETE FROM push_devices WHERE client<>? AND (alert=? OR voip=? OR secret=?)',
              client,alert,voip,key)
        old=s.sql('SELECT alert,voip,secret FROM push_devices WHERE client=?',client).fetchone()
        if not old or tuple(old)!=(alert,voip,key):
            s.sql('INSERT OR REPLACE INTO push_devices VALUES(?,?,?,?,?,?)',
                  client,key,alert,voip,s.pack(x.model_dump(exclude={'call_key'})),s.uid())
            s.sql("DELETE FROM push_result WHERE client=? AND channel IN ('alert','voip')",client)
        s.sql('UPDATE clients SET push=NULL WHERE id=?',client)
    return status(client)


def unbind(client,channel):
    with s.tx():
        s.sql('DELETE FROM '+('web_push' if channel=='web' else 'push_devices')+' WHERE client=?',client)
        if channel=='web':
            s.sql("DELETE FROM push_result WHERE client=? AND channel='web'",client)
        else:
            s.sql("DELETE FROM push_result WHERE client=? AND channel IN ('voip','alert')",client)
    return {}


def owner(key):
    if not isinstance(key,str) or not re.fullmatch('[a-f0-9]{64}',key):
        return None
    with s.lock:
        row=s.sql('''SELECT d.client FROM push_devices d JOIN clients c ON d.client=c.id
                     WHERE d.secret=? AND d.voip IS NOT NULL''',s.digest(key)).fetchone()
        return row[0] if row else None


def encode(value):
    return base64.urlsafe_b64encode(value).decode('ascii').rstrip('=')


def decode(value):
    return base64.urlsafe_b64decode(value+'='*(-len(value)%4))


def public(key):
    return key.public_key().public_bytes(serialization.Encoding.X962,serialization.PublicFormat.UncompressedPoint)


def vapid():
    with s.tx():
        row=s.sql("SELECT data FROM push_config WHERE name='vapid'").fetchone()
        if row:
            return ec.derive_private_key(int(s.unpack(row[0]),16),P256)
        key=ec.generate_private_key(P256)
        s.sql("INSERT INTO push_config VALUES('vapid',?)",s.pack(format(key.private_numbers().private_value,'x')))
        return key


# No arbitrary URLs, ports, credentials, query, redirects or unauthenticated proxies.
ENDPOINT = re.compile(
    r'https://(?:web\.push\.apple\.com/[A-Za-z0-9_-]+|'
    r'fcm\.googleapis\.com/(?:fcm/send|wp)/[A-Za-z0-9_:\-.]+|'
    r'updates\.push\.services\.mozilla\.com/wpush/v[12]/[A-Za-z0-9_=-]+)')


def validate_web(x):
    try:
        if not ENDPOINT.fullmatch(x.endpoint) or len(x.endpoint.split('/')[-1])<20:
            raise ValueError()
        if len(decode(x.auth))!=16 or decode(x.p256dh)[0]!=4:
            raise ValueError()
        return ec.EllipticCurvePublicKey.from_encoded_point(P256,decode(x.p256dh))
    except (ValueError,IndexError):
        raise HTTPException(422,'INVALID_SUBSCRIPTION') from None


def subscribe(client,x):
    validate_web(x)
    with s.tx():
        require_client(client)
        s.sql('INSERT OR REPLACE INTO web_push VALUES(?,?,?,?)',
              client,s.digest(x.endpoint),s.pack(x.model_dump()),s.uid())
        s.sql("DELETE FROM push_result WHERE client=? AND channel='web'",client)
    return status(client)


def status(client):
    with s.lock:
        row=s.sql('SELECT alert,voip FROM push_devices WHERE client=?',client).fetchone()
        web=s.sql('SELECT 1 FROM web_push WHERE client=?',client).fetchone()
        results={r[0]:{'state':r[1],'time':r[2]} for r in s.sql(
            'SELECT channel,result,stamp FROM push_result WHERE client=?',client)}
    return dict(apns=bool(apple_config()),environment=environment(),web=bool(web),
                web_key=encode(public(vapid())),alert=bool(row and row[0]),voip=bool(row and row[1]),
                results=results)


def apple_request(token,kind,call_id=None):
    team,kid,key=apple_config()
    now=int(time.time())
    with _cache_lock:
        sig=(team,kid,id(key))
        if sig not in _cache or not 0<=now-_cache[sig][0]<2700:
            _cache.clear()
            _cache[sig]=(now,jwt.encode({'iss':team,'iat':now},key,algorithm='ES256',headers={'kid':kid}))
        auth=_cache[sig][1]
    host='api.push.apple.com' if environment()=='production' else 'api.sandbox.push.apple.com'
    voip=kind=='incoming'
    body={'aps':{},'kind':kind}
    if voip:
        if not re.fullmatch('[a-f0-9]{32}',call_id or ''):
            raise ValueError('missing live call')
        body['call_id']=call_id
    else:
        body['aps']={'alert':{'title':'TATA SIM','body':TEXT[kind]},'sound':'default',
                     'thread-id':'calls' if kind=='missed' else 'sms'}
    headers={'authorization':'bearer '+auth,'apns-topic':BUNDLE+('.voip' if voip else ''),
             'apns-push-type':'voip' if voip else 'alert','apns-priority':'10',
             'apns-expiration':'0' if voip or kind=='test' else str(now+3600)}
    return 'https://'+host+'/3/device/'+token,dict(headers=headers,json=body)


def web_request(x,kind):
    """RFC 8291 single-record aes128gcm, RFC 8292 VAPID. No sender data in the payload."""
    ua=validate_web(x)
    target='https://'+urlsplit(x.endpoint).netloc
    key=vapid()
    signature=jwt.encode({'aud':target,'exp':int(time.time())+3600,'sub':CONTACT},key,algorithm='ES256')
    ephemeral=ec.generate_private_key(P256)
    salt=secrets.token_bytes(16)
    server=public(ephemeral)
    def hkdf(key,salt,info,size):
        return HKDF(algorithm=hashes.SHA256(),length=size,salt=salt,info=info+b'\x00').derive(key)
    shared=ephemeral.exchange(ec.ECDH(),ua)
    ikm=HKDF(algorithm=hashes.SHA256(),length=32,salt=decode(x.auth),
             info=b'WebPush: info\x00'+decode(x.p256dh)+server).derive(shared)
    cek=hkdf(ikm,salt,b'Content-Encoding: aes128gcm',16)
    nonce=hkdf(ikm,salt,b'Content-Encoding: nonce',12)
    message=json.dumps({'kind':kind,'time':int(time.time())}).encode()+b'\x02'
    encrypted=salt+struct.pack('>IB',4096,len(server))+server+AESGCM(cek).encrypt(nonce,message,None)
    headers={'Content-Encoding':'aes128gcm','Content-Type':'application/octet-stream',
             'Authorization':'vapid t='+signature+', k='+encode(public(key)),
             'TTL':'15' if kind=='incoming' else '60' if kind=='test' else '3600',
             'Urgency':'high'}
    return x.endpoint,dict(headers=headers,content=encrypted)


def emit(kind, identifier):
    target=rings if kind=='incoming' else messages
    try:
        target.put_nowait((kind,identifier,time.monotonic()))
    except queue.Full:
        # A modem storm must not block AT or Telegram.
        print('Notification backlog full',flush=True)


def is_ringing(identifier):
    from voice import calls
    with s.lock:
        x=calls.call
        return bool(x and x['id']==identifier and x.get('direction')=='in'
                    and x['status']=='ringing' and not calls.end_reason
                    and (s.get('policy') or {}).get('enabled'))


def recipients(kind,client=None,filter_channel=None):
    # Freeze version numbers only; read the encrypted token immediately before sending.
    with s.lock:
        output=[]
        sent=set()
        for row in s.sql('SELECT d.* FROM push_devices d JOIN clients c ON c.id=d.client'):
            data=s.unpack(row['data'])
            if data['environment']!=environment():
                continue
            if row['alert']:
                sent.add(row['alert'])
            channel='voip' if kind=='incoming' else 'alert'
            if row[channel] and (client is None or client==row['client']):
                output.append((row['client'],channel,row['version']))
        if kind!='incoming' and client is None:
            for row in s.sql('SELECT id,push FROM clients WHERE push IS NOT NULL'):
                hashed=s.digest(s.unpack(row['push']).lower())
                if hashed not in sent:
                    sent.add(hashed)
                    output.append((row['id'],'legacy',hashed))
        for row in s.sql('SELECT d.client,d.version FROM web_push d JOIN clients c ON c.id=d.client'):
            if client is None or client==row['client']:
                output.append((row[0],'web',row[1]))
        return [item for item in output if not filter_channel or item[1]==filter_channel]


def load_target(client,channel,version):
    if channel=='legacy':
        row=s.sql('SELECT push FROM clients WHERE id=? AND push IS NOT NULL',client).fetchone()
        if row:
            token=s.unpack(row[0]).lower()
            if s.digest(token)==version:
                return token
        return None
    table='web_push' if channel=='web' else 'push_devices'
    row=s.sql('SELECT d.data FROM '+table+' d JOIN clients c ON c.id=d.client WHERE d.client=? AND d.version=?',
              client,version).fetchone()
    if not row:
        return None
    data=s.unpack(row[0])
    return WebSubscription(**data) if channel=='web' else data[channel]


def post(url,options):
    if not hasattr(_local,'transport'):
        _local.transport=httpx.Client(http2=True,trust_env=False,follow_redirects=False,
                                     timeout=httpx.Timeout(4,connect=3))
    return _local.transport.post(url,**options)


def deliver(target,kind,identifier,started):
    client,channel,version=target
    with s.lock:
        destination=load_target(*target)
    if not destination:
        return 'revoked'
    expired=False
    result='unavailable'
    try:
        if channel=='web':
            request=web_request(destination,kind)
        elif not apple_config():
            return 'unconfigured'
        elif re.fullmatch('(?:[0-9a-f]{2}){16,128}',destination):
            request=apple_request(destination,kind,identifier)
        else:
            return 'invalid'
        if kind=='incoming' and (time.monotonic()-started>12 or not is_ringing(identifier)):
            return 'ended'
        with s.lock:
            if not load_target(*target):
                return 'revoked'
        response=post(*request)
        code=response.status_code
        expired=code==410 or (channel=='web' and code==404)
        if code in (200,201,202,204):
            result='accepted'
        elif expired:
            result='expired'
        elif channel!='web':
            try:
                reason=response.json().get('reason')
            except (ValueError,AttributeError):
                reason=None
            result=reason if reason in ('BadDeviceToken','DeviceTokenNotForTopic','TopicDisallowed',
                'BadTopic','InvalidProviderToken','ExpiredProviderToken','TooManyRequests',
                'Unregistered','Forbidden','BadPushType') else 'http_'+str(code)
        else:
            result='http_'+str(code)
    except (httpx.HTTPError,TimeoutError,OSError):
        result='network'
    except Exception as error:
        print('Notification error:',type(error).__name__,flush=True)
    with s.tx():
        if not load_target(*target):
            return 'revoked'
        if expired:
            if channel=='legacy':
                s.sql('UPDATE clients SET push=NULL WHERE id=?',client)
            elif channel=='web':
                s.sql('DELETE FROM web_push WHERE client=? AND version=?',client,version)
            else:
                data=s.unpack(s.sql('SELECT data FROM push_devices WHERE client=?',client).fetchone()[0])
                data[channel]=''
                s.sql('UPDATE push_devices SET '+channel+'=NULL,data=?,version=? WHERE client=?',
                      s.pack(data),s.uid(),client)
        s.sql('INSERT OR REPLACE INTO push_result VALUES(?,?,?,?)',client,channel,result,int(time.time()))
    return result


def test(client,channel):
    if channel not in ('alert','web'):
        raise HTTPException(422,'NO_TEST_CALLS')
    targets=recipients('test',client,channel)
    if not targets:
        raise HTTPException(409,'NOT_SUBSCRIBED')
    with s.tx():
        require_client(client)
        now=int(time.time())
        previous=s.sql("SELECT stamp FROM push_result WHERE client=? AND channel='test'",client).fetchone()
        if previous and now-previous[0]<20:
            raise HTTPException(429,'WAIT_BEFORE_TEST')
        s.sql("INSERT OR REPLACE INTO push_result VALUES(?,'test','requested',?)",client,now)
    return {'result':deliver(targets[0],'test',None,time.monotonic())}


def process(stop,mailbox):
    # Voice always has its own pool. No slow notification can delay the modem.
    with concurrent.futures.ThreadPoolExecutor(max_workers=6) as pool:
        while not stop.is_set():
            try:
                item=mailbox.get(timeout=.4)
            except queue.Empty:
                continue
            try:
                kind,identifier,started=item
                if kind=='incoming' and not is_ringing(identifier):
                    continue
                jobs=[pool.submit(deliver,recipient,*item) for recipient in recipients(kind)]
                for job in jobs:
                    job.result()
            except Exception as error:
                print('Push worker:',type(error).__name__,flush=True)
            finally:
                mailbox.task_done()


def run(stop):
    process(stop,messages)


def incoming(stop):
    process(stop,rings)

