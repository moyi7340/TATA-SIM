import secrets
from gsm0338 import Codec

gsm = Codec()

def parts(text):
    try:
        gsm.encode(text)
        encode, limit, size, dcs = lambda c:gsm.encode(c)[0],160,153,0
    except (UnicodeError, ValueError):
        encode, limit, size, dcs = lambda c:c.encode("utf-16-be"),140,134,8
    if len(encode(text))<=limit:
        return dcs,[encode(text)]
    chunks=[b'']
    for c in text:
        raw=encode(c)
        if len(chunks[-1])+len(raw)>size:
            chunks.append(b'')
        chunks[-1]+=raw
    return dcs,chunks

def submit(number,text):
    dcs,chunks=parts(text)
    digits=number.lstrip('+')
    s=digits+'F'*(len(digits)%2)
    addr=bytes([len(digits),145 if number.startswith('+') else 129])+bytes.fromhex(''.join(b+a for a,b in zip(s[::2],s[1::2])))
    ref=secrets.randbelow(256)
    for i,data in enumerate(chunks,1):
        head=bytes([5,0,3,ref,len(chunks),i]) if len(chunks)>1 else b''
        length=len(data)+len(head)
        if not dcs:
            offset=1 if head else 0
            length+=offset
            packed=sum(v<<(7*j+offset) for j,v in enumerate(data))
            data=packed.to_bytes((7*len(data)+offset+7)//8,'little')
        yield (bytes([0,65 if head else 1,0])+addr+bytes([0,dcs,length])+head+data).hex().upper()

def septets(raw,start,count):
    n=int.from_bytes(raw,'little')
    return gsm.decode(bytes((n>>(7*i))&127 for i in range(start,count)))[0]

def deliver(hexstring):
    data=bytes.fromhex(hexstring)
    data=data[1+data[0]:]
    flags,n,typ=data[:3]
    if flags&3: raise ValueError("not DELIVER")
    length=(n+1)//2
    addr=data[3:3+length]
    sender=septets(addr,0,n*4//7) if typ&112==80 else ('+' if typ&112==16 else '')+''.join(f'{x:02x}'[::-1] for x in addr)[:n]
    tail=data[3+length:]
    dcs,stamp,udl,ud=tail[1],tail[2:9].hex(),tail[9],tail[10:]
    h=ud[0]+1 if flags&64 else 0
    ref,total,index=None,1,1
    p=1
    while p<h:
        kind,size=ud[p:p+2]
        if kind in (0,8):
            ref=ud[p+2:p+size].hex()
            total,index=ud[p+size:p+size+2]
        p+=size+2
    if h>len(ud) or not 1<=index<=total: raise ValueError()
    if dcs&12==8 and len(ud)>=udl:
        body=ud[h:udl].decode('utf-16-be')
    elif dcs&12==0 and len(ud)*8>=udl*7:
        body=septets(ud,(h*8+6)//7,udl)
    else: raise ValueError("unsupported DCS")
    return sender,body,stamp,ref,total,index
