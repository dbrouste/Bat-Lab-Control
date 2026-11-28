"""Export only pinned Python package blobs; no dataset or global tree inventory."""
import hashlib
from pathlib import Path
import subprocess

from scripts.p45a_v4_reference_benchmark import source_pin,DETECTOR_SHA,GEOMETRY_SHA,canonical,require


def export(processing,geometry,destination):
    destination=Path(destination)
    require(not destination.exists(),'frozen code destination already exists')
    destination.mkdir(parents=True)
    index=dict(schema_version=1,detector_sha=DETECTOR_SHA,geometry_sha=GEOMETRY_SHA,files={})
    for label,root,pin,prefixes in (
        ('processing',Path(processing),DETECTOR_SHA,('bat_analysis','benchmark')),
        ('geometry',Path(geometry),GEOMETRY_SHA,('chirp_geometry','chirp_geometry.py'))):
        source_pin(root,pin)
        names=subprocess.check_output(['git','-C',str(root),'ls-tree','-r','--name-only','-z',pin,'--',*prefixes],timeout=30)
        count=0
        for raw in names.split(b'\0'):
            if not raw:continue
            name=raw.decode('utf-8')
            if not name.endswith('.py'):continue
            require(name.split('/')[0] in prefixes and all(p not in ('','..','.') for p in name.split('/'))
                    and '\\' not in name and ':' not in name,'unexpected scientific code path')
            content=subprocess.check_output(['git','-C',str(root),'show',pin+':'+name],timeout=30)
            require(len(content)<=4*1024*1024,'scientific module too large')
            path=destination/label/name
            path.parent.mkdir(parents=True,exist_ok=True)
            path.write_bytes(content)
            index['files'][label+'/'+name]=hashlib.sha256(content).hexdigest()
            count+=1
        require(count>0,'pinned Python source package absent')
        source_pin(root,pin)
    raw=(canonical(index)+'\n').encode()
    path=destination/'source-index.json';path.write_bytes(raw)
    return dict(root=destination,index=path,index_sha256=hashlib.sha256(raw).hexdigest())
