import os,sqlite3,secrets,json,time,hashlib,threading,tempfile,sys
from pathlib import Path
from datetime import datetime,timezone
from cryptography.fernet import Fernet
from contextlib import contextmanager

os.umask(0o077)
if os.getenv('MODE','demo') not in ('serial','demo'): raise RuntimeError('MODE')
mock=os.getenv('MODE','demo')=='demo'
root=Path(os.getenv('DATA_DIR','demo-data' if mock else 'gateway-data')).resolve()
root.mkdir(parents=True,exist_ok=True)
path=root/'gateway.db'
key=Path(os.getenv('KEY_FILE',root/'local.key'))
if not key.exists():
    if path.exists() or not mock: raise RuntimeError('Missing KEY_FILE')
    key.write_bytes(Fernet.generate_key())
cipher=Fernet(key.read_bytes().strip())
lock=threading.RLock()
db=sqlite3.connect(path,check_same_thread=False)
db.row_factory=sqlite3.Row
if db.execute('pragma user_version').fetchone()[0]>1: raise RuntimeError('Newer database schema')
db.executescript('''
pragma journal_mode=WAL;
pragma synchronous=FULL;
create table if not exists objects(id text primary key,kind text,created real,value blob);
create index if not exists recent on objects(kind,created desc);
create table if not exists events(seq integer primary key autoincrement,id text,kind text,at text);
create table if not exists clients(token text primary key,id text,name text,push blob);
create table if not exists pairing(hash text,expires real);
create table if not exists forwarding(id text primary key,attempts integer default 0,due real default 0);
create table if not exists seen(hash text primary key);
create table if not exists requests(key text primary key,hash text,id text);
create table if not exists queue(id text primary key,state text,at real,cost integer);
create index if not exists jobs on queue(state,at);
pragma user_version=1;
''')

def now(t=None): return datetime.fromtimestamp(time.time() if t is None else t,timezone.utc).isoformat(timespec='seconds').replace('+00:00','Z')
def uid(): return secrets.token_hex(16)
def digest(s): return hashlib.sha256(s.encode()).hexdigest()
def pack(x): return cipher.encrypt(json.dumps(x).encode())
def unpack(x): return json.loads(cipher.decrypt(x))
def sql(q,*args): return db.execute(q,args)
@contextmanager
def tx():
    with lock,db:
        sql('begin immediate')
        yield

def get(id):
    row=sql('select value from objects where id=?',id).fetchone()
    return unpack(row[0]) if row else None
def items(kind,limit=500,before=1e12):
    return [unpack(r[0]) for r in sql('select value from objects where kind=? and created<? order by created desc limit ?',kind,before,limit)]
def save(kind,x,event=None):
    x.setdefault('id',uid())
    x.setdefault('created',time.time())
    x.setdefault('at',now(x['created']))
    x['kind']=kind
    sql('insert or replace into objects values(?,?,?,?)',x['id'],kind,x['created'],pack(x))
    sql('insert into events(id,kind,at) values(?,?,?)',x['id'],event or kind+'.updated',now())
    return x

def backup():
    b=root/'backups'
    b.mkdir(exist_ok=True)
    stamp=now()[:10]
    with lock,tempfile.TemporaryDirectory(dir=root) as d:
        f=Path(d)/'snapshot'
        out=sqlite3.connect(f)
        db.backup(out)
        if out.execute('pragma integrity_check').fetchone()[0]!='ok': raise ValueError()
        out.close()
        data=cipher.encrypt(f.read_bytes())
        for name,num in [('daily',7),('weekly',4)]:
            if name=='weekly' and datetime.now(timezone.utc).weekday()!=6: continue
            tmp=b/'temp'
            tmp.write_bytes(data)
            tmp.replace(b/(name+stamp+'.enc'))
            for old in sorted(b.glob(name+'*.enc'))[:-num]: old.unlink()
    return stamp

def restore(src,dst):
    with open(dst,'xb') as f: f.write(cipher.decrypt(Path(src).read_bytes()))
    test=sqlite3.connect(dst)
    if test.execute('pragma integrity_check').fetchone()[0]!='ok': raise ValueError()
    test.close()

if __name__=='__main__':
    if sys.argv[1]=='pair':
        with tx():
            code=secrets.token_urlsafe(12)
            sql('delete from pairing')
            sql('insert into pairing values(?,?)',digest(code),time.time()+300)
            print(code)
    elif sys.argv[1]=='backup': print(backup())
    elif sys.argv[1]=='restore': restore(*sys.argv[2:])
    elif sys.argv[1]=='revoke-all':
        with tx(): sql('delete from clients')
