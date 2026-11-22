# P4.2h — Native review project for Bat Acoustic Analyser

After **P4.2g** run `45011063043` (12 contracts passed, 94-case calibration
review queue), this opt-in controller workflow resolves each selected candidate
against the original *pinned* V4 detector seed ordinal and trajectory tracker,
replaying only the corresponding calibration WAV.

The exporter:
- Verifies pinned detector and experiment Git SHA and hashes the **frozen
  manifest as opaque bytes**, never parsing test membership.
- Reads the 94 predeclared P4.2g cases and uses exact original V4 candidate
  indices (not regenerated unproven approximate positions).
- Reproduces the associated track and checks its duration against P4.2g
  stored evidence. If a candidate cannot be matched, the entire export
  **fails closed**; no guessed cursor positions.
- Creates a fresh, self-contained scientific-review workspace with **copies
  of calibration WAV/JSON only** and immutable audit fingerprints.
- For negative candidates only, adds the replayed V4 predicted trajectory
  to a **copy** of the JSON as an `automatic/draft` annotation marked
  review-only, **not a verified real chirp**.
- For the 20 positive boundary controls, navigates to the verified manual
  chirp ID already present in a copied JSON.
- Starts 94 independent human decisions as `pending` / empty with a
  durable append-only `human_decisions.csv` handled by the analyser.

The directory is written only under a new immutable run ID within
`Python-data/lab-scientific-experiments/p42h-duration-review-<RUN_ID>`.
The entry point is `duration_p42g.analyser.csv`. In Windows PowerShell:

```powershell
cd C:\Users\damien\Documents\Python\Python-Toolbox\Bat-Acoustic-Analyser
git pull origin main
python main.py --review-csv "C:\Users\damien\Documents\Python\Python-data\lab-scientific-experiments\p42h-duration-review-<RUN_ID>\duration_p42g.analyser.csv"
```

The project is **not** a generic dataset importer or an independent
validation. All 54 proposals suppressed by duration <1 ms still require
human acoustic inspection. Do not equate candidates on reviewed no_chirp WAVs
with an adjudicated false-positive rate. Positive WAV annotations are
incomplete. The production V4 detector is unchanged; **P3 is never rerun**.

The control workflow is triggered by adding one new
`control/p42h-native-requests/*.json` on main. It does not change the
user's local analyser checkout; updating to main is a separate intentional
user step.
