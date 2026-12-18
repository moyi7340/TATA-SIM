"""SIMCom PDC slot zero. Pair the selection mode and flexible mapping.
Reference: Qualcomm persistent_device_configuration_v01, GET_FEATURE
and SET_FEATURE. Requires exclusive access to the host QMI endpoint.
Use only with the saved configuration and the rollback wrapper on gateway.
"""
import os,re,subprocess,struct,time,select,secrets
dev='/dev/cdc-wdm0'
def cli(arg):
 return subprocess.check_output(['qmicli','-d',dev,'--device-open-qmi','--pdc-noop',arg],timeout=18,text=True)
def field(n,x):return struct.pack('<BHI',n,4,x)
def feature(mode=None):
 if mode not in (None,0,3):raise ValueError("unsupported mode")
 cid=int(re.search(r"CID:\s*'?([0-9]+)",cli('--client-no-release-cid'),re.I)[1])
 fd=None
 try:
  fd=os.open(dev,os.O_RDWR|os.O_NONBLOCK)
  token=secrets.randbelow(2**31)
  body=field(1,0)+field(16,token)
  mid=0x2d if mode is None else 0x2e
  if mode is not None:body+=field(17,mode)+struct.pack('<BHB',19,1,int(mode==3))
  packet=struct.pack('<BHBBBBHHH',1,len(body)+12,0,36,cid,0,1,mid,len(body))+body
  os.write(fd,packet)
  end=time.monotonic()+8
  while time.monotonic()<end:
   if not select.select([fd],[],[],1)[0]:continue
   data=os.read(fd,8192)
   if len(data)<13 or data[4:6]!=bytes([36,cid]) or int.from_bytes(data[9:11],'little')!=mid:continue
   fields={}
   offset=13
   while offset+3<=len(data):
    tag,n=struct.unpack_from('<BH',data,offset)
    offset+=3
    if n<=4:fields[tag]=int.from_bytes(data[offset:offset+n],'little')
    offset+=n
   if data[6]==2 and fields.get(2,0)!=0:raise RuntimeError('QMI response '+str(fields[2]>>16))
   if data[6]==4 and fields.get(16,token)==token:
    if fields.get(1)!=0:raise RuntimeError('feature error '+str(fields.get(1)))
    return fields
  raise TimeoutError()
 finally:
  if fd is not None:os.close(fd)
  cli('--client-cid='+str(cid))
if __name__=='__main__':
 import sys
 d=feature()
 print('Current SIM profile selection',d[17],flush=True)
 if len(sys.argv)>1:
  requested={'manual':0,'automatic':3}[sys.argv[1]]
  if d[17] not in (0,3):raise SystemExit('Unrecognized initial setting')
  if (d[17],d.get(19))!=(requested,int(requested==3)):
   feature(requested)
   check=feature()
   if (check[17],check.get(19))!=(requested,int(requested==3)):raise SystemExit('Readback mismatch')
  print('Verified selection',requested,flush=True)
