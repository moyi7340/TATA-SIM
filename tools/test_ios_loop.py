"""macOS only: exercise the real Swift WKWebView / URLSession join in an isolated iOS Simulator.
Creates, boots and deletes its own simulator. Trusts a short-lived test CA only in that simulator.
All traffic is local, with synthetic identity, token and call state. No physical device is selected.
--resume keeps the shipping SwiftUI app and tests foreground entry without extra authentication.
--resume --dialer also verifies the WebView's keypad, history card and SMS inbox after cold launches.
"""
import asyncio,datetime,ipaddress,os,shutil,socket,subprocess,sys,tempfile,time
from pathlib import Path
from contextlib import closing
import uvicorn
from cryptography import x509
from cryptography.hazmat.primitives import hashes,serialization
from cryptography.hazmat.primitives.asymmetric import rsa,ec
from cryptography.x509.oid import NameOID,ExtendedKeyUsageOID
from starlette.responses import HTMLResponse
from test_cloud import gw,site,identity,GATE,scratch

ROOT=Path(__file__).resolve().parents[1]
BUNDLE='com.example.tatasim'
assert gw.mock and gw.root==Path(scratch.name).resolve() and not gw.telegram_bridge.config

def setup_keys(d):
    now=datetime.datetime.now(datetime.timezone.utc)
    def name(cn):return x509.Name([x509.NameAttribute(NameOID.COMMON_NAME,cn)])
    def cert(cn,issuer,key):
        return (x509.CertificateBuilder().subject_name(name(cn)).issuer_name(name(issuer))
                .public_key(key.public_key()).serial_number(x509.random_serial_number())
                .not_valid_before(now-datetime.timedelta(minutes=3))
                .not_valid_after(now+datetime.timedelta(hours=1)))
    def private(key):
        return key.private_bytes(serialization.Encoding.PEM,serialization.PrivateFormat.PKCS8,
                                 serialization.NoEncryption())
    ca=rsa.generate_private_key(public_exponent=65537,key_size=2048)
    title='TATA local Simulator fixture'
    root=(cert(title,title,ca).add_extension(x509.BasicConstraints(ca=True,path_length=0),True)
          .add_extension(x509.KeyUsage(True,False,False,False,False,True,True,False,False),True)
          .sign(ca,hashes.SHA256()))
    tls=rsa.generate_private_key(public_exponent=65537,key_size=2048)
    leaf=(cert('localhost',title,tls).add_extension(x509.BasicConstraints(ca=False,path_length=None),True)
          .add_extension(x509.SubjectAlternativeName([
              x509.DNSName('localhost'),x509.IPAddress(ipaddress.ip_address('127.0.0.1'))]),False)
          .add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH]),False)
          .sign(ca,hashes.SHA256()))
    (d/'ca.cer').write_bytes(root.public_bytes(serialization.Encoding.DER))
    (d/'local.key').write_bytes(private(tls))
    (d/'local.crt').write_bytes(leaf.public_bytes(serialization.Encoding.PEM))
    (d/'offline.key').write_bytes(private(ec.generate_private_key(ec.SECP256R1())))
    os.environ.update(APNS_KEY=str(d/'offline.key'),APNS_ENV='development',BUNDLE_ID=BUNDLE,
                      TEAM_ID='X'*10,KEY_ID='Y'*10)
    def no_push(*_):raise AssertionError('This test must never send push requests')
    gw.alerts.post=no_push

def command(*args,limit=120):
    return subprocess.check_output(args,timeout=limit,text=True,stderr=subprocess.STDOUT).strip()

def sim(*args):
    return command('xcrun','simctl',*args)

def prepare(d,server_port,resume=False):
    src=d/'ios'
    shutil.copytree(ROOT/'ios',src,ignore=shutil.ignore_patterns('xcuserdata'))
    if resume:
        path=src/'RemotePhone.swift'
        code=path.read_text()
        assert '解锁远程通信' not in code and 'authorize(' not in code and 'LAContext' not in code
        header=code.split('struct RemoteScreen: View',1)[1].split('Divider()',1)[0]
        assert 'PhoneSite.' not in header and '.com' not in header, 'Do not put hostnames in the app bar'
        assert 'TATA SIM' in header and 'native-notifications' in header and 'connection-switch' in header
        code=code.replace('https://sim.example.invalid/phone/','https://localhost:'+str(server_port)+'/phone/')
        code=code.replace('"sim.example.invalid"','"localhost"').replace('"your-team.cloudflareaccess.com"','"identity.invalid"')
        code=code.replace('port==443','port=='+str(server_port))
        assert 'example.invalid' not in code
        path.write_text(code)
    else:
        shutil.copyfile(ROOT/'tools/TestNativePhone.swift',src/'TATASIM.swift')
    path=src/'PhoneTransport.swift'
    code=path.read_text().replace('"sim.example.invalid"','"localhost"')
    code=code.replace('origin="https://"+host','origin="https://"+host+":'+str(server_port)+'"')
    code=code.replace('"wss://"+host+"/phone/','"wss://"+host+":'+str(server_port)+'/phone/')
    assert 'example.invalid' not in code
    path.write_text(code)
    path=src/'NativeLine.swift'
    path.write_text(path.read_text().replace('u.port==443','u.port=='+str(server_port)))
    # The iOS keychain needs an application identifier even in a local simulator.
    # Provide a synthetic access group restricted to this ephemeral app, ad hoc signing only.
    import plistlib
    access='LOCALTEST1.'+BUNDLE
    (src/'TATASIM.entitlements').write_bytes(plistlib.dumps({
        'application-identifier':access,'keychain-access-groups':[access]}))
    # No development or distribution profile is requested.
    command('xcodebuild','-quiet','-project',str(src/'TATASIM.xcodeproj'),'-scheme','TATASIM',
            '-configuration','Debug','-derivedDataPath',str(d/'dd'),
            '-destination','generic/platform=iOS Simulator','CODE_SIGNING_ALLOWED=YES',
            'CODE_SIGN_IDENTITY=-','CODE_SIGNING_REQUIRED=YES','COMPILER_INDEX_STORE_ENABLE=NO','build',limit=200)
    return d/'dd/Build/Products/Debug-iphonesimulator/TATASIM.app'

async def verify_resume(phone,requests):
    dialer='--dialer' in sys.argv[1:]
    async def wait_until(pred):
        for _ in range(150):
            if pred():return
            await asyncio.sleep(.2)
        raise AssertionError('No visible, paired view: '+str(requests[-12:]))
    def start():
        if dialer:os.environ['SIMCTL_CHILD_TATA_CHECK_PHONE']='1'
        try:
            sim('launch',phone,BUNDLE,'-AppleLanguages','(zh-Hans)','-AppleLocale','zh_CN',
                '-remotePhone','YES','-notificationOffer','YES')
        finally:
            if dialer:os.environ.pop('SIMCTL_CHILD_TATA_CHECK_PHONE',None)
    async def visible(label):
        if dialer and label!='return':
            receipt=Path(sim('get_app_container',phone,BUNDLE,'data'))/'Library/Caches/tata-layout-9.txt'
            await wait_until(receipt.exists)
            if receipt.read_text()!='ready' and os.getenv('UI_OUT'):
                sim('io',phone,'screenshot',str(Path(os.environ['UI_OUT'])/'failed-layout.png'))
            assert receipt.read_text()=='ready','Phone layout check failed at '+receipt.read_text()
            receipt.unlink()
            print('PASS dialer and SMS layout',label,flush=True)
        if os.getenv('UI_OUT'):
            sim('ui',phone,'appearance','dark' if label=='return' else 'light')
        await asyncio.sleep(1.2)
        if os.getenv('UI_OUT'):
            dest=Path(os.environ['UI_OUT'])/('remote-'+label+'.png')
            sim('io',phone,'screenshot',str(dest))
        print('PASS remote',label,flush=True)
    status='/phone/api/v1/push/status'
    version='/phone/api/v1/mobile/version'
    start()
    await wait_until(lambda:status in requests and version in requests)
    await visible('start')
    visits=requests.count('/phone/')
    sim('launch',phone,'com.apple.Preferences')
    await asyncio.sleep(2)
    last=requests.count(status)
    start()
    await wait_until(lambda:requests.count(status)>last)
    await visible('return')
    assert requests.count('/phone/')==visits,'WebView reloaded on foreground entry'
    sim('terminate',phone,BUNDLE)
    last=requests.count(status)
    start()
    await wait_until(lambda:requests.count(status)>last and requests.count('/phone/')>visits)
    await visible('restart')
    assert requests.count('/api/v1/auth/pair')==1,'Repeated pairing'
    assert not any(p.endswith(('push/bind','dial','send','/read')) for p in requests)
    print('DONE one pairing, no WebView reset and no user interaction',flush=True)

async def test(d,sock,phone,resume=False):
    import cloud
    port=sock.getsockname()[1]
    setup_keys(d)
    gw.recover()
    gw.calls.available=True
    with gw.tx():
        gw.setpolicy(True,None)
        if resume:
            import time
            now=time.time()
            for i,(name,peer,body) in enumerate([
                ('林楠','+14155550129','我快到啦，你想喝什么？'),
                ('中国联通','10010','【中国联通】您的登录验证码为 583291，5 分钟内有效。请勿将验证码告诉他人。'),
                ('陈小雨','+8613900000011','照片我都整理好了，晚上回去发给你。'),
                ('周远','+14155550123','周六去海边吗？听说这个周末天气很好。'),
                ('李想','+14155550124','没问题，到的时候给你打电话。'),
                ('Studio','+14155550133','Your appointment has been confirmed for Saturday at 3:00 PM.'),
                ('林悦','+8613900000022','晚上一起吃饭吗？'),
                ('小许','+14155550141','我已经到车站了。')]):
                gw.save('contact',dict(id=gw.digest('contact'+peer),name=name,peer=peer,blocked=False))
                gw.save('sms',dict(peer=peer,content=body,created=now-i*817,direction='in',status='received',
                                   read=i not in (0,1,3),code='583291' if i==1 else None))
    app=site()
    app.device_entry=True
    app.access.host='localhost:'+str(port)
    app.access.origin='https://'+app.access.host
    app.headers['content-security-policy']=app.headers['content-security-policy'].replace('phone.example.test',app.access.host)
    requests=[]
    async def fixture(scope,receive,send):
        path=scope['path']
        requests.append(path)
        if path=='/fixture' or (resume and path=='/phone/' and not dict(scope['headers']).get(b'cookie')):
            page=HTMLResponse("""<!doctype html><title>Fixture</title><script>
            fetch('/api/v1/auth/pair',{method:'POST',headers:{'Content-Type':'application/json'},
                  body:JSON.stringify({confirmed:true})}).then(r=>{if(r.ok)location.replace('/phone/')})
            </script>""")
            return await page(scope,receive,send)
        if scope['path']=='/api/v1/auth/pair':
            scope['headers'].append((GATE.encode(),identity().encode()))
        if scope['path'].endswith('push/bind') and scope['method']=='POST':
            with gw.tx():
                if not gw.calls.call:
                    gw.save('contact',dict(id=gw.digest('contact4155550123'),name='林楠',peer='4155550123',blocked=False))
                    gw.calls.begin('+14155550123',True)
        if scope['path'].endswith('media/stream'):
            print('Native web socket Origin match:',
                  dict(scope['headers']).get(b'origin')==app.access.origin.encode(),flush=True)
        return await app(scope,receive,send)
    config=uvicorn.Config(fixture,ssl_certfile=str(d/'local.crt'),ssl_keyfile=str(d/'local.key'),
                          lifespan='off',proxy_headers=False,log_level='error',access_log=False,
                          ws_per_message_deflate=False,timeout_graceful_shutdown=1)
    listener=cloud.SocketServer(config)
    serving=asyncio.create_task(listener.serve(sockets=[sock]))
    try:
        built=await asyncio.to_thread(prepare,d,port,resume)
        await asyncio.to_thread(sim,'bootstatus',phone)
        sim('keychain',phone,'add-root-cert',str(d/'ca.cer'))
        print('Simulator ready',flush=True)
        sim('install',phone,str(built))
        if resume:
            await verify_resume(phone,requests)
            return
        sim('launch',phone,BUNDLE,'-AppleLanguages','(zh-Hans)','-AppleLocale','zh_CN')
        data=Path(sim('get_app_container',phone,BUNDLE,'data'))
        report=data/'Documents/qa.txt'
        for _ in range(200):
            await asyncio.sleep(.2)
            status=report.read_text() if report.exists() else ''
            if 'FAIL' in status or 'DONE' in status:break
        print(status or 'No response from fixture',flush=True)
        if os.getenv('UI_OUT'):
            dest=Path(os.environ['UI_OUT'])
            for theme in ('light','dark'):
                sim('ui',phone,'appearance',theme)
                await asyncio.sleep(.8)
                sim('io',phone,'screenshot',str(dest/('native-alerts-'+theme+'.png')))
        assert 'DONE' in status and 'FAIL' not in status,status[:220]
    finally:
        listener.should_exit=True
        await serving

def run():
    assert sys.platform=='darwin' and __debug__
    phone=sim('create','TATA SIM isolated TLS test','com.apple.CoreSimulator.SimDeviceType.iPhone-17-Pro-Max',
              'com.apple.CoreSimulator.SimRuntime.iOS-27-2')
    assert len(phone)==36
    try:
        sim('boot',phone)
        with tempfile.TemporaryDirectory() as tmp,closing(socket.socket()) as sock:
            sock.bind(('127.0.0.1',0))
            sock.listen(12)
            asyncio.run(test(Path(tmp),sock,phone,'--resume' in sys.argv[1:]))
    except subprocess.CalledProcessError as err:
        print(err.output[-2000:])
        raise
    finally:
        try:sim('shutdown',phone)
        finally:sim('delete',phone)
if __name__=='__main__':run()
