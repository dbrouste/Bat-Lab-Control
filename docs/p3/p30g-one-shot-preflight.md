# P3.0g — One-shot preflight, without independent test access

**Status: preflight implementation — NOT FROZEN and P3.1 NOT AUTHORIZED.**

The P3.0f review run [#44997491689](https://github.com/dbrouste/Bat-Lab-Control/actions/runs/44997491689)
verified the immutable final P3.0e calibration evidence. P3.0g adds a
fail-closed implementation guard for the next *conditional* phase.

## Preflight

The `scripts/p31_freeze_guard.py --mode preflight` command reads only:
P3.0b, P3.0c, P3.0d, P3.0e, and P3.0f immutable evidence reports;
the raw SHA-256 of the corpus manifest (without interpreting any rows);
the pinned P3.1 evaluator *source file*; and the original pre-freeze protocol.
It emits a JSON attestation with `p31_test_execution_approved=false`.

There is **no** read of any independent WAV, JSON annotation or
partition membership. The calibration-only report remains pinned to
SHA-256 `4ab559b5de688f328ecb15116cd45ff4b2bdfa455096d69df74d8d5af4f31ce9`.
The experimental science evaluator stays pinned at Git commit
`6e2ad6126dfa3a27989ccf15b81732d0e018912f`, file SHA-256
`02abfa792ebda03e31c0100e03ecbd0c246f1b59b5028a4db7197b66ffd7750f`.
No auto-merge or retuning is authorized.

## Future one-shot consumption (NOT used by the P3.0g workflow)

After explicit protocol sign-off, a separate workflow may call
`--mode consume` with an exact approved immutable freeze certificate,
the agreed single request nonce, and all matching evidence. The guard
uses atomic OS-level exclusive creation of a **durable** lock file outside
the GitHub runner workspace and outside the corpus; it must be called
*before* the first independent test content is inspected. A rerun of
the same workflow or a second request cannot create that file again.

The lock **must never be deleted** automatically, even after an error,
timeout, cancellation or partial test. Errors after consuming the lock
must be reported without retrying against the hold-out. No secret or
human-authenticated signature is implied merely by a JSON status
`FROZEN`; signing off is a distinct recorded governance decision.

## Scientific decision after one test

Primary: `sweep8_and_normal_contrast8_ge6`, unchanged V4
retained. Secondary `sweep_ge_8khz` remains descriptive only.
A gain needs strictly positive paired recall and a 95% session
bootstrap lower bound >0, plus no increased proposal rate on
human-reviewed `no_chirp` recordings. Less than 3 independent
recording groups or zero reviewed negatives => **inconclusive**.
Partially annotated positive WAVs are never negative cases.

**P3.0g itself does not freeze the protocol, create a test certificate,
consume a one-shot token, or read a held-out test WAV/JSON.**
