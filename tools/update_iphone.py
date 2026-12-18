"""Update only explicitly enrolled phones on this Mac, without uninstalling."""
import argparse
import datetime
import hashlib
import json
from pathlib import Path
import plistlib
import subprocess

BUNDLE = 'com.example.tatasim'
VERSION, BUILD = '1.10.0', '9'
BASE = Path.home()/'Library/Application Support/TATA-SIM/iOS'/f'{VERSION}-{BUILD}'
APP = BASE/'TATASIM.app'



def run(*args):
    return subprocess.run(args, check=True, stdout=subprocess.PIPE,
                          stderr=subprocess.DEVNULL, timeout=110).stdout


def devices(*args, timeout=10):
    body = run('/usr/bin/xcrun', 'devicectl', *args, '--quiet', '--timeout',
               str(timeout), '--json-output', '-')
    return json.loads(body)['result']


def validate():
    # Both the signed app and the device allowlist stay outside the project archive.
    with (APP/'Info.plist').open('rb') as f:
        info = plistlib.load(f)
    expected = (BUNDLE, VERSION, BUILD)
    if (info['CFBundleIdentifier'], info['CFBundleShortVersionString'], info['CFBundleVersion']) != expected:
        raise ValueError('version')
    run('/usr/bin/codesign', '--verify', '--deep', '--strict', '-R',
        '=anchor apple generic and identifier "'+BUNDLE+'"', str(APP))
    profile = plistlib.loads(run('/usr/bin/security', 'cms', '-D', '-i', str(APP/'embedded.mobileprovision')))
    ent = profile['Entitlements']
    if (ent['aps-environment'] != 'development' or
            ent['application-identifier'] != profile['TeamIdentifier'][0]+'.'+BUNDLE):
        raise ValueError('profile')
    if profile['ExpirationDate'] <= datetime.datetime.now(datetime.timezone.utc).replace(tzinfo=None):
        raise SystemExit('本地开发签名已过期，请使用 Xcode 重新签名。')
    allowed = json.loads((BASE/'phones.json').read_text())
    if not isinstance(allowed,dict) or not allowed:
        raise ValueError('devices')
    return set(profile['ProvisionedDevices']), allowed


def current(udid):
    args = ('device', 'info', 'apps', '--device', udid, '--bundle-id', BUNDLE)
    try:
        rows = devices(*args)['apps']
    except subprocess.CalledProcessError:
        # Xcode can need a second connection when an idle paired phone wakes up.
        # Only retry the version query, never a possibly completed installation.
        rows = devices(*args, timeout=15)['apps']
    if len(rows) != 1 or rows[0]['bundleIdentifier'] != BUNDLE:
        return None
    return rows[0]['version'], str(rows[0]['bundleVersion'])


def update(apply):
    signed, allowed = validate()
    found = set()
    for item in devices('list', 'devices')['devices']:
        hardware = item.get('hardwareProperties', {})
        model = hardware.get('marketingName')
        udid = hardware.get('udid', '')
        if (model not in allowed or hardware.get('reality') != 'physical' or udid not in signed or
                hashlib.sha256(udid.encode()).hexdigest() != allowed[model]):
            continue
        found.add(model)
        status = item.get('connectionProperties', {})
        if status.get('pairingState') != 'paired' or status.get('tunnelState') == 'unavailable':
            print(model, '暂时离线')
            continue
        print(model, end='  ', flush=True)
        installing = False
        try:
            version = current(udid)
            if version == (VERSION, BUILD):
                print(f'已是第 {BUILD} 版')
            elif version != ('1.9.1','8') and version not in [('1.9.0', str(n)) for n in range(4,8)]:
                print('没有可覆盖的旧版，已跳过')
            elif not apply:
                print('可以更新')
            else:
                print('正在保留数据更新…', flush=True)
                installing = True
                devices('device', 'install', 'app', '--device', udid, str(APP), timeout=85)
                if current(udid) != (VERSION, BUILD):
                    raise ValueError('unconfirmed')
                print(model, f'已确认安装第 {BUILD} 版。请直接打开 TATA SIM。')
        except (OSError, subprocess.SubprocessError, ValueError, KeyError):
            message = '更新未确认' if installing else '暂时无法读取版本'
            print(message+'，请解锁手机，通过数据线重新连接 Mac 后重试。')
    for model in sorted(set(allowed)-found):
        print(model, '未连接')


if __name__=='__main__':
    flags = argparse.ArgumentParser()
    flags.add_argument('--install', action='store_true')
    try:
        update(flags.parse_args().install)
    except (OSError, ValueError, KeyError, subprocess.SubprocessError, plistlib.InvalidFileException):
        raise SystemExit('无法核对本机的安装包、签名或开发工具。请在原来的 Mac 上运行。')
