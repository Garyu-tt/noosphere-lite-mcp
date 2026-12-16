# NS3-B / R09 synthetic baseline

Base under test: `caeefb39e0a348217a488a74f30e1bc9381c18c4` (Noosphere #18).
Run from the repository root with its dependencies installed, on Linux:

```sh
export PYTHONPATH=.
for case in router-1 router-4 cold-small-1 cold-small-4 cold-large-1 cold-large-4; do
    python benchmarks/ns3b/baseline.py "$case"
done
```

Each case is a separate process with one warmup, then nine timed calls.
RSS is the whole-process high-water mark, including fixture construction.
The harness does not flush the OS page cache or measure physical disk I/O.
Backend bytes count encrypted payload bytes read by the directory backend;
response byte counts exclude base64 overhead in the cold fetch.

Initial result: Ubuntu WSL, CPython 3.14.4, SQLite 3.46.1, cryptography 46.0.7.
Router uses 5,000 nodes, 19,984 directed edges, seed 903, a fixed clock,
32 records and 8,000 response bytes as caps.

| Case | Median ms | Peak RSS KiB | Cold bytes read |
| --- | ---: | ---: | ---: |
| Router, 1 perspective | 90.906 | 40,900 | n/a |
| Router, 4 perspectives | 305.263 | 41,236 | n/a |
| Cold, 64 KiB, 1 page | 0.323 | 32,140 | 65,564 |
| Cold, 64 KiB, 4 pages | 0.924 | 32,016 | 262,256 |
| Cold, near 8 MiB, 1 page | 18.590 | 88,636 | 8,384,540 |
| Cold, near 8 MiB, 4 pages | 70.204 | 88,664 | 33,538,160 |

Every cold case returns the same 32,000 plaintext bytes. Two provenance
records share the object; the small/large encrypted index is 739/743 bytes
and the respective object occupies 65,564/8,384,540 bytes. The harness
verifies the chosen Router results are unchanged by input ordering for
each case, preserve source and edge direction, and respect output caps.
One and four perspectives are different queries, so their outputs need
not match each other. No production data was used.

Measured gaps: four views make four projections; four cold pages load and
authenticate the entire object four times. These results are a baseline,
not evidence of compaction, migration, restore, or an S3 backend.
