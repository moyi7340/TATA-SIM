"""Read-only iPhone notification status. No SMS, numbers, full IDs or credentials."""
from contextlib import closing
from datetime import datetime
from pathlib import Path
import re
import sqlite3
from zoneinfo import ZoneInfo

TOWN = ZoneInfo('UTC')
DB = Path('/var/lib/tatasim/gateway.db')
RESULT = {
    'accepted':'Apple 已受理',
    'expired':'令牌失效，请重新登记',
    'BadDeviceToken':'请重新登记',
    'DeviceTokenNotForTopic':'请核对 App 和推送环境',
    'ExpiredProviderToken':'请检查推送密钥与网关时间',
    'InvalidProviderToken':'请检查推送密钥',
    'TopicDisallowed':'请检查推送范围',
    'network':'连接 Apple 失败',
    'TooManyRequests':'稍后再试',
}

def local(stamp):
    return datetime.fromtimestamp(stamp,TOWN).strftime('%Y-%m-%d %H:%M:%S')

def report(file=DB):
    with closing(sqlite3.connect(file.resolve().as_uri()+'?mode=ro',uri=True,timeout=2)) as db:
        db.execute('PRAGMA query_only = ON')
        db.execute('BEGIN')
        # Only collect public display IDs and boolean channel flags. In particular, the
        # device table's encrypted token bundle cannot be decrypted by this utility.
        devices=db.execute("""
          SELECT substr(p.id,1,8), p.created, d.alert IS NOT NULL, d.voip IS NOT NULL,
                 a.result, a.stamp, v.result, v.stamp
          FROM phone_devices p JOIN clients c ON p.id=c.id
          LEFT JOIN push_devices d ON d.client=p.id
          LEFT JOIN push_result a ON a.client=p.id AND a.channel='alert'
          LEFT JOIN push_result v ON v.client=p.id AND v.channel='voip'
          WHERE p.device='iPhone App'
          ORDER BY p.created
        """).fetchall()
    lines=[f'已配对的 iPhone App 共 {len(devices)} 台（UTC）']
    for short,created,sms,voip,sa,st,va,vt in devices:
        label=short if re.fullmatch('[a-f0-9]{8}',short or '') else '未知设备'
        lines.append(f'\n设备 {label}  ·  配对于 {local(created)}')
        for name,enabled,state,stamp in [('短信与未接提醒',sms,sa,st),('系统来电',voip,va,vt)]:
            status='已登记' if enabled else '未登记'
            if state and stamp:
                status+='  ·  '+local(stamp)+'  '+RESULT.get(state,'上次推送未确认，请在 App 检查')
            elif enabled:
                status+='  ·  暂无推送结果'
            lines.append('  '+name+'  '+status)
    lines.append('\nApple 受理仅表示已接到推送请求。手机是否响铃、显示或接听，请在本机确认。')
    return '\n'.join(lines)

if __name__=='__main__':
    try:
        print(report())
    except (sqlite3.Error,OSError,ValueError,OverflowError,TypeError):
        raise SystemExit('暂时无法读取通知状态，请核对网关是否在线以及是否已安装通知版。')
