"""Kernel-confined readers and sealed code snapshots, fictional files only."""
import hashlib
import json
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from scripts.p45b_io import read_leaf,Reader,verify_source_snapshot
from scripts.p45a_v4_reference_benchmark import DETECTOR_SHA,GEOMETRY_SHA


class ConfinedReaderTests(unittest.TestCase):
    def test_exact_hash_size_and_file_allowlist_are_required(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp).resolve();file=root/'calibration/wav/one.wav';file.parent.mkdir(parents=True);file.write_bytes(b'fictional')
            digest=hashlib.sha256(b'fictional').hexdigest()
            self.assertEqual(read_leaf(file,digest,100),b'fictional')
            with self.assertRaises(ValueError):read_leaf(file,'0'*64,100)
            with self.assertRaises(ValueError):read_leaf(file,digest,2)
            bundle={'sources':{'n':{'record':dict(wav='calibration/wav/one.wav',wav_sha256=digest,
                annotation='calibration/annotations/one.json',annotation_sha256='b'*64)}}}
            reader=Reader(bundle,root,root/'processing',root/'geometry')
            with self.assertRaises(ValueError):reader.read(root/'unlisted.wav',digest,100)
            self.assertEqual(reader.read(file,digest,100),b'fictional')

    def test_sealed_source_index_rejects_modified_module_and_unsafe_path(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp).resolve();module=root/'processing/bat_analysis/__init__.py';module.parent.mkdir(parents=True)
            module.write_bytes(b'# fictional pinned Python\n')
            index=dict(schema_version=1,detector_sha=DETECTOR_SHA,geometry_sha=GEOMETRY_SHA,
                files={'processing/bat_analysis/__init__.py':hashlib.sha256(module.read_bytes()).hexdigest()})
            file=root/'source-index.json';raw=json.dumps(index).encode();file.write_bytes(raw)
            digest=hashlib.sha256(raw).hexdigest()
            self.assertEqual(len(verify_source_snapshot(file,digest)),1)
            module.write_bytes(b'# changed\n')
            with self.assertRaises(ValueError):verify_source_snapshot(file,digest)
            index['files']={'processing/../unlisted.py':'0'*64};raw=json.dumps(index).encode();file.write_bytes(raw)
            with self.assertRaises(ValueError):verify_source_snapshot(file,hashlib.sha256(raw).hexdigest())


if __name__=='__main__':unittest.main()
