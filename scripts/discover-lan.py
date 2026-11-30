#!/usr/bin/env python3
"""Populate a private IP->MAC snapshot on the host's directly attached camera LAN."""
import argparse,concurrent.futures,ipaddress,json,os,socket,subprocess,time
from pathlib import Path

def snapshot(subnet):
    network=ipaddress.ip_network(subnet+'.0/24',strict=True)
    if not network.is_private:raise ValueError('Chỉ dò mạng IPv4 riêng /24.')
    route=json.loads(subprocess.check_output(['ip','-j','route','get',str(network.network_address+1)],text=True))
    if not route or route[0].get('gateway'):return {'at':int(time.time()),'neighbors':{},'status':'Mạng có router/VPN: không học được MAC qua lớp định tuyến.'}
    def probe(ip):
        try:
            with socket.create_connection((str(ip),554),timeout=.25):return str(ip)
        except OSError:return None
    with concurrent.futures.ThreadPoolExecutor(max_workers=32) as pool:
        reachable=set(filter(None,pool.map(probe,network.hosts())))
    neighbors={}
    for row in json.loads(subprocess.check_output(['ip','-j','neigh','show'],text=True)):
        try:address=ipaddress.ip_address(row.get('dst',''))
        except ValueError:continue
        if str(address) in reachable and address in network and row.get('lladdr') and not set(row.get('state',[]))&{'FAILED','INCOMPLETE'}:neighbors[str(address)]=row['lladdr'].lower()
    return {'at':int(time.time()),'neighbors':neighbors,'verified_rtsp':True}
if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--subnet',default='192.168.88');args=p.parse_args();os.umask(0o077)
    dest=Path('/opt/camerahome-data/lan-neighbors.json');value=snapshot(args.subnet);temp=dest.with_suffix('.new');temp.write_text(json.dumps(value));temp.chmod(0o600);temp.replace(dest)
