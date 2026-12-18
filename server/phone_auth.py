"""Per-device remote credentials for the Cloudflare phone. Never print a token."""
import hashlib
import json
import re
import secrets
import time

from cryptography.fernet import InvalidToken
import store

COOKIE='__Host-tata'
LEGACY_TTL=30*86400
BROWSER_DAYS=365
RENEW_AFTER=24*3600


def init():
    with store.tx():
        store.sql('create table if not exists phone_devices(id text primary key, created real, seen real, device text)')
        store.sql('create table if not exists phone_approvals(ticket text primary key, until_ts real)')
        store.sql('delete from phone_devices where not exists(select 1 from clients where clients.id=phone_devices.id)')
        store.sql('delete from phone_approvals where until_ts <= ?',time.time())


def device_name(user_agent):
    for pattern,label in [('TATA-iOS/', 'iPhone App'),('iPhone','iPhone'),('iPad','iPad'),('Android','Android'),
                          ('Macintosh','Mac'),('Windows','Windows'),('Linux','Linux')]:
        if pattern in user_agent:
            return label
    return '浏览器'


def fingerprint(*parts):
    return hashlib.sha256('\n'.join(parts).encode()).hexdigest()


class Devices:
    def __init__(self, access):
        self.access=access
        self.site=fingerprint('tata-device-v2',access.origin,access.issuer,access.aud,access.email)
        init()

    def identity(self, claims):
        return fingerprint(self.access.aud,claims['sub'],self.access.email)

    def open(self, request, claims=None):
        # Never accept a LAN bearer or a client-provided Access email. Credentials are
        # encrypted, hostname/account scoped and checked against the live client list.
        try:
            sealed=request.cookies[COOKIE].encode()
            data=json.loads(store.cipher.decrypt(sealed))
            if not re.fullmatch(r'[A-Za-z0-9_-]{43}',data['token']):
                return None
            if data.get('site')==self.site:
                if claims is not None and data.get('target')!=self.identity(claims):
                    return None
                if not re.fullmatch(r'[a-f0-9]{64}',data['target']):
                    return None
                if not isinstance(data['issued'],int) or data['issued']>time.time()+60:
                    return None
                return data
            # Import a still-valid v1.7 pairing only after the same signed Access
            # identity is verified. No v1.7 envelope works on the device-only route.
            if (claims and 'site' not in data and data['target']==self.identity(claims)
                    and data['expires']>time.time()):
                store.cipher.decrypt(sealed,ttl=LEGACY_TTL)
                return dict(site=self.site,target=data['target'],token=data['token'],issued=0)
        except (KeyError,TypeError,ValueError,InvalidToken,AttributeError):
            pass
        return None

    def save(self, response, session):
        # The server grants no fixed calendar expiry. Extend the browser's bounded
        # storage lifetime on return, without exposing a secret to page scripts.
        now=int(time.time())
        sealed=store.cipher.encrypt(json.dumps(dict(session,issued=now)).encode()).decode()
        response.set_cookie(COOKIE,sealed,secure=True,httponly=True,samesite='strict',
                            max_age=BROWSER_DAYS*86400,path='/')
        return response

    def create(self, claims, agent):
        # Each signed Access login can enroll just one device. Never store its JWT.
        ticket=claims['_ticket']
        now=time.time()
        if claims['exp']<=now:
            return None
        with store.tx():
            store.sql('delete from phone_approvals where until_ts<=?',now)
            if not store.sql('insert or ignore into phone_approvals values(?,?)',ticket,claims['exp']).rowcount:
                return None
            token=secrets.token_urlsafe(32)
            uid=store.uid()
            name=device_name(agent)
            store.sql('insert into clients values(?,?,?,null)',store.digest(token),uid,name+' · Cloudflare')
            store.sql('insert into phone_devices values(?,?,?,?)',uid,now,now,name)
        return dict(site=self.site,target=self.identity(claims),token=token,issued=int(now))

    def touch(self, uid, agent, claims=None):
        now=time.time()
        with store.tx():
            # An existing or migrated phone has already used this Access login.
            # A later revocation must not turn it into an unused enrollment.
            if claims is not None:
                store.sql('delete from phone_approvals where until_ts<=?',now)
                store.sql('insert or ignore into phone_approvals values(?,?)',
                          claims['_ticket'],claims['exp'])
            store.sql('insert or ignore into phone_devices values(?,?,?,?)',uid,now,now,device_name(agent))
            store.sql('update phone_devices set seen=? where id=? and seen<?',now,uid,now-3600)


def devices():
    with store.lock:
        rows=store.sql("""select clients.id,coalesce(phone_devices.device,'已配对的手机') device,
            phone_devices.created,phone_devices.seen from clients left join phone_devices
            on clients.id=phone_devices.id where clients.name like '% · Cloudflare'
            order by phone_devices.seen desc""").fetchall()
        return [dict(row) for row in rows]


def revoke_device(uid):
    if not re.fullmatch('[0-9a-f]{32}',uid):
        return False
    with store.tx():
        found=store.sql("delete from clients where id=? and name like '% · Cloudflare'",uid).rowcount
        store.sql('delete from phone_devices where id=?',uid)
        return found==1


def manage_devices():
    init()
    rows=devices()
    if not rows:
        print('没有已配对的远程设备。')
        return
    def stamp(when):
        return time.strftime('%Y-%m-%d %H:%M',time.localtime(when)) if when else '旧版配对'
    for i,row in enumerate(rows,1):
        print(f"{i}. {row['device']}  {row['id'][:8]}  配对 {stamp(row['created'])}  最近访问约 {stamp(row['seen'])}")
    answer=input('输入要解除配对的设备序号，直接回车退出。').strip()
    if not answer.isdecimal() or len(answer)>4 or not 1<=int(answer)<=len(rows):
        return
    target=rows[int(answer)-1]
    phrase=target['id'][:8]
    if input(f'将在下次请求时拒绝该设备。若确认，请输入 {phrase} 并回车。').strip()==phrase:
        print('已解除该设备的远程配对。' if revoke_device(target['id']) else '设备已解除配对。')


if __name__=='__main__':
    if store.mock:
        raise SystemExit('请使用树莓派上的管理命令。')
    manage_devices()
