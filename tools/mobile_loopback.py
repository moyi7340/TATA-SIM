"""Exercise the private origin with synthetic signed identities, real WS, virtual TTYs."""
import asyncio
import grp
import json
import os
import time
from unittest.mock import patch

import httpx
import jwt
from cryptography.hazmat.primitives.asymmetric import rsa
from websockets.asyncio.client import unix_connect

async def answer_over_socket(server, data_dir, modem, call, tone, has_tone, wait_for, native=False):
    import cloud
    assert server.root==data_dir.resolve()
    host='phone.example.test'
    config=dict(host=host,team='fixture',aud='b'*64,email='example@example.test')
    if native:config['device_entry']='/phone/'
    f=data_dir/'settings.json'
    f.write_text(json.dumps(config))
    k=rsa.generate_private_key(public_exponent=65537,key_size=2048)
    timing=int(time.time())
    assertion=jwt.encode(dict(email=config['email'],sub='owner',iss='https://fixture.cloudflareaccess.com',
                              aud=[config['aud']],iat=timing,exp=timing+90),
                         k,algorithm='RS256',headers={'kid':'local'})
    async def fake_key(self,kid):
        assert kid=='local'
        return k.public_key()
    sock=data_dir/'test.sock'
    with patch.object(cloud,'SOCKET',sock),patch('grp.getgrnam',return_value=grp.getgrgid(os.getgid())), \
         patch.object(cloud.Access,'key',fake_key):
        listener=asyncio.create_task(cloud.serve(server,f))
        try:
            for _ in range(160):
                if sock.exists():break
                if listener.done():raise RuntimeError('Origin failed to start')
                await asyncio.sleep(.01)
            transport=httpx.AsyncHTTPTransport(uds=str(sock))
            origin='https://'+host
            hdr={'host':host,'origin':origin,'cf-access-jwt-assertion':assertion}
            async with httpx.AsyncClient(transport=transport,base_url='http://'+host+'/api/v1/',
                                         headers=hdr,trust_env=False) as c:
                pair=await c.post('auth/pair',json={'confirmed':True})
                assert pair.status_code==200, pair.status_code
                cookie=cloud.COOKIE+'='+pair.cookies[cloud.COOKIE]
                c.headers['cookie']=cookie  # httpx speaks only over the local Unix socket
                socket_headers={'cookie':cookie,'cf-access-jwt-assertion':assertion}
                prefix=''
                if native:
                    c.base_url='http://'+host+'/phone/api/v1/'
                    prefix='/phone'
                    token=server.uid()+server.uid()
                    response=await c.post('push/bind',json=dict(environment='development',
                         bundle='com.example.tatasim',call_key=token,voip='b'*64))
                    assert response.status_code==200
                    c.cookies.clear()
                    c.headers.pop('cookie')
                    c.headers.pop('cf-access-jwt-assertion')
                    socket_headers={'X-Tata-Call-Key':token}
                    c.headers.update(socket_headers)
                    assert (await c.get('sms/messages')).status_code==403
                    assert (await c.post('calls/dial',json={})).status_code==403
                async def api(p,body=None):
                    r=await (c.get(p) if body is None else c.post(p,json=body))
                    assert r.status_code==200,(p,r.status_code)
                    return r.json()
                state=await api('calls/active')
                assert state['status']=='ringing'
                if native:
                    assert 'caller' not in state
                    identified=await c.get('calls/active',headers={'X-Tata-Caller-For':state['id']})
                    assert identified.json()['caller']['number']==call['peer']
                    print('PASS: matched CallKit caller number on incoming modem ring')
                async with unix_connect(str(sock),uri='ws://'+host+prefix+'/api/v1/calls/media/stream',
                                        origin=origin,additional_headers=socket_headers,
                                        compression=None) as ws:
                    hello=json.loads(await ws.recv())
                    sid=hello['id']
                    assert hello['rate']==8000 and hello['samples']==160
                    received=0
                    async def exchange():
                        nonlocal received
                        async for frame in ws:
                            assert len(frame)==320
                            received+=int(has_tone(frame,950))
                            await ws.send(tone(600))
                    worker=asyncio.create_task(exchange())
                    try:
                        await wait_for(lambda:api('calls/media/'+sid),lambda out:out['ready'],'phone media')
                        name='calls/'+call['id']+'/'
                        wrong=await c.post(name+'answer',json={'session':sid})
                        assert wrong.status_code==409 and 'ATA' not in modem.commands
                        await api(name+'answer',dict(confirmed=True,session=sid))
                        await wait_for(lambda:api('calls/active'),lambda a:a and a['status']=='connected' and
                                       received>=15 and modem.received>=15,'mobile two-way audio')
                        await api(name+'hangup',{})
                        await wait_for(lambda:api('calls/active'),lambda a:a is None,'remote hangup')
                        if native:
                            assert (await c.get('calls/history')).status_code==403
                            print('PASS: scoped CallKit key without cookies, no dialing or SMS')
                        else:
                            assert (await api('calls/history'))[0]['reason']=='local_hangup'
                        print('PASS: Cloudflare origin, actual Unix socket and WebSocket. Virtual two-way frames',
                              modem.received,received)
                    finally:
                        worker.cancel()
                        await asyncio.gather(worker,return_exceptions=True)
                await asyncio.sleep(.2)
                assert sid not in cloud.media.sessions
        finally:
            listener.cancel()
            await asyncio.gather(listener,return_exceptions=True)

async def browser_check(server, data_dir, modem):
    """Local-only synthetic Access edge for Playwright. Uses ephemeral USB serial fixtures."""
    import datetime
    import ipaddress
    import socket
    from pathlib import Path
    import cloud
    import uvicorn
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.x509.oid import NameOID
    assert server.root==data_dir.resolve() and not server.telegram_bridge.config
    assert os.isatty(modem.at_slave) and os.environ['AT_PORT']==os.ttyname(modem.at_slave)
    with server.tx():
        server.incoming('+14155550123','TATA 连接测试 · 验证码 314592')
    key=rsa.generate_private_key(public_exponent=65537,key_size=2048)
    name=x509.Name([x509.NameAttribute(NameOID.COMMON_NAME,'127.0.0.1')])
    now=datetime.datetime.now(datetime.timezone.utc)
    cert=(x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(key.public_key())
          .serial_number(x509.random_serial_number()).not_valid_before(now-datetime.timedelta(minutes=5))
          .not_valid_after(now+datetime.timedelta(minutes=10))
          .add_extension(x509.SubjectAlternativeName([x509.IPAddress(ipaddress.ip_address('127.0.0.1'))]),False)
          .sign(key,hashes.SHA256()))
    pub,prv=data_dir/'test.crt',data_dir/'test.key'
    pub.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    prv.write_bytes(key.private_bytes(serialization.Encoding.PEM,serialization.PrivateFormat.PKCS8,
                                      serialization.NoEncryption()))
    edge=rsa.generate_private_key(public_exponent=65537,key_size=2048)
    site=cloud.CloudSite(server,dict(device_entry='/phone/',host='phone.example.test',team='fixture',aud='b'*64,email='phone@example.test'))
    access=site.access
    access.keys={'test':edge.public_key()}
    access.attempted=access.updated=time.monotonic()
    token=jwt.encode(dict(email=access.email,sub='owner',iss=access.issuer,aud=[access.aud],
                          iat=int(time.time()),exp=int(time.time())+180),
                     edge,algorithm='RS256',headers={'kid':'test'}).encode()
    ring=False
    async def edge_sim(scope,receive,send):
        nonlocal ring
        assert scope['client'][0]=='127.0.0.1'
        if not scope['path'].startswith('/phone/'):
            scope=dict(scope,headers=scope['headers']+[(b'cf-access-jwt-assertion',token)])
        await site(scope,receive,send)
        if not ring and scope['type']=='websocket' and scope['path'].endswith('/check'):
            ring=True
            asyncio.get_running_loop().call_later(1.0,modem.ring)
    with socket.socket() as sock:
        sock.bind(('127.0.0.1',0))
        sock.listen(12)
        local='127.0.0.1:'+str(sock.getsockname()[1])
        header='content-security-policy'
        site.headers[header]=site.headers[header].replace(access.host,local)
        access.host,access.origin=local,'https://'+local
        opts=uvicorn.Config(edge_sim,ssl_certfile=str(pub),ssl_keyfile=str(prv),proxy_headers=False,
                            access_log=False,lifespan='off',log_level='error',ws_per_message_deflate=False,
                            timeout_graceful_shutdown=1)
        listener=cloud.SocketServer(opts)
        job=asyncio.create_task(listener.serve(sockets=[sock]))
        proc=None
        try:
            while not listener.started:
                if job.done():raise RuntimeError('Local HTTPS test failed to start')
                await asyncio.sleep(.02)
            proc=await asyncio.create_subprocess_exec('node',str(Path(__file__).with_name('test-mobile.cjs')),access.origin)
            result=await asyncio.wait_for(proc.wait(),60)
            assert result==0 and modem.received>=10, ('browser exit',result,'uplink tone frames',modem.received)
            print('PASS: browser audio to virtual modem, 600 Hz frames:',modem.received)
        finally:
            if proc and proc.returncode is None:
                proc.kill()
                await proc.wait()
            listener.should_exit=True
            await job
