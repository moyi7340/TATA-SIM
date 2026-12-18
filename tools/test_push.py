"""Offline push/CallKit regression suite. No APNs, SIM, Telegram or user keys."""
import os,sys,time,json,secrets,unittest,hmac,hashlib
from unittest.mock import patch
from pathlib import Path
from types import SimpleNamespace
import httpx,jwt
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from starlette.testclient import TestClient
from starlette.websockets import WebSocketDisconnect
from test_cloud import gw,site,API,ORIGIN,GATE,identity,phone_auth,scratch
import alerts as a
import cloud
import notification_check

assert gw.mock and gw.root==Path(scratch.name).resolve()
BASE='/phone'+API
KEY='7c'*32
ALERT='af'*32
VOIP='01'*32

class Notifications(unittest.TestCase):
    def setUp(self):
        with gw.tx():
            gw.sql('DELETE FROM clients')
            gw.calls.call=gw.calls.link=gw.calls.end_reason=None
            gw.setpolicy(True,None)
        self.site=site()
        self.site.device_entry=True
        self.phone=TestClient(self.site,base_url=ORIGIN,headers={'origin':ORIGIN,'content-type':'application/json'})
        r=self.phone.post(API+'auth/pair',headers={GATE:identity()},json={'confirmed':True})
        self.assertEqual(r.status_code,200)
        self.uid=gw.sql('SELECT id FROM clients').fetchone()[0]
        self.native=TestClient(self.site,base_url=ORIGIN,headers={'origin':ORIGIN,'X-Tata-Call-Key':KEY})
        self.key=ec.generate_private_key(a.P256)
        self.file=Path(scratch.name)/'synthetic.p8'
        self.file.write_bytes(self.key.private_bytes(serialization.Encoding.PEM,serialization.PrivateFormat.PKCS8,
                                                     serialization.NoEncryption()))
        self.env=patch.dict(os.environ,dict(APNS_ENV='development',KEY_ID='A'*10,TEAM_ID='B'*10,
                            BUNDLE_ID=a.BUNDLE,APNS_KEY=str(self.file)))
        self.env.start()
        self.addCleanup(self.env.stop)
        self.addCleanup(self.phone.close)
        self.addCleanup(self.native.close)

    def bind(self,**overrides):
        form=dict(call_key=KEY,environment='development',bundle=a.BUNDLE,alert=ALERT,voip=VOIP)
        form.update(overrides)
        return self.phone.post(BASE+'push/bind',json=form)

    def ring(self):
        with gw.tx():
            gw.calls.begin('+10000000000',True)
            return gw.calls.call['id']

    def two_phones(self):
        self.assertEqual(self.bind().status_code,200)
        second=TestClient(self.site,base_url=ORIGIN,
                          headers={'origin':ORIGIN,'content-type':'application/json','user-agent':'TATA-iOS/1.9'})
        self.addCleanup(second.close)
        self.assertEqual(second.post(API+'auth/pair',headers={GATE:identity()},json={'confirmed':True}).status_code,200)
        key='bc'*32
        registration=dict(call_key=key,environment='development',bundle=a.BUNDLE,alert='d0'*32,voip='fa'*32)
        self.assertEqual(second.post(BASE+'push/bind',json=registration).status_code,200)
        uid=a.owner(key)
        self.assertTrue(uid)
        self.assertNotEqual(uid,self.uid)
        native=TestClient(self.site,base_url=ORIGIN,headers={'origin':ORIGIN,'X-Tata-Call-Key':key})
        self.addCleanup(native.close)
        return second,native,uid

    def test_two_independent_subscriptions(self):
        phone,native,uid=self.two_phones()
        for kind,channel in [('sms','alert'),('missed','alert'),('incoming','voip')]:
            self.assertCountEqual([i[:2] for i in a.recipients(kind)],[(self.uid,channel),(uid,channel)])
        with patch.object(a,'post',return_value=httpx.Response(200)) as send:
            self.assertEqual(phone.post(BASE+'push/test',json={'channel':'alert'}).json(),{'result':'accepted'})
            self.assertEqual(send.call_count,1)
            self.assertTrue(send.call_args.args[0].endswith('/'+'d0'*32))
        self.assertEqual(self.bind(voip='').status_code,200)
        self.assertEqual([i[0] for i in a.recipients('incoming')],[uid])
        self.assertEqual(len(a.recipients('sms')),2)
        self.assertEqual(self.bind().status_code,200)
        self.assertTrue(phone_auth.revoke_device(uid))
        self.assertEqual(native.get(BASE+'calls/active').status_code,401)
        self.assertEqual([i[0] for i in a.recipients('sms')],[self.uid])
        self.assertEqual([i[0] for i in a.recipients('incoming')],[self.uid])
        self.assertEqual(a.owner(KEY),self.uid)

    def test_notification_report_is_read_only_and_private(self):
        phone,_,uid=self.two_phones()
        with patch.object(a,'post',return_value=httpx.Response(200)):
            self.assertEqual(phone.post(BASE+'push/test',json={'channel':'alert'}).status_code,200)
        before=gw.sql('SELECT total_changes()').fetchone()[0]
        with patch.object(a,'post',side_effect=AssertionError('unexpected APNs request')):
            report=notification_check.report(gw.root/'gateway.db')
        self.assertEqual(gw.sql('SELECT total_changes()').fetchone()[0],before)
        self.assertIn('Apple 已受理',report)
        self.assertIn(uid[:8],report)
        for secret in (KEY,ALERT,VOIP,'bc'*32,'fa'*32,'d0'*32,self.uid,uid):
            self.assertNotIn(secret,report)

    def media_stream(self,owner):
        bridge=cloud.MobileBridge(owner)
        bridge.frames=4
        bridge.last_play=bridge.mic=time.monotonic()
        cloud.media.sessions[bridge.id]=bridge
        self.addCleanup(cloud.media.sessions.pop,bridge.id,None)
        self.addCleanup(bridge.stop)
        return bridge

    def test_two_devices_only_first_answer_takes_line(self):
        phone,native,uid=self.two_phones()
        gw.calls.available=True
        call=self.ring()
        url=BASE+'calls/'+call+'/'
        first,second=self.media_stream(self.uid),self.media_stream(uid)
        for client in (self.native,native):
            self.assertEqual(client.get(BASE+'calls/active').json()['id'],call)
        self.assertEqual(native.post(url+'answer',json=dict(confirmed=True,session=first.id)).status_code,409)
        self.assertEqual(self.native.post(url+'answer',json=dict(confirmed=True,session=first.id)).status_code,200)
        for phase in ('answering','connected'):
            if phase=='connected':
                with gw.tx():gw.calls.transition('connected')
            self.assertEqual(self.native.get(BASE+'calls/active').json()['status'],phase)
            self.assertIsNone(native.get(BASE+'calls/active').json())
            for op in ('answer','reject','hangup','dtmf'):
                self.assertEqual(native.post(url+op,json=dict(confirmed=True,session=second.id,tone='2')).status_code,409)
            self.assertFalse(second.claimed)
            self.assertIs(gw.calls.link,first)
            self.assertIsNone(gw.calls.end_reason)
        self.assertEqual(self.native.post(url+'hangup',json={}).status_code,200)
        self.assertEqual(gw.calls.end_reason,'local_hangup')

    def test_late_web_decline_cannot_end_another_phones_call(self):
        phone,native,uid=self.two_phones()
        gw.calls.available=True
        call=self.ring()
        url=BASE+'calls/'+call+'/'
        bridge=self.media_stream(uid)
        self.assertEqual(native.post(url+'answer',json=dict(confirmed=True,session=bridge.id)).status_code,200)
        for phase in ('answering','connected'):
            if phase=='connected':
                with gw.tx():gw.calls.transition('connected')
            for op in ('reject','hangup'):
                self.assertEqual(self.phone.post(url+op,json={}).status_code,409)
                self.assertIsNone(gw.calls.end_reason)
            self.assertEqual(phone.post(url+'reject',json={}).status_code,409)
            self.assertIsNone(gw.calls.end_reason)
            self.assertTrue(self.phone.get(BASE+'calls/active').json()['other_device'])
            self.assertFalse(phone.get(BASE+'calls/active').json().get('other_device'))
        self.assertEqual(phone.post(url+'hangup',json={}).status_code,200)

    def test_enroll_and_erase(self):
        result=self.bind()
        self.assertEqual(result.status_code,200)
        self.assertTrue(all(result.json()[v] for v in ('apns','alert','voip')))
        for token in (KEY,VOIP,ALERT):
            self.assertNotIn(token,result.text)
            self.assertNotIn(token,repr(tuple(gw.sql('SELECT * FROM push_devices').fetchone())))
        self.assertEqual(a.owner(KEY),self.uid)
        self.assertEqual(self.phone.delete(BASE+'push/native').status_code,200)
        self.assertIsNone(a.owner(KEY))
        self.assertEqual(self.bind(voip='').status_code,200)
        self.assertIsNone(a.owner(KEY))
        self.assertFalse(a.recipients('incoming'))

    def test_capability_no_data_or_dial(self):
        self.bind()
        self.ring()
        status=self.native.get(BASE+'calls/active').json()
        self.assertEqual(set(status),{'id','status','audio_ready'})
        for path in ['push/status','sms/messages','device/status','contacts','calls/history','calls/policy']:
            self.assertEqual(self.native.get(BASE+path).status_code,403,path)
        for path in ['push/bind','sms/send','sms/read','calls/dial','auth/revoke','device/backup']:
            self.assertEqual(self.native.post(BASE+path,json={}).status_code,403,path)
        self.assertEqual(self.native.get(BASE+'calls/active',headers={'origin':'https://other.example'}).status_code,403)
        self.assertEqual(self.native.get(BASE+'calls/active',headers={'x-tata-call-key':'b'*64}).status_code,401)
        self.assertEqual(self.native.get(BASE+'calls/active',headers=[('x-tata-call-key',KEY),('x-tata-call-key',KEY)]).status_code,401)
        self.assertEqual(self.native.post(BASE+'calls/'+status['id']+'/hangup',json={}).status_code,409)
        self.assertIsNone(gw.calls.end_reason)

    def test_other_device(self):
        self.bind()
        x=self.ring()
        with gw.tx():
            gw.calls.link=SimpleNamespace(owner='someoneelse',rx=0,tx=0)
            gw.calls.transition('connected')
        for action in ('hangup','reject','answer','dtmf'):
            self.assertEqual(self.native.post(BASE+'calls/'+x+'/'+action,json={}).status_code,409)
        self.assertIsNone(self.native.get(BASE+'calls/active').json())
        self.assertIsNone(gw.calls.end_reason)

    def test_caller_identity_is_for_this_call_only(self):
        self.bind()
        cid=self.ring()
        url=BASE+'calls/active'
        header='X-Tata-Caller-For'
        for value in ('', '0'*32, 'wrong', '+10000000000', 'a'*40):
            self.assertNotIn('caller',self.native.get(url,headers={header:value}).json())
        self.assertNotIn('caller',self.native.get(url,headers=[(header,cid),(header,cid)]).json())
        result=self.native.get(url,headers={header:cid})
        self.assertEqual(result.json()['caller'],{'number':'+10000000000'})
        self.assertIn('no-store',result.headers['cache-control'])
        self.assertEqual(self.native.get(url,headers={header:cid,'X-Tata-Call-Key':'f'*64}).status_code,401)
        with gw.tx():
            gw.calls.call=None
            gw.calls.begin('+14155550124',True)
        self.assertNotIn('caller',self.native.get(url,headers={header:cid}).json())
        with gw.tx():
            gw.calls.call['direction']='out'
        self.assertIsNone(self.native.get(url,headers={header:gw.calls.call['id']}).json())

    def test_caller_identity_late_number_and_saved_contact(self):
        phone,other,uid=self.two_phones()
        cid=self.ring()
        header={'X-Tata-Caller-For':cid}
        def snapshot(device):
            return device.get(BASE+'calls/active',headers=header).json()
        with gw.tx():
            gw.calls.transition('ringing',peer='未知')
        self.assertNotIn('caller',snapshot(other))
        saved=self.phone.post(BASE+'contacts',json={'peer':'(415) 555-0123','name':'林楠'}).json()
        with gw.tx():
            gw.calls.transition('ringing',peer='+14155550123')
        expected={'name':'林楠','number':'+14155550123'}
        for target in (self.native,other):
            self.assertEqual(snapshot(target)['caller'],expected)
        with gw.tx():
            gw.calls.link=SimpleNamespace(owner=uid,rx=0,tx=0)
            gw.calls.transition('connected')
        self.assertIsNone(snapshot(self.native))
        self.assertEqual(snapshot(other)['caller'],expected)
        self.assertEqual(self.phone.delete(BASE+'contacts/'+saved['id']).status_code,200)
        self.assertEqual(snapshot(other)['caller'],{'number':'+14155550123'})
        with gw.tx(),patch.object(a,'emit'):
            self.assertFalse(gw.incoming('4155550123','fixture')['muted'])
        with gw.tx():
            gw.calls.end_reason='remote_end'
        self.assertIsNone(snapshot(other))

    def test_caller_formats_and_ambiguous_contacts(self):
        for peer in ('','匿名','未知',None,'00','0000','+01234','+1;12345678901','+12\n34','+1'*13):
            self.assertIsNone(cloud.incoming_identity(gw,peer))
        self.assertEqual(cloud.incoming_identity(gw,'10010'),{'number':'10010'})
        for peer,name in [('13900001111','测试\u202e\n联系人'),('+14155550178','甲'),('14155550178','乙')]:
            self.assertEqual(self.phone.post(BASE+'contacts',json={'peer':peer,'name':name}).status_code,200)
        self.assertEqual(cloud.incoming_identity(gw,'008613900001111'),
                         {'number':'+8613900001111','name':'测试联系人'})
        self.assertEqual(cloud.incoming_identity(gw,'4155550178'),{'number':'4155550178'})
        self.assertEqual(cloud.incoming_identity(gw,'+14155550178')['name'],'甲')
        self.assertNotIn('name',cloud.incoming_identity(gw,'+4414155550178'))

    def test_confirm_requires_ready_media(self):
        self.bind()
        url=BASE+'calls/'+self.ring()+'/'
        gw.calls.available=True
        for x in ({},{'confirmed':1},{'confirmed':True,'session':'bad'}):
            self.assertEqual(self.native.post(url+'answer',json=x).status_code,409)
        self.assertEqual(self.native.post(url+'reject',json={}).status_code,200)
        self.assertEqual(gw.calls.end_reason,'rejected')

    def test_revoke(self):
        self.bind()
        recipient=a.recipients('sms')[0]
        self.assertTrue(phone_auth.revoke_device(self.uid))
        self.assertIsNone(a.owner(KEY))
        self.assertEqual(gw.sql('SELECT count(*) FROM push_devices').fetchone()[0],0)
        self.assertEqual(a.deliver(recipient,'sms',None,time.monotonic()),'revoked')
        self.assertEqual(self.native.get(BASE+'calls/active').status_code,401)
        self.assertEqual(self.phone.get(BASE+'push/status').status_code,401)

    def test_invalid_enrollment(self):
        self.assertEqual(self.bind(environment='production').status_code,409)
        for bad in [dict(call_key=''),dict(alert='x'),dict(alert='',voip=''),dict(voip=ALERT),
                    dict(bundle='com.apple.test'),dict(endpoint='https://untrusted.invalid')]:
            self.assertEqual(self.bind(**bad).status_code,422)
        self.assertFalse(a.recipients('sms'))

    def test_headers_private_and_cached(self):
        self.bind()
        call_id=self.ring()
        signed=[]
        for kind in ['incoming','sms','missed','failed']:
            target=a.recipients(kind)[0]
            with patch.object(a,'post',return_value=httpx.Response(200)) as post:
                self.assertEqual(a.deliver(target,kind,call_id,time.monotonic()),'accepted')
                url,opts=post.call_args.args
                self.assertEqual(url,'https://api.sandbox.push.apple.com/3/device/'+(VOIP if kind=='incoming' else ALERT))
                head,body=opts['headers'],opts['json']
                signed.append(head['authorization'].split()[-1])
                self.assertEqual(jwt.decode(signed[-1],self.key.public_key(),algorithms=['ES256'])['iss'],'B'*10)
                self.assertEqual(head['apns-topic'],a.BUNDLE+('.voip' if kind=='incoming' else ''))
                self.assertEqual(head['apns-priority'],'10')
                self.assertNotIn('+10000000000',json.dumps(body))
                if kind=='incoming':
                    self.assertEqual(body,{'aps':{},'kind':'incoming','call_id':call_id})
                    self.assertEqual((head['apns-push-type'],head['apns-expiration']),('voip','0'))
                else:
                    self.assertNotIn(call_id,json.dumps(body))
                    self.assertEqual(head['apns-push-type'],'alert')
                    self.assertEqual(body['aps']['sound'],'default')
        self.assertEqual(len(set(signed)),1)

    def test_never_fake_voip(self):
        self.bind()
        self.assertEqual(self.phone.post(BASE+'push/test',json={'channel':'voip'}).status_code,422)
        with patch.object(a,'post',return_value=httpx.Response(200)) as send:
            self.assertEqual(self.phone.post(BASE+'push/test',json={'channel':'alert'}).json(),{'result':'accepted'})
            self.assertEqual(self.phone.post(BASE+'push/test',json={'channel':'alert'}).status_code,429)
            self.assertEqual(send.call_count,1)
            self.assertEqual(send.call_args.args[1]['headers']['apns-push-type'],'alert')
            self.assertEqual(send.call_args.args[1]['json']['kind'],'test')

    def test_race_token_replaced_while_sending(self):
        self.bind()
        def replace(*args):
            self.bind(alert='cd'*32)
            return httpx.Response(410)
        with patch.object(a,'post',replace):
            self.assertEqual(a.deliver(a.recipients('sms')[0],'sms',None,time.monotonic()),'revoked')
        self.assertTrue(a.status(self.uid)['alert'])
        with patch.object(a,'post',return_value=httpx.Response(410)):
            self.assertEqual(a.deliver(a.recipients('sms')[0],'sms',None,time.monotonic()),'expired')
        self.assertFalse(a.status(self.uid)['alert'])
        self.assertTrue(a.status(self.uid)['voip'])

    def test_late_call_never_sent(self):
        self.bind()
        ring=self.ring()
        target=a.recipients('incoming')[0]
        with patch.object(a,'post') as send:
            self.assertEqual(a.deliver(target,'incoming',ring,time.monotonic()-15),'ended')
            gw.calls.end_reason='remote_end'
            self.assertEqual(a.deliver(target,'incoming',ring,time.monotonic()),'ended')
            send.assert_not_called()

    def test_only_complete_new_unmuted_sms(self):
        def msg(*values):
            with patch.object(gw.pdu,'deliver',return_value=values):gw.receive(gw.uid())
        with patch.object(a,'emit') as notify:
            msg('10010','验证码 913',0,'a',2,1)
            self.assertEqual(notify.call_count,0)
            msg('10010','924',0,'a',2,2)
            self.assertEqual(notify.call_count,1)
            self.assertEqual(notify.call_args.args[0],'sms')
            self.assertNotIn('913924',repr(notify.call_args))
            with gw.tx():gw.save('contact',dict(peer='106868',blocked=True))
            msg('106868','private',0,None,1,1)
            self.assertEqual(notify.call_count,1)
            with patch.object(gw.pdu,'deliver',return_value=('10010','abc',0,None,1,1)):
                raw=gw.uid()
                gw.receive(raw);gw.receive(raw)
                self.assertEqual(notify.call_count,2)

    def test_web_encrypt_decrypt_and_authorization(self):
        secret=secrets.token_bytes(16)
        device=ec.generate_private_key(a.P256)
        sub=dict(endpoint='https://web.push.apple.com/'+'a'*75,p256dh=a.encode(a.public(device)),auth=a.encode(secret))
        response=self.phone.post(BASE+'push/web',json=sub)
        self.assertEqual(response.status_code,200)
        self.assertTrue(response.json()['web'])
        self.assertNotIn(sub['endpoint'],response.text)
        for dest in ['http://web.push.apple.com/abc','https://localhost:8765/','https://web.push.apple.com@other.example/key',
                     sub['endpoint']+'?url=x',sub['endpoint']+'#x','https://web.push.apple.com.example/'+('y'*30)]:
            self.assertEqual(self.phone.post(BASE+'push/web',json=dict(sub,endpoint=dest)).status_code,422)
        with patch.object(a,'post',return_value=httpx.Response(201)) as send:
            self.assertEqual(a.deliver(a.recipients('sms')[0],'sms',None,time.monotonic()),'accepted')
            url,request=send.call_args.args
            self.assertEqual(url,sub['endpoint'])
            auth=request['headers']['Authorization']
            signing=ec.EllipticCurvePublicKey.from_encoded_point(a.P256,a.decode(response.json()['web_key']))
            jwt.decode(auth.split('t=')[1].split(',')[0],signing,algorithms=['ES256'],audience='https://web.push.apple.com')
            raw=request['content']
            salt,server_pub,ciphertext=raw[:16],raw[21:86],raw[86:]
            self.assertEqual(raw[16:21],b'\0\0\x10\0\x41')
            def mac(key,data):return hmac.new(key,data,hashlib.sha256).digest()
            shared=device.exchange(ec.ECDH(),ec.EllipticCurvePublicKey.from_encoded_point(a.P256,server_pub))
            ikm=mac(mac(secret,shared),b'WebPush: info\0'+a.public(device)+server_pub+b'\x01')
            prk=mac(salt,ikm)
            cek=mac(prk,b'Content-Encoding: aes128gcm\0\x01')[:16]
            nonce=mac(prk,b'Content-Encoding: nonce\0\x01')[:12]
            plain=AESGCM(cek).decrypt(nonce,ciphertext,None)
            self.assertEqual(plain[-1],2)
            self.assertEqual(set(json.loads(plain[:-1])),{'kind','time'})
        self.assertEqual(self.phone.delete(BASE+'push/web').status_code,200)
        self.assertFalse(a.recipients('sms'))

    def test_no_stream_for_idle_key(self):
        self.bind()
        with self.assertRaises(WebSocketDisconnect):
            with self.native.websocket_connect('wss://phone.example.test'+BASE+'calls/media/stream'):pass

    def test_unpaired_worker_only(self):
        self.phone.cookies.clear()
        r=self.phone.get('/phone/notify-worker.js')
        self.assertEqual(r.status_code,200)
        self.assertEqual(r.headers['service-worker-allowed'],'/phone/')
        self.assertNotIn('__Host-tata',r.text)
        self.assertEqual(self.phone.get(BASE+'push/status').status_code,401)
        self.assertEqual(self.bind().status_code,401)

if __name__=='__main__':
    unittest.main()
