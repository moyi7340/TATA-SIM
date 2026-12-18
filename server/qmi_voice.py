"""One local connection per user-confirmed call. No AT redial or arbitrary QMI commands."""
import fcntl, os, re, select, socket, struct, subprocess, time
from contextlib import contextmanager

DEVICE='/dev/cdc-wdm0'
SOCKET='/run/tatasim-qmi.sock'

class Failure(Exception):
    pass

def tlv(tag,value):
    return struct.pack('<BH',tag,len(value))+value

def parse(data):
    result={}
    while data:
        if len(data)<3:raise Failure('short TLV')
        tag,n=struct.unpack_from('<BH',data)
        if n+3>len(data):raise Failure('short value')
        result[tag]=data[3:n+3]
        data=data[3+n:]
    return result

def cli(flag):
    return subprocess.check_output(['/usr/bin/qmicli','-d',DEVICE,'--device-open-qmi',
        '--voice-noop',flag],text=True,timeout=5,stderr=subprocess.DEVNULL,env={'LC_ALL':'C','PATH':'/usr/bin:/bin'})

@contextmanager
def channel():
    with open('/run/tatasim-radio.lock','a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        cid=int(re.search(r"CID:\s*'?([0-9]+)",cli('--client-no-release-cid'),re.I)[1])
        try:
            with open(DEVICE,'r+b',buffering=0) as dev:
                os.set_blocking(dev.fileno(),False)
                yield Voice(dev,cid)
        finally:
            cli('--client-cid='+str(cid))

class Voice:
    def __init__(self,dev,cid):
        self.dev=dev
        self.cid=cid
        self.seq=0
        self.call_id=None
        self.reasons={}
        self.pending=False

    def request(self,mid,body=b'',timeout=3):
        self.seq+=1
        packet=struct.pack('<BHBBBBHHH',1,len(body)+12,0,9,self.cid,0,self.seq,mid,len(body))+body
        if self.dev.write(packet)!=len(packet):raise Failure('write')
        end=time.monotonic()+timeout
        while time.monotonic()<end:
            if not select.select([self.dev],[],[],max(0,end-time.monotonic()))[0]:break
            d=self.dev.read(16384)
            if not d:raise Failure('device')
            if len(d)<13 or d[4:6]!=bytes([9,self.cid]):continue
            flag,seq,msg,n=struct.unpack_from('<BHHH',d,6)
            if n!=len(d)-13:continue
            if flag==4 and msg==0x2e:
                reasons=parse(d[13:]).get(20,b'')
                if reasons and len(reasons)==1+3*reasons[0]:
                    self.reasons.update(struct.iter_unpack('<BH',reasons[1:]))
                continue
            if (flag,seq,msg)!=(2,self.seq,mid):continue
            fields=parse(d[13:])
            if len(fields.get(2,b''))!=4:raise Failure('missing result')
            result,err=struct.unpack('<HH',fields[2])
            if result:
                why=fields.get(20,b'') if mid==32 else b''
                if mid==32:self.pending=False
                op={32:'dial auto',33:'hangup',47:'list'}.get(mid,'request')
                raise Failure('code %d'%err+(' end %d'%int.from_bytes(why,'little') if len(why)==2 else '')+' '+op)
            return fields
        raise Failure('timeout')

    def calls(self):
        records=self.request(0x2f).get(16,b'\0')
        if not records or len(records)!=1+7*records[0]:raise Failure('unknown call format')
        return {r[0]:r for r in struct.iter_unpack('7B',records[1:]) if r[1]!=9}

    def dial(self,num):
        if not re.fullmatch(rb'\+?[1-9][0-9]{6,14}|0[0-9]{7,14}',num):raise Failure('invalid number')
        if self.calls():raise Failure('busy')
        self.pending=True
        # VOICE v02 CALL_TYPE_VOICE lets the modem classify one call.
        body=tlv(1,num)+tlv(16,b'\x00')
        data=self.request(32,body,7)
        if len(data.get(16,b''))!=1:raise Failure('no call id')
        self.call_id=data[16][0]
        self.pending=False

    def state(self):
        row=self.calls().get(self.call_id)
        if self.call_id in self.reasons:raise Failure('end %d'%self.reasons[self.call_id])
        if row is None:return 'none'
        return {3:'connected',5:'alerting',8:'ending'}.get(row[1],'dialing')

    def close(self):
        if self.pending:
            for _ in range(3):
                out=[r[0] for r in self.calls().values() if r[3]==1 and r[2] in (0,2)]
                if len(out)==1:
                    self.call_id=out[0]
                    break
                time.sleep(.25)
        if self.call_id is None or self.call_id in self.reasons:return
        for _ in range(2):
            try:
                self.request(33,tlv(1,bytes([self.call_id])))
            except Failure:pass
            if self.call_id not in self.calls():return
        raise Failure('hangup unconfirmed')

def serve(conn):
    conn.settimeout(10)
    with conn.makefile('rb') as source:
        def read():
            line=source.readline(48)
            if not line.endswith(b'\n'):raise Failure('closed')
            return line[:-1]
        def reply(s):conn.sendall(s.encode('ascii')+b'\n')
        try:
            cmd=read()
            with channel() as v:
                if cmd==b'CHECK':
                    reply('busy' if v.calls() else 'ready')
                    return
                if not cmd.startswith(b'CALL '):raise Failure('invalid operation')
                try:
                    v.dial(cmd[5:])
                    reply('accepted')
                    deadline=time.monotonic()+3620
                    while time.monotonic()<deadline:
                        op=read()
                        if op==b'END':break
                        if op!=b'STATE':raise Failure('invalid operation')
                        reply(v.state())
                finally:
                    v.close()
                reply('closed')
        except Failure as e:reply('error '+str(e))
        except Exception:reply('error interface')

if __name__=='__main__':
    with socket.socket(fileno=0) as connection:
        try:serve(connection)
        except OSError:pass
