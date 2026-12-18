"""Offline access, phone pairing and authorization tests. Uses a disposable DB and test key."""
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

import jwt
from cryptography.hazmat.primitives.asymmetric import rsa
from starlette.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

SERVER=Path(__file__).resolve().parents[1]/'server'
sys.path.insert(0,str(SERVER))
scratch=tempfile.TemporaryDirectory()
for name in ('KEY_FILE','TELEGRAM_CONFIG','APNS_KEY','TATA_CLOUD_CONFIG'):
    os.environ.pop(name,None)
os.environ.update(MODE='demo',DATA_DIR=scratch.name)
import main as gw
import cloud,phone_auth
assert gw.mock and gw.root.resolve()==Path(scratch.name).resolve()

SETTINGS=dict(host='phone.example.test',team='test-team',aud='a'*64,email='person@example.test')
ORIGIN='https://'+SETTINGS['host']
API='/api/v1/'
GATE='cf-access-jwt-assertion'
PRIVATE=rsa.generate_private_key(public_exponent=65537,key_size=2048)

def identity(**overrides):
    now=int(time.time())
    claims=dict(email=SETTINGS['email'],sub='owner',iss='https://test-team.cloudflareaccess.com',
                aud=[SETTINGS['aud']],iat=now,exp=now+1800,jti=gw.uid())
    claims.update(overrides)
    return jwt.encode(claims,PRIVATE,algorithm='RS256',headers={'kid':'fixture'})

def site(server=gw):
    app=cloud.CloudSite(server,SETTINGS)
    app.access.keys={'fixture':PRIVATE.public_key()}
    app.access.updated=app.access.attempted=time.monotonic()
    return app

def code(server=gw):
    secret=server.uid()
    with server.tx():
        server.sql('insert into pairing values(?,?)',server.digest(secret),time.time()+120)
    return secret

class Mobile(unittest.TestCase):
    def setUp(self):
        self.app=site()
        self.c=TestClient(self.app,base_url=ORIGIN)
        self.c.headers.update({GATE:identity(),'origin':ORIGIN})

    def tearDown(self):
        self.c.close()

    def pair(self):
        response=self.c.post(API+'auth/pair',json={'confirmed':True})
        self.assertEqual(response.status_code,200)
        self.assertEqual(response.json(),{'paired':True,'next':'/phone/' if self.app.device_entry else '/'})
        for flag in ['Secure','HttpOnly','SameSite=strict','Path=/','Max-Age=31536000']:
            self.assertIn(flag,response.headers['set-cookie'])

    def test_email_only(self):
        for payload in [dict(code=code()),{},dict(confirmed=False),dict(confirmed=1),
                        dict(confirmed=True,email='another@example.test')]:
            self.assertEqual(self.c.post(API+'auth/pair',json=payload).status_code,400)
        self.assertEqual(self.c.post(API+'auth/pair',json=dict(confirmed=True),headers={GATE:identity(email='another@example.test')}).status_code,403)
        self.assertNotIn(cloud.COOKIE,self.c.cookies)

    def test_one_enrollment(self):
        self.pair()
        self.c.cookies.clear()
        self.assertEqual(self.c.post(API+'auth/pair',json={'confirmed':True}).status_code,409)
        self.c.headers.update({GATE:identity()})
        self.pair()

    def test_device_revocation(self):
        lan=gw.pair(gw.Pair(code=code(),name='Mac'))['token']
        self.pair()
        uid=self.c.get(API+'mobile/version').json()['device']
        row=next(d for d in phone_auth.devices() if d['id'].startswith(uid))
        self.assertFalse(phone_auth.revoke_device(gw.auth('Bearer '+lan)))
        self.assertTrue(phone_auth.revoke_device(row['id']))
        self.assertEqual(self.c.get(API+'device/status').status_code,401)
        self.assertTrue(gw.auth('Bearer '+lan))
        self.assertEqual(self.c.post(API+'auth/pair',json={'confirmed':True}).status_code,409)

    def test_persistent_pairing_and_renewal(self):
        self.pair()
        original=self.c.cookies[cloud.COOKIE]
        # Move only the signed pairing date. The Access fixture is still current.
        data=gw.unpack(original.encode())
        data['issued']=int(time.time())-70*86400
        self.c.cookies.clear()
        self.c.cookies.set(cloud.COOKIE,gw.pack(data).decode(),domain=SETTINGS['host'],path='/')
        self.assertEqual(self.c.get(API+'contacts').status_code,200)
        renewal=self.c.get(API+'mobile/version')
        self.assertIn('Max-Age=31536000',renewal.headers['set-cookie'])
        self.assertGreater(gw.unpack(self.c.cookies[cloud.COOKIE].encode())['issued'],data['issued'])

    def test_existing_phone_migrates(self):
        token=gw.pair(gw.Pair(code=code(),name='iPhone · Cloudflare'))['token']
        data=dict(target=self.app.devices.identity(dict(sub='owner')),token=token,expires=int(time.time())+600)
        self.c.cookies.set(cloud.COOKIE,gw.pack(data).decode(),domain=SETTINGS['host'],path='/')
        renew=self.c.get(API+'mobile/version')
        self.assertEqual(renew.status_code,200)
        self.assertIn('Max-Age=31536000',renew.headers['set-cookie'])
        self.assertEqual(gw.unpack(self.c.cookies[cloud.COOKIE].encode())['site'],self.app.devices.site)
        self.assertEqual(self.c.get(API+'contacts').status_code,200)

    def test_jwt(self):
        for overrides in [dict(aud=['fake']),dict(exp=1),dict(email='anyone@example.test'),
                          dict(iss='https://wrong.cloudflareaccess.com'),dict(sub='')]:
            self.assertEqual(self.c.get('/',headers={GATE:identity(**overrides)}).status_code,403)
        bad=identity().split('.')
        bad[-1]=('A' if bad[-1][0]!='A' else 'B')+bad[-1][1:]
        for raw in ['.'.join(bad),'','malformed']:
            self.assertEqual(self.c.get('/',headers={GATE:raw}).status_code,403)
        del self.c.headers[GATE]
        self.assertEqual(self.c.get(API+'sms/messages',headers={'Cf-Access-Authenticated-User-Email':SETTINGS['email']}).status_code,403)

    def test_assets(self):
        main=self.c.get('/')
        self.assertEqual(main.status_code,200)
        for asset in ('mobile.js','voice.js','ui.css','messages.js','messages.css'):
            self.assertIn(asset+('?v=201' if asset.startswith('messages.') else '?v=202' if asset=='voice.js' else '?v=200'),main.text)
        for path in cloud.ASSETS:
            r=self.c.get(path)
            self.assertEqual(r.status_code,200,path)
            self.assertIn('no-store',r.headers['cache-control'])
        self.assertEqual(self.c.get('/main.py').status_code,404)
        self.assertEqual(self.c.get('/api/v1/auth/refresh').status_code,404)
        self.assertEqual(self.c.post(API+'calls/media/offer',json={}).status_code,404)
        self.assertEqual(self.c.get('/',headers={'Host':'unknown.example.test'}).status_code,403)
        self.assertNotIn('/mobile.js', (SERVER/'live.html').read_text())

    def test_pairing_and_revoke(self):
        self.assertEqual(self.c.get(API+'sms/messages').status_code,401)
        self.pair()
        self.assertEqual(self.c.post(API+'auth/pair',json={'code':'old'}).status_code,400)
        self.assertIn('no-store',self.c.get(API+'contacts').headers['cache-control'])
        self.assertEqual(self.c.get(API+'calls/active').status_code,200)
        self.assertEqual(self.c.get(API+'mobile/version').status_code,200)
        cookie=self.c.cookies.get(cloud.COOKIE)
        self.assertEqual(self.c.post(API+'auth/revoke',json={}).status_code,200)
        self.assertNotIn(cloud.COOKIE,self.c.cookies)
        self.c.cookies.set(cloud.COOKIE,cookie)
        self.assertEqual(self.c.get(API+'sms/messages').status_code,401)

    def test_device_and_origin(self):
        self.pair()
        self.assertEqual(self.c.get(API+'contacts',headers={GATE:identity(sub='another')}).status_code,401)
        self.assertEqual(self.c.post(API+'auth/revoke',headers={'origin':'https://evil.example.test'},json={}).status_code,403)
        self.assertEqual(self.c.post(API+'auth/revoke',content='{}').status_code,415)
        del self.c.headers['origin']
        self.assertEqual(self.c.post(API+'auth/revoke',json={}).status_code,403)
        self.assertEqual(self.c.get(API+'contacts').status_code,200)

    def test_no_bearer_override(self):
        code_used=gw.pair(gw.Pair(code=code()))['token']
        self.assertEqual(self.c.get(API+'device/status',headers={'authorization':'Bearer '+code_used}).status_code,401)
        self.assertEqual(self.c.post(API+'auth/revoke',headers={'authorization':'Bearer '+code_used},json={}).status_code,401)

    def test_limit(self):
        for _ in range(6):
            self.assertEqual(self.c.post(API+'auth/pair',json={'code':'invalid'}).status_code,400)
        self.assertEqual(self.c.post(API+'auth/pair',json={'code':code()}).status_code,429)

    def test_sms(self):
        self.pair()
        body=dict(recipient='10010',content='仅模拟发送')
        key={'Idempotency-Key':gw.uid()}
        a=self.c.post(API+'sms/send',headers=key,json=body)
        self.assertEqual(a.status_code,202)
        b=self.c.post(API+'sms/send',headers=key,json=body)
        self.assertEqual(a.json()['id'],b.json()['id'])
        self.assertTrue(any(x['content']==body['content'] for x in self.c.get(API+'sms/messages').json()))

    def test_probe(self):
        url='wss://'+SETTINGS['host']+API+'calls/media/check'
        with self.assertRaises(WebSocketDisconnect):
            with self.c.websocket_connect(url):pass
        self.pair()
        with self.assertRaises(WebSocketDisconnect):
            with self.c.websocket_connect(url,headers={'Origin':'https://other.test'}):pass
        with self.c.websocket_connect(url) as ws:
            for i in range(8):
                ws.send_bytes(bytes([i])*320)
                self.assertEqual(ws.receive_bytes(),bytes([i])*320)
        self.assertEqual(len(cloud.media.sessions),0)

    def test_early_audio_close(self):
        self.pair()
        with patch.object(gw.calls,'available',True),patch.object(gw,'current',return_value={'enabled':True}):
            with self.c.websocket_connect('wss://'+SETTINGS['host']+API+'calls/media/stream') as ws:
                sid=ws.receive_json()['id']
                self.assertFalse(cloud.media.sessions[sid].ready())
                ws.send_bytes(b'bad-frame')
                while ws.receive()['type']!='websocket.close':pass
            self.assertNotIn(sid,cloud.media.sessions)


class DeviceRoute(unittest.TestCase):
    def setUp(self):
        self.app=site()
        self.app.device_entry=True
        self.c=TestClient(self.app,base_url=ORIGIN)
        self.c.headers.update({'origin':ORIGIN})
        self.entry='/phone'
        self.prefix=self.entry+API

    def tearDown(self):
        self.c.close()

    def enroll(self):
        result=self.c.post(API+'auth/pair',headers={GATE:identity()},json={'confirmed':True})
        self.assertEqual(result.status_code,200)
        self.assertEqual(result.json()['next'],'/phone/')

    def test_unpaired_visitors(self):
        res=self.c.get('/phone/')
        self.assertIn('用邮箱验证并配对',res.text)
        self.assertNotIn('mobile.js',res.text)
        self.assertNotIn('set-cookie',res.headers)
        self.assertIn('no-store',res.headers['cache-control'])
        for p in ['contacts','device/status','calls/active','calls/history','sms/messages','sms/preferences','mobile/version']:
            self.assertEqual(self.c.get(self.prefix+p).status_code,401)
        for p in ['auth/pair','calls/dial','sms/send','device/backup']:
            self.assertEqual(self.c.post(self.prefix+p,json={'confirmed':True},headers={GATE:identity()}).status_code,401)
        for suffix in ['check','stream']:
            with self.assertRaises(WebSocketDisconnect):
                with self.c.websocket_connect('wss://'+SETTINGS['host']+self.prefix+'calls/media/'+suffix):pass
        self.assertEqual(self.c.get('/phone/mobile.js').status_code,401)
        self.assertEqual(self.c.get('/').status_code,403)
        self.assertEqual(self.c.post(API+'auth/pair',json={'confirmed':True}).status_code,403)

    def test_logged_in_access_expires(self):
        self.enroll()
        self.c.headers.update({GATE:identity(exp=1)})
        self.assertEqual(self.c.get(API+'contacts').status_code,403)
        res=self.c.get('/phone/')
        self.assertIn('src="/phone/mobile.js?',res.text)
        self.assertIn('src="/phone/messages.js?',res.text)
        self.assertIn('href="/phone/messages.css?',res.text)
        self.assertIn('href="/phone/ui.css?',res.text)
        self.assertIn('Max-Age=31536000',res.headers['set-cookie'])
        self.assertEqual(self.c.get(self.prefix+'contacts').status_code,200)
        self.assertEqual(self.c.post(self.prefix+'auth/pair',json={'confirmed':True}).status_code,404)
        self.assertEqual(self.c.get(self.prefix+'auth/devices').status_code,404)
        self.assertEqual(self.c.get('/phone/main.py').status_code,404)
        self.assertEqual(self.c.get('/phone/phone-audio.js').status_code,200)
        self.assertEqual(self.c.get('/phone/api%2fv1/contacts').status_code,404)
        self.assertEqual(self.c.get('/phone//api/v1/contacts').status_code,404)
        self.assertEqual(self.c.get('/phone/phone/api/v1/contacts').status_code,404)
        self.assertEqual(self.c.get('/phoneX/api/v1/contacts').status_code,403)

    def test_phone_message_thread(self):
        path=self.prefix+'sms/'
        self.assertIn(self.c.post(path+'read',json={'ids':[]}).status_code,(401,403))
        self.enroll()
        with gw.tx():
            a=gw.incoming('10010','分组消息一')
            b=gw.incoming('10086','分组消息二')
        reply=self.c.post(path+'read',json={'ids':[a['id'],a['id']]})
        self.assertEqual(reply.status_code,200)
        self.assertEqual(reply.json(),{'changed':1})
        self.assertEqual(self.c.post(path+'read',json={'ids':[a['id']]}).json(),{'changed':0})
        results={x['id']:x for x in self.c.get(path+'messages?limit=500').json()}
        self.assertTrue(results[a['id']]['read'])
        self.assertFalse(results[b['id']]['read'])
        change={'id':a['id'],'enabled':True,'kind':'pins'}
        saved=self.c.post(path+'preferences',json=change).json()
        self.assertIn(a['peer'],saved['pins'])
        self.assertEqual(self.c.get(path+'preferences').json(),saved)
        self.assertEqual(self.c.post(path+'preferences',json=change).json(),saved)
        self.assertEqual(self.c.post(path+'preferences',json=dict(change,kind='calls')).status_code,422)
        self.assertEqual(self.c.get(path+'messages?before='+str(b['created'])+'&limit=1').json()[0]['id'],a['id'])
        for f in ('messages.js','messages.css'):
            res=self.c.get('/phone/'+f+'?v=200')
            self.assertEqual(res.status_code,200)
            self.assertIn('no-store',res.headers['cache-control'])

    def test_cookie_renewal_after_30_days(self):
        self.enroll()
        for t in [31,180,298,375,600,940]:
            future=int(time.time()+t*86400)
            with patch('time.time',return_value=future):
                response=self.c.get(self.prefix+'mobile/version')
                self.assertEqual(response.status_code,200)
                self.assertIn('Max-Age=31536000',response.headers['set-cookie'])
        self.assertNotIn('token',response.json())

    def test_tamper_and_origin(self):
        self.enroll()
        for headers in [{'Origin':'https://example.test'},{'Sec-Fetch-Site':'cross-site'},{'Host':'fake.example.test'}]:
            self.assertEqual(self.c.get(self.prefix+'contacts',headers=headers).status_code,403)
        with self.assertRaises(WebSocketDisconnect):
            with self.c.websocket_connect('wss://'+SETTINGS['host']+self.prefix+'calls/media/check',headers={'origin':'https://example.test'}):pass
        del self.c.headers['origin']
        self.assertEqual(self.c.post(self.prefix+'auth/revoke',json={}).status_code,403)
        cookie=self.c.cookies[cloud.COOKIE]
        self.c.cookies.clear()
        self.c.cookies.set(cloud.COOKIE,'x'+cookie[1:])
        self.assertEqual(self.c.get(self.prefix+'sms/messages').status_code,401)
        self.assertEqual(self.c.get(self.prefix+'calls/active',headers={GATE:identity()}).status_code,401)

    def test_revoked_denies_data_and_audio(self):
        self.enroll()
        response=self.c.get(self.prefix+'mobile/version')
        tag=response.json()['device']
        uid=next(r['id'] for r in phone_auth.devices() if r['id'].startswith(tag))
        self.assertTrue(phone_auth.revoke_device(uid))
        self.assertEqual(self.c.get(self.prefix+'sms/messages').status_code,401)
        self.assertIn('用邮箱验证并配对',self.c.get('/phone/').text)
        with self.assertRaises(WebSocketDisconnect):
            with self.c.websocket_connect('wss://'+SETTINGS['host']+self.prefix+'calls/media/check'):pass

    def test_legacy_needs_access_for_upgrade(self):
        token=gw.pair(gw.Pair(code=code(),name='iPhone · Cloudflare'))['token']
        old=dict(target=self.app.devices.identity(dict(sub='owner')),token=token,expires=int(time.time())+1000)
        self.c.cookies.set(cloud.COOKIE,gw.pack(old).decode(),domain=SETTINGS['host'],path='/')
        self.assertEqual(self.c.get(self.prefix+'contacts').status_code,401)
        login=identity()
        response=self.c.get('/',headers={GATE:login})
        self.assertIn('location.replace("/phone/")',response.text)
        self.assertIn('Max-Age=31536000',response.headers['set-cookie'])
        self.assertEqual(self.c.get(self.prefix+'contacts').status_code,200)
        # A migrated device must not silently re-enroll after the owner removes it.
        self.assertTrue(phone_auth.revoke_device(gw.auth('Bearer '+token)))
        self.assertEqual(self.c.post(API+'auth/pair',json={'confirmed':True},headers={GATE:login}).status_code,409)

    def test_disabled_by_default(self):
        self.enroll()
        self.app.device_entry=False
        self.assertEqual(self.c.get('/phone/').status_code,403)
        self.assertEqual(self.c.get(self.prefix+'contacts').status_code,403)

if __name__=='__main__':
    unittest.main()
