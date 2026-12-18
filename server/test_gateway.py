import os,tempfile,unittest,time
from pathlib import Path
tmp=tempfile.TemporaryDirectory()
os.environ.update(DATA_DIR=tmp.name,MODE='demo')
os.environ.pop('KEY_FILE',None)
from fastapi.testclient import TestClient
import main as a
import pdu
P='/api/v1'
class Tests(unittest.TestCase):
    def test_filter_persistence(self):
        with a.tx():before=a.setpolicy(True,15)
        url=P+'/calls/policy'
        def toggle(v,on):
            return self.client.put(url,json=dict(enabled=True,expected_version=v,contacts_only=on),headers={'Idempotency-Key':a.uid()})
        after=toggle(before['version'],True).json()
        self.assertTrue(after['contacts_only'])
        self.assertEqual(before['expires_at'],after['expires_at'])
        self.assertEqual(toggle(before['version'],False).status_code,409)
        with a.tx():
            self.assertTrue(a.setpolicy(False,None)['contacts_only'])
            v=a.setpolicy(True,None)['version']
        self.assertFalse(toggle(v,False).json()['contacts_only'])
        with a.tx():a.setpolicy(False,None)
    @classmethod
    def setUpClass(cls):
        a.recover()
        cls.client=TestClient(a.app)
        token=cls.client.post(P+'/demo',headers={'X-Demo':'local'}).json()['token']
        cls.client.headers.update({'Authorization':'Bearer '+token})
    def test_appearance_resources(self):
        client=TestClient(a.app)
        html=client.get('/').text
        self.assertLess(html.index('/appearance.js?'),html.index('/ui.css?'))
        for path,mime in [('appearance.js','text/javascript'),('ui.css','text/css')]:
            response=client.get('/'+path+'?v=160')
            self.assertEqual(response.status_code,200)
            self.assertEqual(response.headers['content-type'].split(';')[0],mime)
            self.assertEqual(response.content,Path(__file__).with_name(path).read_bytes())
        self.assertEqual(client.get('/main.py').status_code,404)
    def test_pair(self):
        with a.tx():a.sql('insert into pairing values(?,?)',a.digest('one'),time.time()+5)
        c=TestClient(a.app)
        self.assertEqual(c.get(P+'/device/status').status_code,401)
        token=c.post(P+'/auth/pair',json=dict(code='one')).json()['token']
        self.assertEqual(c.post(P+'/auth/pair',json=dict(code='one')).status_code,401)
        c.headers.update({'Authorization':'Bearer '+token})
        self.assertEqual(c.get(P+'/device/status').status_code,200)
        c.post(P+'/auth/revoke')
        self.assertEqual(c.get(P+'/device/status').status_code,401)
    def test_read_selected_without_consuming_newer_arrivals(self):
        with a.tx():
            first=a.incoming('12223','First message')
            other=a.incoming('12223','Later arrival')
            contact=a.save('contact',dict(peer='12223',name='Example',blocked=False))
        endpoint=P+'/sms/read'
        fetch=lambda ids:self.client.post(endpoint,json={'ids':ids})
        self.assertEqual(TestClient(a.app).post(endpoint,json={'ids':[first['id']]}).status_code,401)
        for ids in [[],['not-a-message'],[first['id']]*501]:
            self.assertEqual(fetch(ids).status_code,422)
        ids=[first['id'],first['id'],a.uid(),contact['id']]
        self.assertEqual(fetch(ids).json(),{'changed':1})
        self.assertEqual(fetch(ids).json(),{'changed':0})
        self.assertTrue(a.get(first['id'])['read'])
        self.assertFalse(a.get(other['id'])['read'])
        self.assertNotIn('read',a.get(contact['id']))
    def test_sms_preferences(self):
        endpoint=P+'/sms/preferences'
        with a.tx():
            x=a.incoming('10121','One')
            y=a.save('contact',dict(name='Other',peer='10122',blocked=False))
        req={'id':x['id'],'kind':'arch','enabled':True}
        self.assertEqual(TestClient(a.app).post(endpoint,json=req).status_code,401)
        for bad in (dict(kind='call'),dict(id='xxx'),dict(enabled=1)):
            self.assertEqual(self.client.post(endpoint,json=dict(req,**bad)).status_code,422)
        self.assertEqual(self.client.post(endpoint,json=dict(req,id=y['id'])).status_code,404)
        pinned=self.client.post(endpoint,json=dict(req,kind='pins')).json()
        state=self.client.post(endpoint,json=req).json()
        self.assertEqual(state['version'],pinned['version']+1)
        self.assertEqual(self.client.post(endpoint,json=req).json(),state)
        self.assertIn(x['peer'],state['arch'])
        with a.tx():a.incoming('10122','Unrelated')
        self.assertEqual(self.client.get(endpoint).json(),state)
        with a.tx():a.incoming(x['peer'],'Wake up')
        prefs=self.client.get(endpoint).json()
        self.assertIn(x['peer'],prefs['pins'])
        self.assertNotIn(x['peer'],prefs['arch'])
        self.assertEqual(self.client.post(endpoint,json=dict(req,kind='pins',enabled=False)).json()['pins'],[])

    def test_send(self):
        h={'Idempotency-Key':a.uid()}
        def send(s):return self.client.post(P+'/sms/send',json=dict(recipient='10010',content=s),headers=h)
        x=send('你好'*40)
        self.assertEqual(x.status_code,202)
        self.assertEqual(x.json()['segments'],2)
        self.assertEqual(send('你好'*40).json()['id'],x.json()['id'])
        self.assertEqual(send('more').status_code,409)
        with a.tx():a.state(x.json()['id'],'sending')
        a.recover()
        self.assertEqual(a.get(x.json()['id'])['status'],'unknown')
        self.assertEqual(self.client.post(P+'/sms/messages/'+x.json()['id']+'/retry',headers=h).status_code,409)
    def test_input(self):
        for v in ['10010;AT','100\r10','+','１２３４','1234567890123456']:
            with self.assertRaises(a.HTTPException):a.number(v)
    def test_pdu(self):
        self.assertEqual(list(pdu.submit('10010','Hello'))[0][-10:],'C8329BFD06')
        for s in ['Hello','测试内容','a'*152+'^'*72,'汉'*71,'🧭'*42]:
            pieces=list(pdu.submit('10010',s))
            decoded=[]
            for x in pieces:
                data=bytes.fromhex(x)
                raw=bytes([0,data[1]&64])+data[3:10]+bytes(7)+data[10:]
                peer,body,_,ref,total,index=pdu.deliver(raw.hex())
                self.assertEqual(peer,'10010')
                self.assertEqual(total,len(pieces))
                decoded.append(body)
            self.assertEqual(''.join(decoded),s)
    def test_receive(self):
        packets=[]
        for x in pdu.submit('10010','你好'*75):
            data=bytes.fromhex(x)
            packets.append((bytes([0,64])+data[3:10]+bytes(7)+data[10:]).hex())
        n=len(a.messages())
        for x in reversed(packets):a.receive(x);a.receive(x)
        self.assertEqual(len(a.messages()),n+1)
        self.assertEqual(a.messages()[0]['content'],'你好'*75)
        self.assertEqual(a.otp('验证码 3AZ107'),'3AZ107')
        self.assertIsNone(a.otp('订单 123456'))
    def test_policy(self):
        self.assertFalse(a.current()['enabled'])
        self.assertEqual(self.client.post(P+'/calls/dial').status_code,409)
        self.client.post(P+'/demo/ring')
        self.assertEqual(a.history()[0]['status'],'blocked')
        v=a.current()['version']
        def change(k):return self.client.put(P+'/calls/policy',json=dict(enabled=True,expected_version=v,auto_close_minutes=15),headers={'Idempotency-Key':k})
        k=a.uid()
        self.assertTrue(change(k).json()['enabled'])
        self.assertEqual(change(k).json()['version'],v+1)
        self.assertEqual(change(a.uid()).status_code,409)
        a.recover()
        self.assertTrue(a.current()['enabled'])
        with a.tx():
            x=a.policy();x['expires_at']=a.now(time.time()-10);a.save('policy',x)
        self.assertFalse(a.current()['enabled'])
    def test_backup(self):
        with a.tx():a.incoming('95588','验证码 874351')
        a.backup()
        f=next((Path(tmp.name)/'backups').glob('daily*'))
        dst=Path(tmp.name)/'restored'
        a.restore(f,dst)
        self.assertNotIn(b'874351',dst.read_bytes())
        import sqlite3
        db=sqlite3.connect(dst)
        self.assertEqual(a.unpack(db.execute("select value from objects where kind='sms' order by created desc").fetchone()[0])['code'],'874351')
        db.close()
    def test_concurrent_submit(self):
        from concurrent.futures import ThreadPoolExecutor
        key=a.uid()
        def submit(i):
            with a.tx(): return a.enqueue('10010','一次提交',key)['id']
        with ThreadPoolExecutor(max_workers=8) as pool:
            ids=list(pool.map(submit,range(20)))
        self.assertEqual(len(set(ids)),1)
        self.assertEqual(a.sql('select count(*) from queue where id=?',ids[0]).fetchone()[0],1)
    def test_cursor(self):
        with a.tx():
            cursor=a.sql('select max(seq) from events').fetchone()[0]
            m=a.incoming('10010','测试同步 1111')
        event=a.sync(cursor)
        self.assertEqual(event[0]['resource_id'],m['id'])
        self.assertNotIn('content',event[0])
        self.assertEqual(a.sync(event[0]['seq']),[])
    def test_stream(self):
        with self.client.websocket_connect(P+'/events') as ws:
            self.assertIn('seq',ws.receive_json())
if __name__=='__main__':unittest.main()

class TelegramTest(unittest.TestCase):
    def test_forwarding(self):
        from unittest.mock import patch,Mock
        import telegram_bridge as t
        with patch.object(t,'config','fixture'),patch.object(t,'credentials',return_value=('fixture','fixture')):
            with a.tx():
                msg=a.incoming('10010','模拟收信')
                t.queue_message(msg)
                t.queue_message(msg)
            post=Mock(side_effect=OSError())
            self.assertTrue(t.deliver_one(post))
            with a.tx():
                self.assertEqual(a.sql('select attempts from forwarding where id=?',msg['id']).fetchone()[0],1)
                a.sql('update forwarding set due=0')
            post=Mock()
            post.return_value.status_code=200
            post.return_value.json.return_value={'ok':True}
            self.assertTrue(t.deliver_one(post))
            self.assertFalse(t.deliver_one(post))
            post.assert_called_once()
