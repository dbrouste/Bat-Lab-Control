"""Trusted projection of explicitly authorized prior artifacts; calibration only.

Never enumerate a dataset. No WAV or annotation is opened by reference loading.
The mixed P4.5a metadata artifacts may be read only under the owner's explicit
28 November authorization; the projection contains no validation records.
"""
import hashlib
import json
from pathlib import Path

from scripts.p45a_v4_reference_benchmark import (
    canonical, read_verified_json, validate_protocol, STATUS, unredirected,
    read_verified_bytes, MAX_METADATA_BYTES, MAX_AUDIO_BYTES, require,
)
from scripts.p45b_preflight import validate

RUN = 46079218969
RESULT = 'bc357be196809f7f19504981ba55cb45fc352c53cae63bd8eb7edf2d1a9988d0'
PROTOCOL_SHA = '77b17059177d8a67e129b1b80b5c4210598c19996291b10483bee3932693e615'


def strict_json(raw):
    def pairs(items):
        result = {}
        for key, value in items:
            require(key not in result, 'duplicate metadata key')
            result[key] = value
        return result
    def bad(_):
        raise ValueError('nonfinite metadata')
    return json.loads(raw.decode('utf-8-sig'), object_pairs_hook=pairs, parse_constant=bad)


def project(protocol, report):
    """Pure projection after external artifact authentication, tested synthetically."""
    validate_protocol(protocol)
    require(report.get('status') == STATUS and report.get('protocol_sha256') == PROTOCOL_SHA,
            'reference report identity mismatch')
    require(report.get('baseline') == protocol['baseline'], 'reference detector identity mismatch')
    require(report.get('result_sha256') == RESULT
            and hashlib.sha256(canonical(report['rows']).encode()).hexdigest() == RESULT,
            'reference result mismatch')
    require(all(report.get(k) is False for k in ('p3_opened', 'v4_modified', 'annotations_modified',
            'manifest_modified', 'scientific_merge_authorized', 'variant_comparison_run')),
            'reference safety contract mismatch')
    source = {r['record_id']: r for r in protocol['records'] if r['partition'] == 'calibration'}
    selected, records, outcomes = {}, [], {}
    for outcome in report['rows']:
        if outcome.get('partition') != 'calibration':
            continue
        identity = outcome['record_id']
        require(identity in source and identity not in outcomes, 'calibration outcome identity mismatch')
        outcomes[identity] = outcome
        row = source[identity]
        require(outcome['coverage'] == row['coverage'] and outcome['session_id'] == row['session_id'].casefold()
                and outcome['duration_s'] == row['duration_s'], 'calibration provenance drift')
        if outcome['state'] != 'known' or row['coverage'] not in ('exhaustive_no_chirp', 'partial_positive'):
            continue
        require(type(outcome['events']) is int and outcome['events'] >= 0, 'invalid event count')
        pairs = []
        if row['coverage'] == 'partial_positive':
            for d in outcome['details']:
                if d['candidate_index'] is not None:
                    require(type(d['candidate_index']) is int and 0 <= d['candidate_index'] < outcome['events']
                            and type(d['reference_index']) is int and d['reference_index'] >= 0,
                            'invalid reference pairing')
                    pairs.append([d['candidate_index'], d['reference_index']])
            require(len(pairs) == outcome['matched'] and len({p[0] for p in pairs}) == len(pairs)
                    and len({p[1] for p in pairs}) == len(pairs), 'reference pairing drift')
            if not pairs:
                continue
        item = dict(id=identity, partition='calibration', coverage=row['coverage'], session=row['session_id'],
            wav=row['wav'], wav_sha256=row['wav_sha256'], annotation_sha256=row['annotation_sha256'],
            provenance=canonical({k: row[k] for k in ('session_evidence_ref', 'review_ref', 'exhaustive_review')}),
            negative_event_ids=[identity + ':candidate:' + str(i) for i in range(outcome['events'])]
                if row['coverage'] == 'exhaustive_no_chirp' else [],
            matched_reference_ids=[identity + ':reference:' + str(p[1]) for p in pairs])
        records.append(item)
        selected[identity] = dict(record=row, expected_events=outcome['events'], pairs=pairs)
    require(set(outcomes) == set(source), 'missing calibration outcomes')
    scoped = dict(schema_version=1, reference_run=RUN, reference_result_sha256=RESULT, records=records)
    evidence = dict(reference_run=RUN, reference_result_sha256=RESULT,
                    records={r['id']: {k: v for k, v in r.items() if k != 'id'} for r in records})
    receipt = validate(scoped, evidence)
    return dict(schema_version=1, protocol=scoped, evidence=evidence, sources=selected,
                baseline=protocol['baseline'], preflight=receipt)


def load_reference(protocol_path, report_path):
    protocol = read_verified_json(protocol_path, PROTOCOL_SHA)
    path = unredirected(report_path)
    info = path.stat()
    require(info.st_nlink == 1 and info.st_size <= MAX_METADATA_BYTES and path.is_file(),
            'bounded regular reference artifact required')
    # This hash authenticates the artifact read, not a dataset inventory.
    raw = path.read_bytes()
    require(len(raw) <= MAX_METADATA_BYTES, 'reference artifact too large')
    bundle = project(protocol, strict_json(raw))
    bundle['reference_artifact_sha256'] = hashlib.sha256(raw).hexdigest()
    bundle['original_protocol_sha256'] = PROTOCOL_SHA
    bundle['reference_environment']=report_environment=strict_json(raw).get('environment',{})
    require(set(report_environment.get('packages',{}))=={'numpy','scipy','soundfile'},'reference environment unavailable')
    return bundle


def scoped_path(dataset, relative, *, annotation=False, confined=False):
    # Reuse the hardened pure lexical WAV validator for every component first.
    from scripts.p45b_preflight import _validate_record
    surrogate = relative[:-5] + '.wav' if annotation and relative.endswith('.json') else relative
    sample = dict(session='scope', provenance='scope', wav=surrogate, partition='calibration',
        coverage='exhaustive_no_chirp', wav_sha256='a'*64, annotation_sha256='b'*64,
        negative_event_ids=[], matched_reference_ids=[])
    _validate_record(sample, 'scoped input')
    require(not any(p.casefold() in ('p3','validation','test','holdout','heldout') for p in relative.split('/')),
            'embargoed path component')
    require(relative.startswith('calibration/' + ('annotations/' if annotation else 'wav/')),
            'input outside explicit calibration layout')
    if confined:
        # The native kernel policy grants only prevalidated exact files, not
        # directory metadata at C:\ or at the dataset root.
        root=Path(dataset)
        require(root.is_absolute(),'absolute sealed dataset root required')
        target=root/relative
    else:
        root = unredirected(dataset)
        target = unredirected(root / relative)
    require(target.is_relative_to(root), 'scoped input escaped root')
    return target


def verify_files(bundle, dataset, *, reader=None):
    """All exact allowlisted hashes pass before decoding or detector import."""
    validate_bundle(bundle)
    seen = {}
    for identity, source in bundle['sources'].items():
        row = source['record']
        require(identity == row['record_id'] and row['partition'] == 'calibration', 'foreign scoped record')
        for kind in ('wav', 'annotation'):
            path = scoped_path(dataset, row[kind], annotation=kind == 'annotation',confined=reader is not None)
            digest = row[kind + '_sha256']
            if str(path) in seen:
                require(seen[str(path)] == digest, 'inconsistent scoped file identity')
                continue
            read=(read_verified_bytes if reader is None else reader.read)
            read(path, digest, MAX_AUDIO_BYTES if kind == 'wav' else MAX_METADATA_BYTES)
            seen[str(path)] = digest
    return dict(files=len(seen), records=len(bundle['sources']),
                input_identity_sha256=hashlib.sha256(canonical(seen).encode()).hexdigest())


def validate_bundle(bundle):
    from scripts.p45a_v4_reference_benchmark import OPTIONS, DETECTOR_SHA, GEOMETRY_SHA
    validate(bundle['protocol'], bundle['evidence'])
    require(canonical(bundle['baseline']) == canonical(dict(detector_sha=DETECTOR_SHA,
            geometry_sha=GEOMETRY_SHA, options=OPTIONS)), 'diagnostic baseline drift')
    scoped = {r['id']: r for r in bundle['protocol']['records']}
    require(set(scoped) == set(bundle['sources']), 'foreign/missing file source')
    for identity, source in bundle['sources'].items():
        row, approved = source['record'], scoped[identity]
        require(row['record_id'] == identity and row['partition'] == 'calibration', 'foreign file source identity')
        for key in ('wav','wav_sha256','annotation_sha256','coverage'):
            require(row[key] == approved[key], 'file source differs from approved evidence')
        require(row['session_id'] == approved['session']
                and canonical({k: row[k] for k in ('session_evidence_ref','review_ref','exhaustive_review')}) == approved['provenance'],
                'file source provenance drift')
        require(type(source['expected_events']) is int and source['expected_events'] >= 0, 'invalid expected event count')
        if row['coverage'] == 'exhaustive_no_chirp':
            require(row['exhaustive_review'] is True and not source['pairs']
                    and len(approved['negative_event_ids']) == source['expected_events'], 'negative event identity drift')
        else:
            require(row['exhaustive_review'] is False and all(type(i) is int and type(j) is int
                    and 0 <= i < source['expected_events'] and j >= 0 for i,j in source['pairs'])
                    and [identity+':reference:'+str(j) for i,j in source['pairs']] == approved['matched_reference_ids'],
                    'positive pairing drift')
    return bundle['preflight']
