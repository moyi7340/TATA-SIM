"""Create an untracked deployment tree. Never change the release tree."""
import argparse, ipaddress, re, shutil
from pathlib import Path

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('dest',type=Path)
    p.add_argument('--ip',type=ipaddress.IPv4Address)
    p.add_argument('--pin')
    p.add_argument('--host')
    p.add_argument('--team')
    p.add_argument('--bundle')
    a=p.parse_args()
    root=Path(__file__).resolve().parents[1]
    dest=a.dest.resolve()
    if dest.is_relative_to(root) or dest.exists():p.error('Choose a NEW directory outside this project')
    subs={}
    if a.ip or a.pin:
        if not a.ip or not re.fullmatch('[a-fA-F0-9]{64}',a.pin or ''):p.error('Provide both --ip and --pin (64 hex digits)')
        subs.update({'192.0.2.10':str(a.ip),'REPLACE_CERT_SHA256':a.pin.lower()})
    if a.host or a.team:
        label=r'[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?'
        if not re.fullmatch(label+r'(?:\.'+label+r'){2,}',a.host or '') or not re.fullmatch(label,a.team or ''):p.error('Use a dedicated subdomain and Access team slug')
        subs.update({'sim.example.invalid':a.host,'your-team.cloudflareaccess.com':a.team+'.cloudflareaccess.com'})
    if a.bundle:
        if not re.fullmatch(r'[a-zA-Z0-9-]+(?:\.[a-zA-Z0-9-]+){2,}',a.bundle):p.error('Invalid bundle identifier')
        subs['com.example.tatasim']=a.bundle
    if not subs:p.error('No replacements specified')
    dest.mkdir(mode=0o700)
    for d in ('ios','mac','deploy','server','tools'):
        shutil.copytree(root/d,dest/d,ignore=shutil.ignore_patterns('.*','__pycache__','*.pyc','*data','*.env','*.db*','*.key','*.p8','*.enc','xcuserdata','*.app','*.log','*.token','cloud.json','phones.json'))
    for path in dest.rglob('*'):
        if not path.is_file() or path.suffix=='.png' or path.name=='configure_copy.py':continue
        s=path.read_text()
        for k,v in subs.items():s=s.replace(k,v)
        path.write_text(s)
    (dest/'.gitignore').write_text('*\n')
    print('Private deployment copy created. Do not publish this directory.')
if __name__=='__main__':main()
