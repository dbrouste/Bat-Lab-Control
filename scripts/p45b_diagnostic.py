"""One calibration-only descriptive extraction using unchanged pinned V4 APIs.

Does not call P4.5a execute/measure, tune a threshold, compare variants, or open
an unlisted recording. Partial positives contribute matched references only.
"""
import csv
import hashlib
import html
import io
import json
import math
from pathlib import Path
from statistics import median

from scripts.p45a_v4_reference_benchmark import (
    canonical, require, references, read_verified_bytes,
    MAX_AUDIO_BYTES, MAX_METADATA_BYTES, DETECTOR_SHA, GEOMETRY_SHA,
)
from scripts.p45b_io import load_runtime,verify_source_snapshot
from scripts.p45b_scope import scoped_path, strict_json, verify_files
from scripts.p45b_features import trajectory_features

ACOUSTIC_FIELDS = ('peak_amplitude_fs', 'rms_amplitude_fs', 'energy_fs2_s', 'background_rms_fs',
    'amplitude_snr_db', 'spectral_contrast_db', 'ridge_fwhm_khz', 'supported_frame_fraction',
    'second_harmonic_relative_db', 'spectral_flatness', 'spectral_entropy')
FEATURES = (*trajectory_features(None), *ACOUSTIC_FIELDS)
LIMITS = [
    'Calibration only; this is descriptive evidence, not independent validation.',
    'Negative status comes exclusively from the approved exhaustive no_chirp review.',
    'Positive annotations are partial; unmatched positive candidates are not negatives and are not analyzed.',
    'Spectral contrast and local amplitude SNR are explicitly defined proxies, not calibrated reference SNR.',
    'A second-harmonic energy ratio does not establish a fundamental or a biological identity.',
    'Native echo-tail diagnostics do not authenticate an echo; echo identity remains unmeasured.',
    'Cohort-relative quartile groups are exploratory descriptions, never scientific labels or detector rules.',
    'No global precision, specificity, threshold choice, detector variant, P4.5c or P4.5d is inferred.',
]


def finite_json(value):
    """Keep native diagnostic structure, make numerical missingness explicit."""
    import numpy as np
    if isinstance(value, dict): return {str(k): finite_json(v) for k, v in value.items()}
    if isinstance(value, (list, tuple, np.ndarray)): return [finite_json(v) for v in value]
    if isinstance(value, np.generic): value = value.item()
    if type(value) is float and not math.isfinite(value): return None
    if value is None or type(value) in (str, bool, int, float): return value
    return None


def acoustic_features(y, sr, candidate, curve):
    import numpy as np
    from scipy.signal import stft
    result = dict.fromkeys(ACOUSTIC_FIELDS)
    if curve is not None:
        start, end = float(curve[0][0]), float(curve[-1][0])
    else:
        mid, duration = float(candidate['time_mid']), float(candidate['duration'])
        start = float(candidate['t_start']) if candidate.get('t_start') is not None else mid-duration/2
        end = float(candidate['t_end']) if candidate.get('t_end') is not None else mid+duration/2
    require(math.isfinite(start) and math.isfinite(end) and start < end,'invalid event interval')
    # Native endpoints can extend beyond observed audio. Never extrapolate data.
    start,end=max(0,start),min(len(y)/sr,end)
    if start>=end:return result
    a, b = max(0, int(math.floor(start*sr))), min(len(y), int(math.ceil(end*sr)))
    clip = np.asarray(y[a:b], dtype=float)
    if len(clip):
        result.update(peak_amplitude_fs=float(np.max(np.abs(clip))), rms_amplitude_fs=float(np.sqrt(np.mean(clip**2))),
                      energy_fs2_s=float(np.sum(clip**2)/sr))
    margin = max(512, int(.005*sr))
    before, after = np.asarray(y[max(0,a-margin):a]), np.asarray(y[b:min(len(y),b+margin)])
    if len(before)+len(after):
        noise = np.concatenate((before, after))
        floor = float(np.sqrt(np.mean(noise**2)))
        result['background_rms_fs'] = floor
        if floor > 0 and result['rms_amplitude_fs'] > 0:
            result['amplitude_snr_db'] = 20*math.log10(result['rms_amplitude_fs']/floor)
    left, right = max(0,a-512), min(len(y),b+512)
    if right-left < 512 or curve is None:
        return result
    freq, times, z = stft(y[left:right], fs=sr, window='hann', nperseg=512, noverlap=448,
                         nfft=512, boundary=None, padded=False, scaling='spectrum')
    power = np.abs(z)**2
    times += left/sr
    band = (freq >= 20000) & (freq <= min(150000, sr/2))
    if np.count_nonzero(band) < 4:
        return result
    values = {k: [] for k in ('contrast','width','support','harmonic','flatness','entropy')}
    curve = np.asarray(curve)
    for frame in np.flatnonzero((times >= start) & (times <= end)):
        f = float(np.interp(times[frame], curve[:,0], curve[:,1]))
        if not 0 < f < freq[-1]: continue
        idx = int(np.argmin(abs(freq-f)))
        candidates = range(max(1,idx-1), min(len(freq),idx+2))
        crest = max(candidates, key=lambda k: power[k,frame])
        peak = float(power[crest,frame])
        background_band = band & (abs(freq-freq[crest]) > 3*sr/512)
        background = float(np.median(power[background_band,frame])) if background_band.any() else 0
        if background > 0 and peak > 0:
            values['contrast'].append(10*math.log10(peak/background))
            values['support'].append(float(peak > background))
        if peak > 0:
            lo = hi = crest
            while lo > 0 and power[lo-1,frame] >= peak/2: lo -= 1
            while hi+1 < len(freq) and power[hi+1,frame] >= peak/2: hi += 1
            # Censored widths touching the spectral boundary are missing.
            if lo > 0 and hi < len(freq)-1:
                values['width'].append((hi-lo+1)*sr/512/1000)
            if 2*f < freq[-1]:
                harmonic = int(np.argmin(abs(freq-2*f)))
                h = float(np.max(power[max(0,harmonic-1):harmonic+2,frame]))
                if h > 0: values['harmonic'].append(10*math.log10(h/peak))
        p = power[band,frame]
        if np.sum(p) > 0:
            probabilities = p/np.sum(p)
            positive = probabilities[probabilities > 0]
            values['entropy'].append(float(-np.sum(positive*np.log(positive))/np.log(len(p))))
            values['flatness'].append(float(np.exp(np.mean(np.log(np.maximum(p,np.finfo(float).tiny))))/np.mean(p)))
    for key, field in [('contrast','spectral_contrast_db'),('width','ridge_fwhm_khz'),
                       ('harmonic','second_harmonic_relative_db'),('flatness','spectral_flatness'),('entropy','spectral_entropy')]:
        if values[key]: result[field] = median(values[key])
    if values['support']: result['supported_frame_fraction'] = sum(values['support'])/len(values['support'])
    return result


def extract_record(y, sr, source, detector, bench, manual):
    import numpy as np
    row = source['record']
    y = np.asarray(y, dtype=float)
    require(y.ndim in (1,2) and np.isfinite(y).all() and type(sr) is int and sr > 0
            and abs(len(y)/sr-row['duration_s']) <= 1/sr, 'invalid scoped audio')
    if y.ndim == 2: y = np.mean(y,axis=1)
    candidates = detector.detect_candidates_snr_blobs(y,sr,slope_filter_mode='adaptive_v4')
    require(len(candidates) == source['expected_events'], 'calibration event count differs from reference')
    if row['coverage'] == 'partial_positive':
        pairs = sorted([list(p) for p in bench.match_candidates(candidates,manual,
            geometry_mode='square_normals_v1',time_slack_ms=1.5,max_seed_error_khz=18.0)])
        require(pairs == sorted(source['pairs']), 'matched reference identities differ from reference')
        selected = {i:j for i,j in pairs}
    else:
        require(row['coverage'] == 'exhaustive_no_chirp' and not manual and not source['pairs'], 'negative provenance conflict')
        selected = {i:None for i in range(len(candidates))}
    events = []
    for index, reference in sorted(selected.items()):
        candidate = candidates[index]
        native, curve, failure = {}, None, None
        try:
            curve = bench.track_reassigned_candidate(y,sr,candidate,n_fft=None,hop=None,
                use_broad_seed=True,complete_ends=True,trim_echo_rebound=True,diagnostics=native)
        except Exception as exc:
            failure = type(exc).__name__
        if curve is not None:
            curve = np.asarray(curve,dtype=float)
            require(curve.ndim == 2 and curve.shape[1] >= 2, 'invalid final trajectory shape')
            curve = curve[:,:2]
            require(len(curve) >= 2 and np.isfinite(curve).all()
                    and np.all(np.diff(curve[:,0]) > 0) and np.all(curve[:,1] > 0), 'invalid final trajectory')
        state = 'track_exception' if failure else 'no_final_track' if curve is None else 'final_track'
        item = dict(event_id=row['record_id']+':candidate:'+str(index),record_id=row['record_id'],
            session=row['session_id'],coverage=row['coverage'],candidate_index=index,
            matched_reference_id=None if reference is None else row['record_id']+':reference:'+str(reference),
            pipeline_stage=state,tracking_failure=failure,trajectory=finite_json(curve),
            native_diagnostics=finite_json({k:v for k,v in native.items() if k!='timings_ms'}),echo_identity=None,
            echo_missing_reason='native trimming evidence does not identify an echo')
        item.update(trajectory_features(None if curve is None else curve.tolist()))
        item.update(acoustic_features(y,sr,candidate,curve))
        item['missing'] = {k: 'no_final_track_or_unresolved_acoustic_support' for k in FEATURES if item[k] is None}
        events.append(item)
    return events


def distribution(values):
    import numpy as np
    valid = [v for v in values if v is not None]
    return dict(n=len(valid),missing=len(values)-len(valid),minimum=min(valid) if valid else None,
        q25=float(np.quantile(valid,.25)) if valid else None,median=median(valid) if valid else None,
        q75=float(np.quantile(valid,.75)) if valid else None,maximum=max(valid) if valid else None)


def summarize(events, sources):
    result = []
    for coverage in ('exhaustive_no_chirp','partial_positive'):
        cohort = [e for e in events if e['coverage'] == coverage]
        records = [s['record'] for s in sources.values() if s['record']['coverage']==coverage]
        for session in [None]+sorted({r['session_id'] for r in records}):
            subset = [e for e in cohort if session is None or e['session']==session]
            recordings = [r for r in records if session is None or r['session_id']==session]
            result.append(dict(coverage=coverage,session=session,events=len(subset),records=len(recordings),
                recording_seconds=sum(r['duration_s'] for r in recordings),
                features={k:distribution([e[k] for e in subset]) for k in FEATURES}))
    return result


def write_report(output, events, bundle, file_receipt):
    output = Path(output)
    require(not output.exists(), 'diagnostic output already exists; no replay/overwrite')
    negatives = [e for e in events if e['coverage']=='exhaustive_no_chirp']
    positives = [e for e in events if e['coverage']=='partial_positive']
    expected={}
    for identity,source in bundle['sources'].items():
        row=source['record']
        pairs={i:j for i,j in source['pairs']}
        indices=range(source['expected_events']) if row['coverage']=='exhaustive_no_chirp' else pairs
        for i in indices:
            expected[identity+':candidate:'+str(i)]=(identity,row['session_id'],row['coverage'],
                None if i not in pairs else identity+':reference:'+str(pairs[i]))
    require(set(expected)=={e['event_id'] for e in events},'diagnostic event allowlist mismatch')
    for event in events:
        require((event['record_id'],event['session'],event['coverage'],event['matched_reference_id'])==expected[event['event_id']],
                'diagnostic event provenance mismatch')
    negative_sources=[s for s in bundle['sources'].values() if s['record']['coverage']=='exhaustive_no_chirp']
    require(len(negatives)==653 and len(positives)==153 and len(negative_sources)==184,
            'final diagnostic counts differ from authorization')
    require(len({e['event_id'] for e in events})==len(events), 'duplicate diagnostic identity')
    stats = summarize(events,bundle['sources'])
    duration_stats = next(s for s in stats if s['coverage']=='exhaustive_no_chirp' and s['session'] is None)['features']['duration_ms']
    for event in events:
        d = event['duration_ms']
        band = 'missing_duration' if d is None else 'lower_observed_quartile' if d <= duration_stats['q25'] else 'upper_observed_quartile' if d >= duration_stats['q75'] else 'middle_observed_half'
        event['exploratory_group'] = event['pipeline_stage']+':'+band
    representatives = sorted({min((e for e in negatives if e[k] is not None),key=lambda e:abs(e[k]-target))['event_id']
        for k in ('duration_ms','amplitude_snr_db','ridge_fwhm_khz')
        for target in [v for v in (min((e[k] for e in negatives if e[k] is not None),default=None),
            median([e[k] for e in negatives if e[k] is not None]) if any(e[k] is not None for e in negatives) else None,
            max((e[k] for e in negatives if e[k] is not None),default=None)) if v is not None]})
    report = dict(schema_version=1,status='p45b_calibration_false_positive_descriptive_only',
        negative_wavs=184,negative_events=653,matched_references=153,baseline=bundle['baseline'],
        negative_wavs_without_events=sum(s['expected_events']==0 for s in negative_sources),
        reference_run=bundle['protocol']['reference_run'],reference_result_sha256=bundle['protocol']['reference_result_sha256'],
        scoped_bundle_sha256=hashlib.sha256(canonical(bundle).encode()).hexdigest(),file_preflight=file_receipt,
        distributions=stats,representative_negative_event_ids=representatives,limitations=LIMITS,
        detector_thresholds_changed=False,detector_variant_created=False,p3_opened=False,validation_opened=False,
        annotations_modified=False,manifest_modified=False,p45a_replayed=False,scientific_promotion_authorized=False,
        event_result_sha256=hashlib.sha256(canonical(events).encode()).hexdigest())
    import importlib.metadata,platform
    report['environment']=dict(python=platform.python_version(),packages={name:importlib.metadata.version(name)
        for name in ('numpy','scipy','soundfile','matplotlib')})
    report['frozen_source_index_sha256']=bundle.get('frozen_source_index_sha256')
    report['controller_source_sha256']=bundle.get('controller_source_sha256')
    output.mkdir()
    (output/'summary.json').write_text(json.dumps(report,indent=2,allow_nan=False)+'\n',encoding='utf-8')
    with (output/'events.csv').open('x',encoding='utf-8',newline='') as handle:
        fields = ['event_id','record_id','session','coverage','candidate_index','matched_reference_id',
                  'pipeline_stage','tracking_failure','exploratory_group',*FEATURES,'missing']
        writer = csv.DictWriter(handle,fieldnames=fields,extrasaction='ignore'); writer.writeheader()
        for event in events: writer.writerow(dict(event,missing=canonical(event['missing'])))
    (output/'events.json').write_text(json.dumps(events,allow_nan=False)+'\n',encoding='utf-8')
    with (output/'records.csv').open('x',encoding='utf-8',newline='') as handle:
        fields=['record_id','session','coverage','duration_s','reference_candidate_events','selected_diagnostic_events']
        writer=csv.DictWriter(handle,fieldnames=fields); writer.writeheader()
        for identity,source in sorted(bundle['sources'].items()):
            row=source['record']
            writer.writerow(dict(record_id=identity,session=row['session_id'],coverage=row['coverage'],
                duration_s=row['duration_s'],reference_candidate_events=source['expected_events'],
                selected_diagnostic_events=sum(e['record_id']==identity for e in events)))
    lines = ['<!doctype html><meta charset="utf-8"><title>P4.5b calibration diagnostic</title>',
        '<style>body{font:16px system-ui;max-width:1200px;margin:40px auto}table{border-collapse:collapse}td,th{padding:6px;border:1px solid #ddd}svg{background:#f6f8fa}</style>',
        '<h1>P4.5b — diagnostic descriptif, calibration uniquement</h1>',
        '<p>184 WAV négatifs exhaustifs, 653 événements négatifs ; 153 références positives appariées. Détecteur V4 inchangé.</p>',
        '<h2>Limites</h2><ul>'+''.join('<li>'+html.escape(s)+'</li>' for s in LIMITS)+'</ul>',
        '<h2>Distributions globales et par session</h2><table><tr><th>Couverture</th><th>Session</th><th>Mesure</th><th>n / manquants</th><th>Q25 / médiane / Q75</th></tr>']
    for group in stats:
        for key, value in group['features'].items():
            cells=[group['coverage'],group['session'] or 'toutes',key,f"{value['n']} / {value['missing']}",
                   ' / '.join('NA' if value[k] is None else f'{value[k]:.5g}' for k in ('q25','median','q75'))]
            lines.append('<tr>'+''.join('<td>'+html.escape(str(c))+'</td>' for c in cells)+'</tr>')
    lines.append('</table><h2>Cas représentatifs pour revue humaine</h2>')
    for plot_index,identity in enumerate(representatives):
        event=next(e for e in negatives if e['event_id']==identity)
        lines.append('<h3>'+html.escape(identity)+'</h3><p>'+html.escape(event['exploratory_group'])+'</p>')
        if event['trajectory']:
            import matplotlib
            matplotlib.use('Agg')
            matplotlib.rcParams['svg.hashsalt']='p45b-calibration-v1'
            from matplotlib import pyplot as plt
            figure,axis=plt.subplots(figsize=(8,3),layout='constrained')
            axis.plot([p[0]*1000 for p in event['trajectory']],[p[1]/1000 for p in event['trajectory']],color='#1565c0')
            axis.set(xlabel='Time in recording (ms)',ylabel='Final V4 frequency (kHz)',title=identity)
            axis.grid(alpha=.25)
            filename='representative-%02d.svg'%plot_index
            figure.savefig(output/filename,format='svg',metadata={'Date':None});plt.close(figure)
            lines.append('<img alt="Final V4 trajectory with measured time and frequency axes" src="'+filename+'">')
    (output/'report.html').write_text('\n'.join(lines),encoding='utf-8')
    return report


def execute(bundle, dataset, processing, geometry, output, *, reader):
    """Called once in a fresh restricted process after controller authorization."""
    import soundfile as sf
    import importlib.metadata
    require({name:importlib.metadata.version(name) for name in ('numpy','scipy','soundfile')}==
            bundle['reference_environment']['packages'],'scientific library environment differs from reference')
    file_receipt=verify_files(bundle,dataset,reader=reader)
    detector,bench=load_runtime(processing,geometry,source_index=bundle['frozen_source_index'],expected=bundle['frozen_source_index_sha256'])
    events=[]
    for n,(identity,source) in enumerate(sorted(bundle['sources'].items()),1):
        row=source['record']
        annotation=strict_json(reader.read(scoped_path(dataset,row['annotation'],annotation=True,confined=True),row['annotation_sha256'],MAX_METADATA_BYTES))
        manual=references(annotation,row,bench)
        raw=reader.read(scoped_path(dataset,row['wav'],confined=True),row['wav_sha256'],MAX_AUDIO_BYTES)
        y,sr=sf.read(io.BytesIO(raw),always_2d=False)
        events.extend(extract_record(y,int(sr),source,detector,bench,manual))
        print('P45B_PROGRESS: %d/%d records; %d selected events'%(n,len(bundle['sources']),len(events)),flush=True)
    verify_source_snapshot(bundle['frozen_source_index'],bundle['frozen_source_index_sha256'])
    require(verify_files(bundle,dataset,reader=reader)==file_receipt,'scoped inputs changed during diagnostic')
    return write_report(output,events,bundle,file_receipt)
