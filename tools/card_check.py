"""One-shot, local check for the paired SIM. Never starts or ends a call."""
import fcntl
import grp
import hashlib
import hmac
import json
import os
from pathlib import Path
import pwd
import re
import shlex
import socket
import sqlite3
import subprocess
import time
from contextlib import closing


class Unavailable(Exception):
    pass


def settings():
    # Read a few fixed settings before dropping privileges. No shell evaluation.
    keys={'MODE','AT_PORT','PCM_PORT','SIM_HASH','DATA_DIR','TELEGRAM_CONFIG'}
    cfg={}
    with open('/etc/tatasim/gateway.env',encoding='utf-8') as f:
        for line in f:
            k,sep,v=line.partition('=')
            if sep and k in keys:
                parts=shlex.split(v,comments=True)
                if len(parts)==1:cfg[k]=parts[0]
    user=pwd.getpwnam('tatasim')
    os.setgroups([user.pw_gid,grp.getgrnam('dialout').gr_gid])
    os.setgid(user.pw_gid)
    os.setuid(user.pw_uid)
    if os.geteuid()==0 or cfg.get('MODE')!='serial' or not keys.issubset(cfg):
        raise Unavailable('没有找到这台网关的完整实机配置。')
    return cfg


def queues(dbfile):
    # Count only. Never open message bodies, telephone numbers or the database key.
    with closing(sqlite3.connect(dbfile.as_uri()+'?mode=ro',uri=True,timeout=2)) as db:
        db.execute('pragma query_only=on')
        db.execute('begin')
        sms=db.execute("select count(*) from queue where state in ('queued','sending')").fetchone()[0]
        tg=db.execute('select count(*) from forwarding').fetchone()[0]
        last=db.execute("select kind from events where kind like 'call.%' and kind!='call.policy.updated' order by seq desc limit 1").fetchone()
        return sms,tg,not last or last[0] in ('call.ended','call.blocked','call.missed')


def check_idle(dbfile):
    sms,tg,idle=queues(dbfile)
    if sms or tg:
        raise Unavailable(f'待发或正在发送的短信 {sms} 条，待转发 {tg} 条。请先等队列清空。')
    if not idle:
        raise Unavailable('网关还有未结束的通话记录。请先核对电话页。')
    with socket.socket(socket.AF_UNIX,socket.SOCK_STREAM) as channel:
        channel.settimeout(10)
        channel.connect('/run/tatasim-qmi.sock')
        channel.sendall(b'CHECK\n')
        with channel.makefile('rb') as stream:
            status=stream.readline(32)
    if status!=b'ready\n':
        raise Unavailable('通话中或模组正在处理其他请求。请稍后再检查。')


def read_at(port,cmd):
    if cmd not in ('AT+CLCC','AT+CPIN?','AT+CICCID','AT+CEREG?','AT+COPS?'):
        raise ValueError('unsupported query')
    port.write((cmd+'\r').encode('ascii'))
    rows=[]
    until=time.monotonic()+4
    while time.monotonic()<until:
        line=port.readline().strip()
        if line==b'OK':return rows
        if line.startswith((b'RING',b'+CRING:',b'+CCWA:',b'+CLIP:',b'+CLCC:')):
            raise Unavailable('检测到通话或来电提示。请先保留当前 SIM 卡。')
        if b'ERROR' in line:break
        if line.startswith(b'+'):rows.append(line)
    raise Unavailable('模组暂时无法完成检查。请稍后重试。')


def check_card(port,expected):
    read_at(port,'AT+CLCC')
    if b'+CPIN: READY' not in read_at(port,'AT+CPIN?'):
        raise Unavailable('SIM 尚未就绪。')
    iccid=re.search(rb'\b[0-9]{18,22}\b',b' '.join(read_at(port,'AT+CICCID')))
    if not iccid or not hmac.compare_digest(hashlib.sha256(iccid[0]).hexdigest(),expected):
        raise Unavailable('没有确认这是原来配对的 SIM 卡。请核对装卡情况。')
    reg=any(re.match(rb'\+CEREG:\s*\d+,\s*[15](?:,|$)',v) for v in read_at(port,'AT+CEREG?'))
    ops=b' '.join(read_at(port,'AT+COPS?')).lower()
    carrier=next((name for key,name in [(b'at&t','AT&T'),(b't-mobile','T-Mobile'),(b'verizon','Verizon')] if key in ops),'其他网络')
    read_at(port,'AT+CLCC')
    return carrier if reg else None


def fresh_voice(radio,now):
    checked=radio.get('checked')
    return (type(checked) in (int,float) and 0<=now-checked<=150
            and radio.get('lte') is True and radio.get('ims_pdp') is True
            and radio.get('ims_registration')=='registered'
            and radio.get('ims_voice')=='available' and radio.get('lte_voice_domain')=='ims')


def inspect(cfg):
    import serial
    for unit in ('tatasim.service','tatasim-radio.timer','tatasim-qmi.socket'):
        if subprocess.run(['/usr/bin/systemctl','is-active','--quiet',unit],timeout=4).returncode:
            raise Unavailable('网关服务尚未就绪。刚开机时请等待两分钟后重试。')
    if not Path(cfg['TELEGRAM_CONFIG']).is_file():
        raise Unavailable('未找到 Telegram 转发配置。')
    dbfile=Path(cfg['DATA_DIR'])/'gateway.db'
    check_idle(dbfile)
    # Only the secondary AT interface. The SMS/voice worker owns interface 02.
    primary=Path(cfg['AT_PORT'])
    if primary.parent!=Path('/dev/serial/by-id') or not primary.name.endswith('-if02-port0'):
        raise Unavailable('当前模组不符合本机的串口配置。')
    secondary=primary.with_name(primary.name[:-len('-if02-port0')]+'-if03-port0')
    if not secondary.is_char_device() or secondary.samefile(primary):
        raise Unavailable('无法使用独立检测串口。')
    with open('/run/tatasim-radio.lock','rb') as lock:
        for _ in range(15):
            try:
                fcntl.flock(lock,fcntl.LOCK_SH|fcntl.LOCK_NB)
                break
            except BlockingIOError:time.sleep(.15)
        else:raise Unavailable('无线检测正在运行，请稍后重试。')
        with serial.Serial(str(secondary),115200,exclusive=True,timeout=.2,write_timeout=2) as port:
            carrier=check_card(port,cfg['SIM_HASH'])
    check_idle(dbfile)
    print('✓ 已确认原来的 SIM 卡，当前无通话。')
    print('✓ 短信发送和 Telegram 转发队列为空。')
    if not carrier or not Path(cfg['PCM_PORT']).is_char_device():
        raise Unavailable('蜂窝网络或 USB 音频端口未就绪。')
    if not fresh_voice(json.loads(Path('/run/tatasim-radio.json').read_text()),time.time()):
        raise Unavailable('VoLTE 未就绪或检测已过期。刚开机时请等待两分钟后重试。')
    print(f'✓ 当前为 {carrier}，VoLTE 就绪，USB 音频端口存在。')
    print('此结果仅代表当前状态，无法确认真实来电能否接通。')
    print('检查没有关机。请勿带电拔卡。换卡前先正常关机并断开模组供电。')


def main():
    try:inspect(settings())
    except Unavailable as e:
        print('暂不换卡。'+str(e))
        return 1
    except Exception:
        print('检查未完成，请先保留当前 SIM 卡。确认树莓派和模组在线后重试。')
        return 1
    return 0


if __name__=='__main__':
    raise SystemExit(main())
