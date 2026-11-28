"""Deterministic scientific process with exact calibration file read permissions."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys

from ai_quota.provider import executable
from scripts.p4_source_worker import SourceWorker, safe_environment, IsolationUnavailable
from scripts.p45b_scope import scoped_path


class ScientificWorker(SourceWorker):
    """No model, credential copy, broad dataset permission, or network access."""
    def __init__(self, repo, directory, *, bundle_path=None, bundle=None, dataset=None,
                 processing=None, geometry=None):
        if os.name != 'nt':
            raise IsolationUnavailable('native Windows scientific isolation required')
        self.repo, self.directory = Path(repo).resolve(), Path(directory).resolve()
        self.cli = executable()
        self.home = self.directory/'sandbox-home'
        self.temp = self.directory/'science-temp'
        self.output = self.directory/'output'
        for path in (self.home,self.temp,self.output): path.mkdir(parents=True,exist_ok=False)
        self.env = safe_environment(self.home,self.temp)
        self.env['MPLCONFIGDIR']=str(self.temp/'matplotlib')
        self.reads = []
        if bundle is not None:
            self.reads.append(Path(bundle_path))
            self.reads.extend((Path(processing),Path(geometry)))
            if bundle.get('frozen_source_index'):
                self.reads.append(Path(bundle['frozen_source_index']))
            for source in bundle['sources'].values():
                row=source['record']
                self.reads.extend(scoped_path(dataset,row[k],annotation=k=='annotation') for k in ('wav','annotation'))
        self.verified=False

    def configure(self, *, review=True):
        rules={':root':'deny',':minimal':'read',':tmpdir':'deny',':slash_tmp':'deny',
            str(self.repo):'read',str(self.home):'deny',str(self.temp):'deny',str(self.output):'deny',
            str(Path(sys.base_prefix)):'read',str(Path(sys.prefix)):'read',
            str(self.repo/'.codex'):'deny',str(self.repo/'.agents'):'deny'}
        for path in self.reads: rules[str(path)]='read'
        lines=['approval_policy = "never"','default_permissions = "p45b-science"','web_search = "disabled"',
            '[windows]','sandbox = "mxc"','[features]','apps = false','plugins = false',
            '[permissions.p45b-science.filesystem]']
        lines.extend(json.dumps(k)+' = '+json.dumps(v) for k,v in rules.items())
        lines.extend(['[permissions.p45b-science.network]','enabled = false'])
        (self.home/'config.toml').write_text('\n'.join(lines)+'\n',encoding='utf-8')

    def command(self, args, *, timeout=120):
        # Reuse bounded execution while selecting this distinct non-model profile.
        import subprocess
        from scripts.p4_source_worker import WorkerCommandFailed
        result=subprocess.run([self.cli,'sandbox','-P','p45b-science','-C',str(self.directory),'--',*map(str,args)],
            cwd=self.directory,env=self.env,capture_output=True,text=True,encoding='utf-8',errors='replace',timeout=timeout)
        self.last_output=result.stdout
        self.last_error=result.stderr
        if result.returncode:
            (self.output/'execution-stdout.log').write_text(result.stdout,encoding='utf-8')
            (self.output/'execution-stderr.log').write_text(result.stderr,encoding='utf-8')
            raise WorkerCommandFailed('restricted scientific process refused (exit %d); local diagnostic logs preserved'%result.returncode)
        return result.stdout

    def close(self):
        pass  # No auth credential was copied; preserve bounded diagnostic evidence.

    def bootstrap(self,processing,geometry,source_index,index_sha,expected_packages=None):
        program="""import sys
sys.path.insert(0,sys.argv[1])
from scripts.p45b_io import load_runtime
from pathlib import Path
detector,bench=load_runtime(Path(sys.argv[2]),Path(sys.argv[3]),source_index=Path(sys.argv[4]),expected=sys.argv[5])
import numpy,scipy,soundfile,json,importlib.metadata,tempfile,os
cache=tempfile.mkdtemp(prefix='p45b-matplotlib-')
os.environ['MPLCONFIGDIR']=cache
import matplotlib
expected=json.loads(sys.argv[7])
if expected and {n:importlib.metadata.version(n) for n in ('numpy','scipy','soundfile')}!=expected:
    raise ValueError('scientific library environment differs from reference')
sr=384000
rng=numpy.random.default_rng(45002)
y=rng.normal(0,1e-4,int(sr*.2))
length=int(sr*.008)
t=numpy.arange(length)/sr
signal=.6*numpy.hanning(length)*numpy.sin(2*numpy.pi*(100000*t+(50000-100000)*t*t/(2*.008)))
y[int(sr*.08):int(sr*.08)+length]+=signal
candidates=detector.detect_candidates_snr_blobs(y,sr,slope_filter_mode='adaptive_v4')
if not candidates:raise ValueError('frozen runtime failed fictional chirp acceptance')
from scripts.p45b_diagnostic import extract_record
source=dict(record=dict(record_id='fictional-bootstrap',coverage='exhaustive_no_chirp',session_id='fictional',duration_s=len(y)/sr),expected_events=len(candidates),pairs=[])
events=extract_record(y,sr,source,detector,bench,[])
if not any(e['pipeline_stage']=='final_track' for e in events):raise ValueError('frozen tracker failed fictional chirp acceptance')
matplotlib.use('Agg')
from matplotlib import pyplot as plt
fig,ax=plt.subplots();ax.plot([0,1],[0,1]);fig.savefig(Path(cache)/'fictional-bootstrap.svg');plt.close(fig)
print('P45B_RUNTIME_BOOTSTRAP: PASS; source, dependencies, fictional chirp and figure only')
"""
        return self.command([sys.executable,'-I','-X','utf8','-B','-c',program,str(self.repo),str(processing),
            str(geometry),str(source_index),index_sha,str(self.temp/'fictional-bootstrap.svg'),json.dumps(expected_packages or {})],timeout=120)

    def generate(self,*args,**kwargs):
        raise IsolationUnavailable('scientific worker cannot start a model')
