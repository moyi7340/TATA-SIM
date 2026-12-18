import serial,time,re,hashlib,os
from pdu import submit

class Rejected(Exception): pass

CLCC=re.compile(r'\+CLCC:\s*(\d+)\s*,\s*([01])\s*,\s*([0-6])\s*,\s*\d+\s*,\s*[01](?=\s*(?:,|$))(?:\s*,\s*"(\+?\d*)"\s*,\s*(\d+))?')

def ring_notice(line):
    # A caller ID can be delivered before RING, including during an SMS query.
    # A numeric +CLIP / +CCWA settings reply is not a call.
    return (line=='RING' or line.startswith('+CRING:') or
            bool(re.match(r'\+(?:CLIP|CCWA):\s*"',line)))

class Modem:
    def __init__(self,path):
        self.port=serial.Serial(path,115200,timeout=.15,write_timeout=3,exclusive=True)
        self.ring=False
        self.scan=True
        self.at('AT')
        self.at('ATE0')
        self.model=' '.join(self.at('AT+CGMM'))
        if '7600' not in self.model: raise ValueError('model')
        self.check_sim()
        self.at('AT+CMGF=0')
        self.at('AT+CPMS="ME","ME","ME"')
        self.at('AT+CNMI=2,1,0,0,0')

    def notice(self,line,listing=False):
        if ring_notice(line):
            self.ring=True
        elif line.startswith('+CMTI'):
            self.scan=True
        elif not listing and (row:=CLCC.match(line)):
            # An unsolicited call update is a hint to query the live list.
            # Never accept, reject, or create a call from a buffered row.
            if row[2]=='1' and row[3] in ('4','5'):
                self.ring=True
                print('Incoming call state indication',flush=True)
            elif row[2]=='1' and row[3]=='6':
                print('Incoming disconnect indication',flush=True)
        else:return False
        return True

    def notices(self):
        while self.port.in_waiting:
            self.notice(self.port.readline().decode(errors='replace').strip())

    def at(self,cmd,seconds=6,prompt=False):
        listing=cmd=='AT+CLCC'
        if listing:
            # Automatic +CLCC messages share the response format of the query.
            # Drain old indications before requesting a fresh snapshot.
            self.notices()
        self.port.write(cmd if isinstance(cmd,bytes) else (cmd+'\r').encode())
        end=time.monotonic()+seconds
        lines=[]
        while time.monotonic()<end:
            raw=self.port.read_until(b'>' if prompt else b'\n').decode(errors='replace')
            # A CMGS prompt can follow several complete indications in one read.
            for line in raw.splitlines():
                line=line.strip()
                if not line or self.notice(line,listing):continue
                if line=='OK' or (prompt and line.endswith('>')):return lines
                if 'ERROR' in line or (line in ('NO CARRIER','BUSY','NO ANSWER','NO DIALTONE') and isinstance(cmd,str) and cmd.startswith(('ATD','ATA'))):raise Rejected(line)
                lines.append(line)
        raise TimeoutError()

    def poll(self,receive):
        # Only Calls.tick may decide to answer or reject. A ring indication
        # by itself says nothing about call policy or the audio port.
        self.notices()
        if self.scan and not self.ring:
            self.scan=False
            try:
                for storage in ['SM','ME']:
                    self.at(f'AT+CPMS="{storage}","ME","ME"')
                    self.read_storage(receive)
            finally:
                self.at('AT+CPMS="ME","ME","ME"')

    def read_storage(self,receive):
            lines=self.at('AT+CMGL=4',30)
            for hdr,pdu in zip(lines,lines[1:]):
                match=re.match(r'\+CMGL: (\d+),[01],',hdr)
                if match and re.fullmatch('[A-Fa-f0-9]+',pdu) and receive(pdu):
                    self.at('AT+CMGD='+match[1])

    def check_sim(self):
        lines=self.at('AT+CICCID')
        iccid=re.search(r'[0-9]{18,22}',' '.join(lines))
        if not iccid or hashlib.sha256(iccid[0].encode()).hexdigest()!=os.environ['SIM_HASH']:
            raise ValueError('SIM mismatch')

    def network(self):
        try:
            reg=self.at('AT+CEREG?')[0].split(',')[1]
            operator=self.at('AT+COPS?')[0].split('"')[1]
            return dict(operator=operator,registration=reg)
        except (Rejected,IndexError):return dict(operator=None,registration=None)

    def signal(self):
        val=int(self.at('AT+CSQ')[0].split(':')[1].split(',')[0])
        return -113+2*val if val<=31 else None

    def send(self,number,text,save):
        self.check_sim()
        count=0
        for pdu in submit(number,text):
            try:
                self.at('AT+CMGS='+str(len(pdu)//2-1),10,True)
                lines=self.at(pdu.encode()+b'\x1a',75)
                save(next(x.split(':')[1].strip() for x in lines if x.startswith('+CMGS:')))
                count+=1
            except Rejected:
                return 'unknown' if count else 'failed'
        return 'submitted'
