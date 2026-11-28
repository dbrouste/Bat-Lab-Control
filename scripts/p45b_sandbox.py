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
        git = shutil.which('git')
        if not git: raise IsolationUnavailable('trusted Git executable unavailable')
        self.git_root = Path(git).resolve().parent.parent
        self.env['PATH'] += os.pathsep+str(Path(git).parent)
        self.env.update(GIT_CONFIG_COUNT='1',GIT_CONFIG_KEY_0='core.fsmonitor',GIT_CONFIG_VALUE_0='false')
        config=self.temp/'empty-gitconfig'
        config.write_text('',encoding='utf-8')
        self.env.update(GIT_CONFIG_GLOBAL=str(config),GIT_CONFIG_SYSTEM=str(config),GIT_CONFIG_NOSYSTEM='1',
                        GIT_TERMINAL_PROMPT='0',GCM_INTERACTIVE='Never')
        self.reads = []
        if bundle is not None:
            self.reads.append(Path(bundle_path))
            self.reads.extend((Path(processing),Path(geometry)))
            # A source worktree's .git pointer refers to metadata outside that
            # checkout. Grant Git metadata only, never its parent working tree.
            from scripts.p45a_v4_reference_benchmark import unredirected
            for source_root in (Path(processing),Path(geometry)):
                for option in ('--absolute-git-dir','--git-common-dir'):
                    location=subprocess.check_output([git,'-C',str(source_root),'rev-parse',option],
                        text=True,stderr=subprocess.DEVNULL,timeout=15).strip()
                    path=Path(location)
                    if not path.is_absolute():path=source_root/path
                    self.reads.append(unredirected(path).resolve())
            for source in bundle['sources'].values():
                row=source['record']
                self.reads.extend(scoped_path(dataset,row[k],annotation=k=='annotation') for k in ('wav','annotation'))
        self.verified=False

    def configure(self, *, review=True):
        rules={':root':'deny',':minimal':'read',':tmpdir':'deny',':slash_tmp':'deny',
            str(self.repo):'read',str(self.home):'deny',str(self.temp):'write',str(self.output):'write',
            str(Path(sys.base_prefix)):'read',str(Path(sys.prefix)):'read',str(self.git_root):'read',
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
        result=subprocess.run([self.cli,'sandbox','-P','p45b-science','-C',str(self.repo),'--',*map(str,args)],
            cwd=self.repo,env=self.env,capture_output=True,text=True,encoding='utf-8',timeout=timeout)
        self.last_output=result.stdout
        self.last_error=result.stderr
        if result.returncode: raise WorkerCommandFailed('restricted scientific process refused (exit %d)'%result.returncode)
        return result.stdout

    def close(self):
        pass  # No auth credential was copied; preserve bounded diagnostic evidence.

    def generate(self,*args,**kwargs):
        raise IsolationUnavailable('scientific worker cannot start a model')
