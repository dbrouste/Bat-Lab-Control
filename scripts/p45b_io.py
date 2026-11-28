"""Leaf verification inside MXC; ancestry was checked by the trusted launcher.

Do not grant root or dataset-directory read permission to work around denied
ancestor metadata. The native kernel confines paths; this reader additionally
checks an exact file/hash allowlist and immutable leaf identities.
"""
import hashlib
import importlib
import importlib.abc
import importlib.machinery
from pathlib import Path
import os
import stat
import subprocess
import sys

from scripts import p45a_v4_reference_benchmark as prior
from scripts.p45b_scope import scoped_path


def read_leaf(path,expected,limit):
    prior.fingerprint(expected)
    path=Path(path)
    prior.require(path.is_absolute() and not any(p.casefold() in ('p3','validation','test','holdout','heldout') for p in path.parts),
                  'embargoed/relative sealed path')
    before=path.lstat()
    prior.require(stat.S_ISREG(before.st_mode) and before.st_nlink==1
        and not (getattr(before,'st_file_attributes',0)&getattr(stat,'FILE_ATTRIBUTE_REPARSE_POINT',1024))
        and before.st_size<=limit,'bounded regular sealed file required')
    with path.open('rb') as handle:raw=handle.read(limit+1)
    after=path.lstat()
    prior.require((before.st_dev,before.st_ino,before.st_size,before.st_mtime_ns)==
                  (after.st_dev,after.st_ino,after.st_size,after.st_mtime_ns)
                  and len(raw)<=limit and hashlib.sha256(raw).hexdigest()==expected,'sealed input identity changed')
    return raw


class Reader:
    def __init__(self,bundle,dataset,processing,geometry):
        self.sources=[Path(processing),Path(geometry)]
        self.files={}
        for source in bundle['sources'].values():
            row=source['record']
            for kind in ('wav','annotation'):
                path=scoped_path(dataset,row[kind],annotation=kind=='annotation',confined=True)
                key=os.path.normcase(str(path))
                digest=row[kind+'_sha256']
                prior.require(key not in self.files or self.files[key]==digest,'inconsistent sealed file hash')
                self.files[key]=digest

    def read(self,path,expected,limit):
        prior.require(self.files.get(os.path.normcase(str(path)))==expected,'file outside sealed calibration allowlist')
        return read_leaf(path,expected,limit)


def verify_source_snapshot(source_index,expected):
    from scripts.p45b_scope import strict_json
    source_index=Path(source_index)
    index=strict_json(read_leaf(source_index,expected,prior.MAX_METADATA_BYTES))
    prior.require(index.get('schema_version')==1 and index.get('detector_sha')==prior.DETECTOR_SHA
                  and index.get('geometry_sha')==prior.GEOMETRY_SHA,'frozen code identity mismatch')
    files={}
    for relative,digest in index['files'].items():
        parts=relative.split('/')
        prior.require(len(parts)>=2 and parts[0] in ('processing','geometry') and relative.endswith('.py')
            and all(p not in ('','..','.') for p in parts) and ':' not in relative and '\\' not in relative,
            'invalid sealed source module path')
        path=source_index.parent/relative
        read_leaf(path,digest,4*1024*1024)
        files[os.path.normcase(str(path))]=digest
    prior.require(files,'empty frozen code snapshot')
    return files


class SealedSourceFinder(importlib.abc.MetaPathFinder):
    def __init__(self,processing,geometry,files):
        self.roots={'bat_analysis':Path(processing),'benchmark':Path(processing),'chirp_geometry':Path(geometry)}
        self.files=files

    def find_spec(self,fullname,path=None,target=None):
        root=self.roots.get(fullname.split('.')[0])
        if root is None:return None
        spec=importlib.machinery.PathFinder.find_spec(fullname,path)
        prior.require(spec is not None and spec.origin is not None,'frozen scientific module absent')
        source=Path(spec.origin)
        prior.require(source.is_relative_to(root),'scientific module outside snapshot')
        expected=self.files.get(os.path.normcase(str(source)))
        prior.require(expected is not None,'unlisted scientific module')
        class Loader(importlib.machinery.SourceFileLoader):
            def get_code(self,fullname):
                return self.source_to_code(read_leaf(Path(self.path),expected,4*1024*1024),self.path)
        spec.loader=Loader(fullname,str(source))
        return spec


def load_runtime(processing,geometry,*,source_index,expected):
    prior.require(not any(n.split('.')[0] in ('bat_analysis','benchmark','chirp_geometry') for n in sys.modules),
                  'fresh scientific interpreter required')
    files=verify_source_snapshot(source_index,expected)
    sys.path[:0]=[str(processing),str(geometry)]
    sys.meta_path.insert(0,SealedSourceFinder(processing,geometry,files))
    detector=importlib.import_module('bat_analysis.detection')
    bench=importlib.import_module('benchmark.reassignment_detector_seeds')
    geom=importlib.import_module('chirp_geometry')
    for name,module in list(sys.modules.items()):
        root=processing if name.split('.')[0] in ('bat_analysis','benchmark') else geometry if name.split('.')[0]=='chirp_geometry' else None
        if root and getattr(module,'__file__',None):
            prior.require(Path(module.__file__).resolve().is_relative_to(root),'unpinned scientific import')
    prior.require(geom.PROTOCOL==prior.OPTIONS['geometry_mode'],'geometry protocol drift')
    return detector,bench
