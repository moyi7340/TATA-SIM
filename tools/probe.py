"""只读探测。请先停止所有使用该端口的服务。"""
import sys,serial,time,hashlib,re
from serial.tools.list_ports import comports
if len(sys.argv)==1:
    for p in comports(): print(p.device,p.description)
    sys.exit()
with serial.Serial(sys.argv[1],115200,timeout=.4,exclusive=True) as dev:
    for cmd in ['AT','AT+CGMM','AT+CGMR','AT+CPIN?','AT+CSQ','AT+CEREG?','AT+CICCID']:
        dev.write((cmd+'\r').encode())
        end=time.monotonic()+5
        while time.monotonic()<end:
            line=dev.readline().decode(errors='ignore').strip()
            if line in ['OK','ERROR']:
                if line=='ERROR':print(cmd,'不支持或失败')
                break
            if cmd=='AT+CICCID':
                match=re.search(r'[0-9]{18,22}',line)
                if match:print('SIM_HASH='+hashlib.sha256(match[0].encode()).hexdigest())
            elif line and not line.startswith(('+CMT','+CLIP','RING')): print(cmd,line)
