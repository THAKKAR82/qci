# ADR 0008: Historical calibration backfill

> Formerly QCI: written when Qivot was called QCI, so the distribution, commands, module paths and `QCI_HOME` named here use the former names (ADR 0010).

- **Status:** Accepted (2026-10-16), with amendments to the M1.5b protocol: a stricter
  `honored` (within 48 hours, and monotonic across offsets), a ground-truth cross-check
  against stored live snapshots, predictions P1-P4 frozen, and the known rate-limit facts
  recorded (sections 1, 2, 6 and 8).
- **Date:** 2026-10-16 (proposed), 2026-10-16 (accepted), 2026-10-18 (M1.5b verification
  recorded in Findings; cross-check rule amended 2026-10-18 before the run), 2026-10-18
  (terms finding recorded in section 6), 2026-10-18 (M1.5c manual live check recorded in
  Findings), 2026-10-18 (design clarification of P1 and P2 recorded in section 8, before
  M1.5d collection), 2026-10-18 (unit rule clarification recorded in section 8, before M1.5d
  collection), 2026-10-18 (interpretation note on P3 recorded in section 8, before M1.5d
  collection), 2026-10-19 (M1.5d findings recorded in section 8), 2026-10-20 (M1.5d
  independent re-fetch check recorded in section 8)
- **Milestone:** M1.5 (`PLAN.md`). This ADR is M1.5a. It resolves D21's verification protocol,
  and designs backfill only conditionally on that verification.

## Context

Snapshot history in QCI is forward-only (ADR 0005): it starts at the user's first capture.
The IBM client accepts a datetime for calibration properties, and one manual observation on
`ibm_fez` (2026-10-10, ADR 0005 Findings) returned an older document, so the server appears to
honor it. One observation on one device is not enough to build on. D21 asks for several dates
and devices, how far back lookups work, and IBM's terms and rate limits.

This ADR therefore designs M1.5 in four sub-steps, of which only the first is certain:
verify first, build only what the verification supports, and treat stopping as a valid
outcome.

Constraints: snapshots are insert-only and deduplicated by content hash (ADR 0005); a
backfilled snapshot must never be mistaken for a live capture; QCI makes no network call
outside an explicit, user-run command; and the product reports data, never analysis claims
(rule 8).

## Findings from the installed client

Read from the installed `qiskit-ibm-runtime` 0.50.0 source on 2026-10-16. No network call was
made. ADR 0005's Findings already trace the call path; these facts are new or matter here.

- **Properties only.** `IBMBackend.properties(refresh=False, datetime=None)`
  (`ibm_backend.py:325`) forwards a datetime as the `updated_before` query parameter
  (`api/rest/cloud_backend.py:62-78`). `configuration()` (`ibm_backend.py:404`, and
  `cloud_backend.py:46`, which accepts only `calibration_id`) has no datetime parameter.
  **Configuration cannot be requested for a past time,** so `n_qubits`, `coupling_map` and
  `supported_instructions` have no history through this client.
- **A datetime request is not cached** (`ibm_backend.py:375`), so repeated requests reach the
  server each time. The current-properties cache is not touched.
- **Timezone handling.** The client converts the requested datetime with `local_to_utc`
  (`utils/converters.py:45`). An aware datetime whose offset is not zero is treated as local
  time: its tzinfo is *replaced* with the local zone, not converted. Only a datetime in UTC
  with a zero offset is sent unchanged. QCI must always send aware UTC datetimes.
- **The client overwrites `backend_name`** in every properties response with the backend's
  own name (`cloud_backend.py:81`), so the payload's `backend_name` cannot show which device
  the server answered for.
- **Client-side retries.** The client's HTTP session retries a request up to 5 times with
  backoff (factor 0.5) on 500, 502, 503, 504, 520, 521, 522 and 524 responses
  (`api/session.py`, `STATUS_FORCELIST` and `_initialize_retry`). 429 is not in that list, so
  a too-many-requests response reaches the caller at once, as `RequestsApiError` with
  `status_code` 429 and the IBM error code in its message. QCI adds no retries of its own.
- **Docstrings still say not implemented.** `IBMBackend.properties` and
  `RuntimeClient.backend_properties` list `NotImplementedError` for a datetime, but neither
  body raises it. Only server responses can settle D21.

## D21 verification (M1.5b)

Run by the user on 2026-10-18 from commit `f4a7d80`, protocol `qci.d21.verify.3`, with the
commands in section 2. Anchor 2026-10-18T20:14:58Z, pause 5 s. The store hash was
`23fc1a7e987110d31af08cbb8e0141612746a680953daa6d9ffa950a2f4aad06` in all four places: both
`shasum` lines and the script's `store_sha256_before` and `store_sha256_after`. The values
below were computed from the output file, which is reproduced in full at the end of this
section.

**Part 1, offsets.** All 18 offset requests are `honored`: `ibm_fez`, `ibm_kingston` and
`ibm_marrakesh` at 1, 7, 30, 90, 180 and 365 days back. Within each device, the 6 returned
documents have 6 distinct hashes, each differs from the current document, and their stamps
decrease with the offset: no `non_monotonic` outcome. The repeat of the 30-day request is
`repeat:identical` on all three devices. There is no `raises` outcome and no
too-many-requests response.

Requested time minus the returned document's `last_update_date`, over the six offsets
(calculated from the output):

| Device | Largest gap | At offset | Smallest gap | At offset |
|---|---|---|---|---|
| `ibm_fez` | 1 h 26 min 42 s (5202 s) | 1 day | 9 min 24 s (564 s) | 180 days |
| `ibm_kingston` | 1 h 40 min 48 s (6048 s) | 30 days | 26 min 0 s (1560 s) | 365 days |
| `ibm_marrakesh` | 1 h 16 min 36 s (4596 s) | 365 days | 26 min 45 s (1605 s) | 30 days |

Every gap is far inside the 48-hour window, so no result is `honored_distant`.

**Part 2, cross-check.** 6 stored live snapshots (4 `ibm_fez`, 1 `ibm_kingston`, 1
`ibm_marrakesh`): 5 `match` and 1 `different_document:lag_consistent`. No
`different_document:inconsistent`.

- The `lag_consistent` result is `ibm_fez` snapshot `01M53VD2ZQWXPP8FZYKN4SJEEE`: stored
  document stamped `L` = 2026-10-17T02:18:24Z, first captured at `T` =
  2026-10-17T02:35:08.008Z, and the lookup as of `T` returned a document stamped `R` =
  2026-10-17T02:29:35Z, 11 min 11 s after `L`. The capture at `T` received the `L` document,
  so the `R` document was not yet being served at `T`: it was published at least 5 min 33 s
  (333 s) after its own stamp. This is the publication lag noted in section 2, observed a
  second time (first in M1.3b, ADR 0005 Findings).
- **Consequence, per the decision rule:** backfilled history for these devices is documents
  by stamp time, not what a user would have seen at a given time. A document returned for a
  requested time can have been published after that time. M1.5c's documentation and
  `--help` must say so (section 8).

**Observation.** Every returned document, including the cross-checks, was stamped within
1 h 41 min before an arbitrary requested time. This is consistent with documents being
published at least every couple of hours for these devices. It rests on 24 requested times
and does not establish a publication schedule.

**Decision (section 1 rule): proceed for all three devices.** Each device has a verified
depth of 365 days, the deepest offset tested (lookups further back were not tested), an
identical repeat, no `raises`, no `non_monotonic` and no `different_document:inconsistent`.
D21 is resolved: `properties(datetime=...)` is honored for `ibm_fez`, `ibm_kingston` and
`ibm_marrakesh` back to at least 365 days, by stamp time. M1.5c's per-device depth cap is
365 days. M1.5c was gated on the user's terms-of-service check (section 6), recorded on
2026-10-18: personal, local research use only.

Full output (`~/qci-m15b/d21.txt`, 34 lines, verbatim):

```text
protocol=qci.d21.verify.3  anchor=2026-10-18T20:14:58+00:00  pause_s=5
store_sha256_before=23fc1a7e987110d31af08cbb8e0141612746a680953daa6d9ffa950a2f4aad06
stored_live_snapshots  ibm_fez=4  ibm_kingston=1  ibm_marrakesh=1
ibm_fez  requested_before=current  returned_last_update=2026-10-18T19:53:52+00:00  properties_hash=sha256:e2dd2c5b16f21a171acb32b265d599519e100f689fbb091ded05fc70397eb7c9  outcome=current
ibm_fez  requested_before=2026-10-17T20:14:58+00:00  returned_last_update=2026-10-17T18:48:16+00:00  properties_hash=sha256:e35e65a6bc9689daa1bed212abb36473d2b58b728c6f6a8841dfa4eabb5cda75  outcome=honored
ibm_fez  requested_before=2026-10-11T20:14:58+00:00  returned_last_update=2026-10-11T19:57:40+00:00  properties_hash=sha256:602a9a46427b23fca1ef08b5587dd03a54ac6272fa66eddc48c7667e2af9a4a6  outcome=honored
ibm_fez  requested_before=2026-09-18T20:14:58+00:00  returned_last_update=2026-09-18T19:16:58+00:00  properties_hash=sha256:502c4729f172d1b85ad544e163fa9a74bdf64a2ad484550b9240a284d543d475  outcome=honored
ibm_fez  requested_before=2026-07-20T20:14:58+00:00  returned_last_update=2026-07-20T19:56:33+00:00  properties_hash=sha256:64971ca4d854024c71a5ce959a7f077c6fe003dfeb2158d9e6c584a08271ce5a  outcome=honored
ibm_fez  requested_before=2026-04-21T20:14:58+00:00  returned_last_update=2026-04-21T20:05:34+00:00  properties_hash=sha256:3789196f149c723af1223b079272f29192a437489a7efb18315e279a3807153f  outcome=honored
ibm_fez  requested_before=2025-10-18T20:14:58+00:00  returned_last_update=2025-10-18T19:59:53+00:00  properties_hash=sha256:369280e8c79857bc48a86a6797be2afb442036919295a8d9cd9c40b11bec0b60  outcome=honored
ibm_fez  requested_before=2026-09-18T20:14:58+00:00  returned_last_update=2026-09-18T19:16:58+00:00  properties_hash=sha256:502c4729f172d1b85ad544e163fa9a74bdf64a2ad484550b9240a284d543d475  outcome=repeat:identical
ibm_fez  cross_check  snapshot=01M53VD2ZQWXPP8FZYKN4SJEEE  requested_before=2026-10-17T02:35:08.008325+00:00  stored_last_update=2026-10-17T02:18:24+00:00  returned_last_update=2026-10-17T02:29:35+00:00  stored_hash=sha256:1c39ff8093e24aa404ab8d88665bdf369d2373e530f1971d79a85f4da50c5799  returned_hash=sha256:1696d2291b18473b64fab0549077de24c82b0d2d913cf8c2b67bb83e0533f945  outcome=different_document:lag_consistent
ibm_fez  cross_check  snapshot=01M53QQFQBDDB5W0RXXCZR68YM  requested_before=2026-10-17T01:30:54.419065+00:00  stored_last_update=2026-10-17T01:04:01+00:00  returned_last_update=2026-10-17T01:04:01+00:00  stored_hash=sha256:87904f0247dc346946c8e2617840d48239f42377c1a4313f9387e0aebc8fa154  returned_hash=sha256:87904f0247dc346946c8e2617840d48239f42377c1a4313f9387e0aebc8fa154  outcome=match
ibm_fez  cross_check  snapshot=01M4HSD6AMXB4RWC1JSEHE6BYY  requested_before=2026-10-10T02:13:54.557965+00:00  stored_last_update=2026-10-10T01:48:16+00:00  returned_last_update=2026-10-10T01:48:16+00:00  stored_hash=sha256:9fb65a417377212566ccfd2a6df08d8223e9544fcdf9e67dede8f6b562a9fb9f  returned_hash=sha256:9fb65a417377212566ccfd2a6df08d8223e9544fcdf9e67dede8f6b562a9fb9f  outcome=match
ibm_fez  cross_check  snapshot=01M4HQ5J939C5ZCK43M51EX1CF  requested_before=2026-10-10T01:34:47.502074+00:00  stored_last_update=2026-10-10T00:58:58+00:00  returned_last_update=2026-10-10T00:58:58+00:00  stored_hash=sha256:43993ae1bfddde277ce87fe3b82b459dcddcb73a4e8700c9233a019497ce730a  returned_hash=sha256:43993ae1bfddde277ce87fe3b82b459dcddcb73a4e8700c9233a019497ce730a  outcome=match
ibm_kingston  requested_before=current  returned_last_update=2026-10-18T19:19:44+00:00  properties_hash=sha256:194f18944c5344e58c0fda09609097b9417a18e6a85997b8d63e0833e96fa6f2  outcome=current
ibm_kingston  requested_before=2026-10-17T20:14:58+00:00  returned_last_update=2026-10-17T19:27:27+00:00  properties_hash=sha256:4bee75926c9117541906e9461c48b536b1cb56e8c7869091ee0048470300b722  outcome=honored
ibm_kingston  requested_before=2026-10-11T20:14:58+00:00  returned_last_update=2026-10-11T19:18:00+00:00  properties_hash=sha256:e1f18d0f996c38c729e43f8b7a291870d682b0f86c53d9bc1e1d8dc0a27b7c57  outcome=honored
ibm_kingston  requested_before=2026-09-18T20:14:58+00:00  returned_last_update=2026-09-18T18:34:10+00:00  properties_hash=sha256:e5c93470e4968f55e66a4e621e5f873b1f629206822f85979cd84b3d51933568  outcome=honored
ibm_kingston  requested_before=2026-07-20T20:14:58+00:00  returned_last_update=2026-07-20T19:23:56+00:00  properties_hash=sha256:63bdb432c1710c866ba62189f60b02bff243cb0399ec7fcaa51ef20500ef4619  outcome=honored
ibm_kingston  requested_before=2026-04-21T20:14:58+00:00  returned_last_update=2026-04-21T19:41:19+00:00  properties_hash=sha256:d549f790f4bd09b8d0180e3ee1059ffcb3a0eac07e8052aa5e5bc0e1e072dc7d  outcome=honored
ibm_kingston  requested_before=2025-10-18T20:14:58+00:00  returned_last_update=2025-10-18T19:48:58+00:00  properties_hash=sha256:52210bcbb2a67a20948b6a6fa4be5966d8099a55b464b0112d253a34cc1cd8b0  outcome=honored
ibm_kingston  requested_before=2026-09-18T20:14:58+00:00  returned_last_update=2026-09-18T18:34:10+00:00  properties_hash=sha256:e5c93470e4968f55e66a4e621e5f873b1f629206822f85979cd84b3d51933568  outcome=repeat:identical
ibm_kingston  cross_check  snapshot=01M53VD7HEW073D41KACG554YG  requested_before=2026-10-17T02:35:12.679883+00:00  stored_last_update=2026-10-17T02:17:17+00:00  returned_last_update=2026-10-17T02:17:17+00:00  stored_hash=sha256:6beb5cb71219cdc95ccc42c8ad5e28df8576e6a1e04c2697aee84d11bc4b6cb4  returned_hash=sha256:6beb5cb71219cdc95ccc42c8ad5e28df8576e6a1e04c2697aee84d11bc4b6cb4  outcome=match
ibm_marrakesh  requested_before=current  returned_last_update=2026-10-18T19:28:29+00:00  properties_hash=sha256:23338ac3fff3a868129d757043aadbd477f418b0b150388beaae6f3e56f4a8df  outcome=current
ibm_marrakesh  requested_before=2026-10-17T20:14:58+00:00  returned_last_update=2026-10-17T19:10:04+00:00  properties_hash=sha256:0e92502f1c72e5fb92a1cdc180b8cd86c89d1843bc197e3e43de0b691ec873b9  outcome=honored
ibm_marrakesh  requested_before=2026-10-11T20:14:58+00:00  returned_last_update=2026-10-11T19:45:56+00:00  properties_hash=sha256:ec754add72c5dc0873e2d12727b8220af44152dea35eb08edaee5eeecce2a002  outcome=honored
ibm_marrakesh  requested_before=2026-09-18T20:14:58+00:00  returned_last_update=2026-09-18T19:48:13+00:00  properties_hash=sha256:5f61716435e3e01cafe393d81cbfd3cca4d7c99c6e05d26f1d33baa32293eeb5  outcome=honored
ibm_marrakesh  requested_before=2026-07-20T20:14:58+00:00  returned_last_update=2026-07-20T19:41:33+00:00  properties_hash=sha256:ee0e4e006f65646cbdc6c8efe2b7f7f2955448b3680a3a7b2fd857cdfba42577  outcome=honored
ibm_marrakesh  requested_before=2026-04-21T20:14:58+00:00  returned_last_update=2026-04-21T19:40:24+00:00  properties_hash=sha256:1bd250e9591aca73c9d5a6713ab3dd94e60dab73e34712dd683aed9fa91b6e5e  outcome=honored
ibm_marrakesh  requested_before=2025-10-18T20:14:58+00:00  returned_last_update=2025-10-18T18:58:22+00:00  properties_hash=sha256:b58a4ec4021f13bf324100ca02031a9d84279dd075ba53c6132c597398d69a0c  outcome=honored
ibm_marrakesh  requested_before=2026-09-18T20:14:58+00:00  returned_last_update=2026-09-18T19:48:13+00:00  properties_hash=sha256:5f61716435e3e01cafe393d81cbfd3cca4d7c99c6e05d26f1d33baa32293eeb5  outcome=repeat:identical
ibm_marrakesh  cross_check  snapshot=01M53VDC75KJ0WPXRE20KN2XGC  requested_before=2026-10-17T02:35:17.466147+00:00  stored_last_update=2026-10-17T01:18:11+00:00  returned_last_update=2026-10-17T01:18:11+00:00  stored_hash=sha256:9c199ab98e4da73b581bfd84a01f33b49d95b05425a92f2afe6753d131db007a  returned_hash=sha256:9c199ab98e4da73b581bfd84a01f33b49d95b05425a92f2afe6753d131db007a  outcome=match
store_sha256_after=23fc1a7e987110d31af08cbb8e0141612746a680953daa6d9ffa950a2f4aad06
```

## M1.5c manual live check

Run by the user on 2026-10-18 on `~/.qci-live/qci.db` from commit `7633752`, with the
commands of the M1.5c report: (a) backup, (b) a 3-day daily backfill of `ibm_fez`, (c) the
offline check `scripts/check_backfill_against_live.py`, then an hourly fill of the same 3
days and the check again. Outputs are in the user's local files (`~/qci-m15c/`). Recorded here
are IDs, times, hashes, counts and outcomes only; no parameter value is recorded, and no
backfilled data is committed (section 6, D29).

**Backup and store.** Before the run the backup and the live store had the same SHA-256,
`23fc1a7e987110d31af08cbb8e0141612746a680953daa6d9ffa950a2f4aad06`, which is also the store
hash of the M1.5b run. After the run the store hash is
`2fc55a9da533c0562faed69f04302a0bd650f3c77023817e3a4021c4a99245c6`; a read-only check
afterwards left it unchanged. Both checks report `snapshot_db_schema` 1 before and 2 after
(the upcast) and `store_diff outcome=only_backfill_additions`: every schema object and row of
the backup is unchanged, `runs` has 4 rows before and after, the 6 live snapshots and their 6
captures are unchanged, and every added capture is a lookup capture.

**Backfill.**

| Invocation | Grid | Requested | New snapshots | Already stored |
|---|---|---|---|---|
| `--days 3` (daily) | 3 midnights, 2026-10-16 to 2026-10-18 | 3 | 3 | 0 |
| `--days 3 --step-hours 1`, first | 51 hourly times, 2026-10-15T22:00Z to 2026-10-18T00:00Z | 30 | 28 | 3 grid times skipped |
| `--days 3 --step-hours 1`, second | the same 51 | 18 | 16 | 33 grid times skipped |
| `--days 3 --step-hours 1`, third | the same 51 | 0 | 0 | 51 grid times skipped; "Nothing to request." |

In total there are 51 lookup captures (3 + 48) of 47 distinct documents. Four documents were
returned for two consecutive hourly times each (stamps 2026-10-17T18:48:16Z,
2026-10-17T03:37:35Z, 2026-10-16T00:44:19Z and 2026-10-15T21:20:44Z); each is stored once,
with two lookup captures. Every returned stamp is at or before its requested time. There was
no error and no too-many-requests response. The store gained 47 snapshots, 51 captures, 51
`snapshot_lookups` rows and 312,644 measurement rows.

**Live cross-check: `inconclusive:no_overlapping_lookup`.** Two stored live `ibm_fez`
snapshots fall in the backfilled window; the other two (2026-10-10) are older than it. The
check compares a live snapshot with a lookup only when the lookup's requested time G lies in
the live snapshot's covering window `L <= G <= T` (stored stamp to first capture), or when the
lookup returned the same stamp L.

| Live snapshot | L | T | Window `[L, T]` | Next stamp returned by the backfill | L to next stamp |
|---|---|---|---|---|---|
| `01M53QQFQBDDB5W0RXXCZR68YM` | 01:04:01Z | 01:30:54Z | 26 min 53 s | 01:55:06Z | 51 min 5 s |
| `01M53VD2ZQWXPP8FZYKN4SJEEE` | 02:18:24Z | 02:35:08Z | 16 min 44 s | 02:29:35Z | 11 min 11 s |

(All times on 2026-10-17.) No whole hour falls in either window, so no lookup covers a live
capture. Nor does any hourly time fall between a stored stamp and the next document stamp
(about 51 and 11 minutes), so no lookup returned a live document's stamp: the 01:00Z lookup
returned 2026-10-16T23:59:08Z, the 02:00Z lookup 01:55:06Z and the 03:00Z lookup 02:29:35Z.
This is a sampling outcome, not evidence either way.

**Consistency check (offline, item 1 of the review).** For the two `ibm_fez` documents that
both the backfill and M1.5b fetched, the properties hash of the stored backfilled snapshot was
computed through a read-only repository with the verification script's hash
(`hash_json` of the stored, normalized `provider_raw["properties"]`) and compared with the
full hash in the M1.5b output:

| Backfilled snapshot | Stamp | Lookup captures (`requested_before`) | M1.5b line | Hash | Outcome |
|---|---|---|---|---|---|
| `01M58DGGV5N2MFWQBT5ZFR7820` | 2026-10-17T18:48:16Z | 19:00Z, 20:00Z | part 1, 1-day offset | `sha256:e35e65a6bc9689daa1bed212abb36473d2b58b728c6f6a8841dfa4eabb5cda75` | `match` |
| `01M58DP7VDKX0PMA95X7RBAG5G` | 2026-10-17T02:29:35Z | 03:00Z | cross-check `returned_hash` for `01M53VD2ZQWXPP8FZYKN4SJEEE` | `sha256:1696d2291b18473b64fab0549077de24c82b0d2d913cf8c2b67bb83e0533f945` | `match` |

Both are `historical_lookup` snapshots with `configuration: null`. No other stored lookup
document's hash appears in the M1.5b output. Together with M1.5b's 5 of 6 cross-check matches
between lookups and stored live captures, this is the ground-truth evidence: a lookup returns
the same document, byte for byte after normalization, as a live capture or an earlier lookup
of the same stamp, and `qci snapshot backfill` stores it unchanged.

**Observation (calculated from the backfill output; not a publication schedule).** The 47
distinct `ibm_fez` documents are stamped from 2026-10-15T21:20:44Z to 2026-10-17T23:21:10Z.
The 46 intervals between consecutive stamps range from 17 min 22 s to 2 h 16 min 36 s
(quartiles 46 min 16 s, 61 min 21 s and 78 min 3 s); 33 of them are between 40 and 90 minutes.
An hourly grid returns at most one document per hour, so documents superseded within an hour
are not counted, and these are intervals between observed documents. At this rate a daily grid
samples about one document in 23. The store grew by 98,697,216 bytes for 47 documents (about
2.1 MB and 6,652 measurement rows per document, calculated). **M1.5d must choose its sampling
grid and window explicitly, with an estimate of storage size, before any larger backfill.**

**Decision.** The consistency check matches for both documents, so the last M1.5c criterion
is met and M1.5c is done.

## Decision

### 1. Sub-steps and the decision rule

| Sub-step | Content | Who runs it |
|---|---|---|
| **M1.5a** | This ADR and `scripts/verify_historical_calibration.py`. No `src/` change. | Claude, reviewed by the user |
| **M1.5b** | The D21 verification (section 2) on three devices, plus the user's check of IBM's terms and rate limits (section 6). Results recorded in this ADR's Findings. No code. | The user, by hand |
| **M1.5c** | `qci snapshot backfill`, only if M1.5b supports it, narrowed to what it supports. | Claude, after approval |
| **M1.5d** | A research experiment on D27 (and the calibration side of H2), with predictions committed before any backfilled data is analyzed. | Claude and the user |

**Decision rule after M1.5b.** Each device is judged on its own. For a device, the
*verified depth* is the largest offset in the protocol whose request is `honored` and every
smaller offset is `honored` or `inconclusive:no_newer_document`. Only `honored` counts:
`honored_distant`, `non_monotonic`, any `ignored` label and any `raises` label end the chain.

- **Proceed** with M1.5c for every device whose verified depth is at least 30 days, whose
  repeat is `repeat:identical`, and that had no `raises` and no `non_monotonic` outcome in
  part 1 and no `raises` and no `different_document:inconsistent` outcome in part 2.
  Backfill for that device is limited to its verified depth.
- **Narrow** when only some devices qualify, or a device's verified depth is at least 7 but
  under 30 days: M1.5c covers only the qualifying devices, each limited to its verified depth.
  A depth of 7 days is the minimum worth building for.
- **Stop** when no device qualifies (every verified depth is below 7 days, or every device has
  a `repeat:different`, `raises`, `non_monotonic` or `different_document:inconsistent`
  outcome), or when the terms check
  (section 6) does not permit programmatic historical requests at the planned pacing. Then:
  D21 is resolved as "not supported for QCI's use", history stays forward-only, M1.5c is not
  built, and M1.5d is either redesigned on forward captures or dropped, in a separate approved
  step. This is a valid outcome of M1.5, not a defect.
- **Re-run once, never in a loop,** when a device's results are all `inconclusive`. If the
  second run is also inconclusive, that device does not qualify.

A `non_monotonic` outcome disqualifies the device even beyond its verified depth, since the
grid in section 5 assumes that a further-back request never returns a newer document.

The ground-truth cross-check (section 2, part 2) does not change the verified depth, but it
enters the rule:

- `match` and `different_document:lag_consistent` do not disqualify.
- `different_document:inconsistent` disqualifies the device: a lookup as of a capture time
  returned a document that the stored capture rules out.
- If any `different_document:lag_consistent` occurs on a device that qualifies, Findings must
  record, and M1.5c's documentation must state, that backfilled history for that device is
  documents ordered by their provider stamp, not what a user would have seen at a given
  time: a document can be stamped before a time and still have been published after it.

The applied rule, each device's verified depth and the resulting choice are recorded in
Findings at M1.5b before M1.5c starts.

### 2. The D21 verification protocol

`scripts/verify_historical_calibration.py`, protocol `qci.d21.verify.3` (amended at and after
acceptance; versions 1 and 2 were never run):

- **Devices:** `ibm_fez`, `ibm_kingston`, `ibm_marrakesh`, in that order. These are the three
  devices in `FAKE_DEVICE_SOURCES` (ADR 0007).
- **Anchor:** one UTC instant per invocation, the start time truncated to whole seconds,
  printed first. Requested times are `anchor - N days` for N in 1, 7, 30, 90, 180 and 365,
  sent as aware UTC datetimes with a zero offset (see Findings on `local_to_utc`).
- **Hash:** each properties document, returned or stored, is normalized exactly as
  `qci snapshot capture` normalizes it (UTC datetimes, lossless JSON, redaction, through
  `build_captured_calibration`), and its properties part is hashed with `hash_json`. Only the
  hash is kept. Properties only: backfilled snapshots have no configuration (section 3).
- **Pacing:** a pause between requests (default 5 s, minimum 1 s). No retries by QCI; the
  client's own retries on 5xx responses still apply (Findings). The first too-many-requests
  response (HTTP 429, or IBM error code 1202 anywhere in the exception chain) stops the whole
  script, labeled `raises:<Type>:too_many_requests`, with exit code 3.

**Part 1, offsets.** Per device: one current request (`properties(refresh=True)`), then one
request per offset, nearest first, then a **repeat** of the 30-day request with the identical
requested instant: 8 requests per device. With `requested` the requested instant, `returned`
and `current` the two documents, and `floor` the oldest `last_update_date` returned so far for
that device by less distant requests (the current request is the least distant), the outcome
is the first row that applies:

| Outcome | Condition |
|---|---|
| `inconclusive:no_document`, `inconclusive:no_returned_date` | no document, or no returned date |
| `non_monotonic` | the returned `last_update_date` is after `floor`: a further-back request returned a newer document |
| `inconclusive:no_current_date` | the hashes are equal and the current document has no date |
| `inconclusive:no_newer_document` | the hashes are equal, and the current `last_update_date` is itself at or before `requested`: nothing newer was published, so honored and ignored cannot be told apart |
| `ignored` | the hashes are equal, and the current `last_update_date` is after `requested` |
| `ignored:returned_after_requested` | a different document whose `last_update_date` is after `requested` |
| `honored_distant` | a different document whose `last_update_date` is more than 48 hours before `requested` |
| `honored` | a different document whose `last_update_date` is at or before `requested` and within 48 hours of it |
| `raises:<Type>` | the request raised; only the exception's type name is printed |

`honored` therefore requires all four conditions of the amendment: (a) at or before the
requested time, (b) different from the current document, (c) within 48 hours before the
requested time, and (d) no newer than any less distant request's result.

**Repeat:** `repeat:identical` when the second 30-day request returns the same hash as the
first, otherwise `repeat:different`. A different result means the same request does not
return the same content, and lookups on that device cannot be given a stable provenance.

**Part 2, ground-truth cross-check.** The script opens the QCI store once, read-only
(`SqliteSnapshotRepository(read_only=True)`, SQLite `mode=ro`), before any request, and reads
every stored `live_calibration` snapshot of the three devices (newest first capture first, at
most `--max-cross-checks` per device, default 10). Per snapshot, after that device's part 1,
it requests properties as of the snapshot's first `captured_at` and compares the hash of the
returned properties with the hash of the stored `provider_raw["properties"]`. With `L` the
stored document's `last_update_date`, `T` its first `captured_at` (the requested time) and
`R` the returned `last_update_date`, the outcome is the first row that applies:

| Outcome | Condition |
|---|---|
| `inconclusive:no_document` | no document returned |
| `match` | the properties hashes are equal (then `R == L`) |
| `inconclusive:no_returned_date`, `inconclusive:no_stored_date` | `R` or `L` is missing |
| `different_document:lag_consistent` | `L < R <= T`: a document stamped after the stored one and at or before the capture time |
| `different_document:inconsistent` | any other different document: `R < L`, `R == L` with a different hash, or `R > T` |
| `raises:<Type>` | the request raised |

`R > T` is not one of the cases named at acceptance. It is classed as inconsistent, since a
lookup as of `T` returned a document stamped after `T`.

`different_document:lag_consistent` fits publication lag: a document stamped before the
capture time but published after it. M1.3b observed this on `ibm_fez`: a capture at
2026-10-10T01:12:12Z held a document dated 00:19:17Z, and a request minutes later returned a
newer document dated 00:58:58Z, also before the capture (ADR 0005 Findings). A lookup as of
the capture time then returns the later-stamped document, which the capture never saw. It is
recorded with both dates and is never read as evidence that lookups are ignored. A stored
document whose payload was redacted under older rules could also hash differently; the
redaction rules have not changed since M1.3b (`redact.py` was last changed in `10bf573`).

**Output.** One line each for the protocol and anchor, the store's SHA-256 before any
request, the number of stored live snapshots per device, every request, and the store's
SHA-256 at the end. Each request line holds the device, the snapshot ID (part 2 only), the
requested time (or `current`), the returned and stored `last_update_date`, the hashes and the
outcome. Nothing else is printed: no account data, backend version, payload content, path or
error text. The script writes nothing to any QCI store and creates no file. It is
type-checked by the gates and never run by pytest.

The commands, run by the user in zsh from the repository root, are in PLAN.md's M1.5b
section and repeated here:

```bash
mkdir -p ~/qci-m15b
shasum -a 256 ~/.qci-live/qci.db
PYTHONPATH=src .venv/bin/python scripts/verify_historical_calibration.py --account default-ibm-quantum-platform --store "$HOME/.qci-live/qci.db" --pause 5 | tee ~/qci-m15b/d21.txt
shasum -a 256 ~/.qci-live/qci.db
```

The script's own before and after hashes, and the two `shasum` lines, show that the store was
not modified. `scripts/check_historical_calibration.py` (ADR 0005, one request on one device)
is kept as the record of the first observation; this script supersedes it for D21.

### 3. Provenance: a backfilled snapshot is always distinguishable

**Decision: provenance is recorded per capture, the content hash is unchanged, and the
snapshot store moves to `snapshot_db_schema = 2` with one new insert-only table.**

- **Capture records.** `SnapshotCapture` gains `method: Literal["live_capture",
  "historical_lookup"] = "live_capture"` and `requested_before: AwareDatetime | None = None`.
  A validator requires `requested_before` exactly when `method` is `historical_lookup`. The
  new table `snapshot_lookups` (`capture_id` primary key, `requested_before`, `method_version`)
  holds one row per historical capture. A capture with no row is a live capture, which is
  true of every existing row by construction, so no existing row or column changes.
- **Snapshot source.** `SnapshotSource` gains `historical_lookup`: calibration a provider
  published for a real device at an earlier time, returned by a lookup for a requested time.
  A snapshot's `source` records how QCI first obtained that content. `captured_at` stays
  "when QCI first read this content", which for a lookup is the request time, not a
  calibration time; `calibrated_at` is the returned `last_update_date`.
- **No historical configuration.** A lookup stores `provider_raw = {"properties": ...,
  "configuration": null}`. The configuration current at backfill time is not paired with an
  older properties document, since that would mix two times in one record (Findings).
- **Deduplication.** The content hash formula is unchanged (provider, backend name, capture
  options, provider raw). `requested_before` is never put into `capture_options`, so two grid
  points that return the same document produce one snapshot and two lookup captures. A lookup
  and a live capture never share content in practice, since a lookup's configuration is null.
  If they ever did, the snapshot keeps its first `source` and each capture row still says how
  it was obtained.
- **Schema.** `CalibrationSnapshot.schema_version` stays 1: its JSON shape is unchanged and
  only an enum value is added. The store version is a schema change, with an explicit upcast:
  opening a version 1 store for writing creates `snapshot_lookups` and records version 2, and
  changes no existing row. A read-only command on a version 1 store reads every capture as a
  live capture. Store damage detection accepts the version 1 table set (three tables) and the
  version 2 set (four). An older QCI opening a version 2 store reports the other schema
  version, as now. The `runs` table and `DB_SCHEMA_VERSION` are untouched.
- **Validation before storing.** A lookup is stored only if the returned `last_update_date`
  is present and at or before `requested_before`. Otherwise nothing is stored for that
  request, and the invocation stops with an error naming the device and both times.

What existing commands do with a historical snapshot, unchanged in M1.5c:

- `qci snapshot compare-run` returns `not_comparable` at exit 3 (source is not
  `live_calibration`).
- `qci snapshot compare` compares it, with the existing "snapshot sources differ" note when
  the other side is live. Without a configuration, the presence check under
  `--allow-footprint-backend-mismatch` lists every footprint resource as missing, so a
  footprint from a fake run gives `not_comparable`. `elapsed_between_captures` is the
  difference of request times. Both are recorded as D28 in `PLAN.md`.

### 4. Command surface (M1.5c)

```
qci snapshot backfill --backend NAME --days N [--step-hours H] [--max-requests M]
                      [--pause S] [--account ACCOUNT]
```

An explicit, user-run command, and the only networked command besides `qci snapshot
capture`. It rejects `fake_*` names and simulators with exit 2, checks the store before any
network request, and constructs the client only as `QiskitRuntimeService(name=ACCOUNT)`.

### 5. Sampling: a chosen grid of the latest earlier document

A lookup returns the latest document published before the requested time. Backfill
therefore samples history on a grid.

- **Default grid:** one requested time per day at 00:00:00 UTC, newest first, going back
  `--days` days from the most recent past midnight. `--step-hours` changes the spacing
  (minimum 1). Grid times are fixed UTC instants, so a re-run requests the same times.
- **`--days` is capped** at the device's verified depth recorded at M1.5b (section 1), as an
  explicit list in the IBM adapter. A device without an entry is not backfilled.
- **What the grid cannot recover:**
  - documents published and superseded between two grid points (ADR 0005 observed two
    `ibm_fez` documents within one hour);
  - publication times: a document's `last_update_date` can precede its publication (ADR 0005
    Findings), and the grid shows only that the document was the latest at the grid time;
  - configuration history (Findings), so device revisions in qubits, couplings or supported
    instructions are invisible;
  - anything older than the server keeps, or than the device's online date;
  - whether the returned document is what the provider published at that time, or a later
    reprocessing of it.

Each parameter keeps its own provider date, as in every snapshot.

**Note (2026-10-18, M1.5c).** The implemented grid bounds the oldest time by the request time,
not by the latest midnight: grid times are the multiples of `--step-hours` hours since
1970-01-01T00:00Z that are at or before the most recent UTC midnight and no more than `--days`
days before the request. With the default step this gives `--days` UTC midnights, the oldest
`--days - 1` days before the latest midnight, so no requested time is further back than the
verified depth measured from the request. Anchoring the grid at the epoch keeps grid times
fixed instants for any step, which resumability depends on. The cap is applied to `--days`
as specified.

### 6. Pacing, limits and resumability

- **No daemon, scheduler or polling loop.** Each invocation is one bounded run.
- **Cap:** `--max-requests` defaults to 30 and may not exceed 100. The invocation stops at
  the cap and prints how many grid times remain.
- **Pacing:** `--pause` seconds between requests, default 10, minimum 2. Values from the
  terms check below override these defaults before M1.5c is approved.
- **No retries.** The first error stops the invocation, including the first too-many-requests
  response (HTTP 429 or IBM error code 1202). Everything stored before it is kept, since each
  lookup is stored in its own transaction. The client's own retries on 5xx responses
  (Findings) are outside QCI's control and are stated in the command's help.
- **Resumable:** before each request, the command looks for an existing lookup capture with
  the same backend and `requested_before`. If it exists, the grid time is skipped and counts
  against no cap. Re-running the same command continues where the last one stopped.

**IBM terms and rate limits (checked by the user, recorded 2026-10-18, before M1.5c):**

> Documented: job submission is limited to 5 per minute per user (not applicable; QCI submits
> no jobs). No published limit was found for reading properties. A generic too-many-requests
> error exists (code 1202); the script and the M1.5c command stop at the first such error,
> with no retries.
>
> Governing terms: the IBM Quantum service agreement accepted at instance creation; not yet
> reviewed in full (the former quantum.ibm.com/terms page now redirects). Decision
> (2026-10-18): proceed with M1.5c for personal, local research use only. Backfilled data
> stays in the user's local store and is never committed to the repository or
> redistributed. Redistribution of IBM-provided data and commercial use under the Open Plan
> remain open: see D29.

The finding sets no pacing values, so the defaults above apply: `--pause` 10 s (minimum 2)
and `--max-requests` 30 (at most 100).

### 7. What M1.5 does not do

- No analysis claims in product output. QCI stores and displays backfilled documents; it
  does not report trends, drift rates, stability, or whether a device or a fake is suited to
  a workload. Analysis lives in M1.5d's experiment scripts and notes, labeled as research.
- No automatic scheduling, polling, background capture or retries.
- No historical configuration, and no pairing of current configuration with past properties.
- No change to `qci compare`, `qci snapshot compare`, `qci snapshot compare-run`, their
  method versions, or the golden files.
- No backfill for a device without a verified depth, or beyond it.
- No execution on hardware, no change to the run schema, and no new comparison.

### 8. Acceptance criteria

#### M1.5b: verification of D21, run by the user

- [x] The user runs the commands in section 2 (protocol `qci.d21.verify.3`) on the three
      devices. The full output is recorded verbatim in Findings ("D21 verification
      (M1.5b)"), with the anchor time.
- [x] Findings record, per device: each offset's outcome, the returned `last_update_date`,
      whether the repeat is identical, any `honored_distant` or `non_monotonic` outcome, and
      the verified depth.
- [x] Findings record every cross-check outcome with `L`, `R` and `T`, and classify each
      `different_document` as `lag_consistent` or `inconsistent`. Any
      `different_document:inconsistent` disqualifies its device. If any
      `different_document:lag_consistent` occurs on a qualifying device, Findings state that
      backfilled history for that device is documents by stamp time, not what a user would
      have seen at a given time.
- [x] The store hash is identical in the script's `store_sha256_before` and
      `store_sha256_after` lines and in both `shasum` lines.
- [x] If the script stopped at a too-many-requests response, that is recorded, and the run is
      not repeated before the terms check. (It did not occur.)
- [x] The terms-of-service finding completes section 6. Moved by the user on 2026-10-18 to
      a gate before M1.5c, and recorded on 2026-10-18: personal, local research use only (D29).
- [x] The decision rule in section 1 is applied and its result (proceed, narrow or stop, per
      device) is recorded. `PLAN.md` is updated to match: on stop, D21 is resolved, M1.5c is
      removed and M1.5d is marked for redesign or dropped.
- [x] No QCI code changes in M1.5b.

#### M1.5c: `qci snapshot backfill` (only if M1.5b supports it)

- [x] `SnapshotSource.HISTORICAL_LOOKUP`, `SnapshotCapture.method` and
      `SnapshotCapture.requested_before` exist as in section 3, with the validator. The
      committed `ibm_fez` fixture validates unchanged.
- [x] `snapshot_db_schema = 2` with the `snapshot_lookups` table. A test opens a version 1
      store read-only (every capture reads as `live_capture`, nothing is written) and for
      writing (the table is created, the version becomes 2, and every existing row is
      byte-identical). A version 1 table set and a version 2 table set are both accepted;
      any other partial set is `DamagedStoreError`.
- [x] The content hash formula is unchanged. Two grid times returning one document give one
      snapshot and two lookup captures. `requested_before` is not in `capture_options`.
- [x] A lookup stores `configuration: null`. A test asserts that the client's
      `configuration()` is not stored for a lookup.
- [x] Requested times are aware UTC datetimes with a zero offset. A stub test asserts the
      exact `datetime` keyword the client receives under two `TZ` settings.
- [x] A returned `last_update_date` that is missing or after `requested_before` stores
      nothing for that request and stops with exit 1, naming the device and both times.
- [x] The grid is as in section 5 (UTC midnights, newest first, `--step-hours` minimum 1),
      and `--days` above the device's verified depth, or a device with no verified depth,
      exits 2 with nothing requested.
- [x] The first too-many-requests response (HTTP 429, or IBM error code 1202 in the exception
      chain) stops the invocation with exit 1, with nothing retried by QCI and everything
      stored before it kept. A stub test raises it on the third request and asserts two
      stored lookups and three requests.
- [x] `--max-requests` defaults to 30 and is capped at 100. `--pause` defaults to 10 and has
      a minimum of 2, unless the section 6 finding sets other values. A stub test counts the
      requests and the pauses.
- [x] Re-running after a stub error resumes: grid times already stored are skipped without a
      request, and the run completes the rest.
- [x] `fake_*` names and simulators exit 2. The store is checked before any request. The
      client is constructed only as `QiskitRuntimeService(name=ACCOUNT)`, asserted through
      the injected factory. No test constructs the real client or opens a connection.
- [x] `qci snapshot show` prints the source and, for each lookup capture, its
      `requested_before`. `qci snapshots` output for existing stores is unchanged.
- [x] `qci compare`, `qci snapshot compare` and `qci snapshot compare-run` output is
      unchanged for existing inputs, and the golden files are unchanged.
- [x] `docs/architecture.md`, `docs/data-model.md`, README and `CLAUDE.md` describe the
      command and the provenance. Where M1.5b recorded `different_document:lag_consistent`
      for a device, they and `qci snapshot backfill --help` state that its backfilled history
      is documents by stamp time, not what a user would have seen at a given time. All gates
      pass, and the neutral-wording check has no unexplained hit.
- [x] Manual live check by the user: one small backfill (for example `--days 3`) on one
      qualifying device, recorded in Findings, with the store hash changing only through
      the backfill. (2026-10-18, `ibm_fez`; "M1.5c manual live check" in Findings.)

#### M1.5d: research experiment, with predictions pre-registered

**P1-P4 were pre-registered before any historical data was seen** (2026-10-16, at the
acceptance of this ADR). They may be amended only by a dated note in this section, written
before M1.5d collects any backfilled data, and only to fix a design problem (for example a
definition that cannot be computed), never in response to a result. Disclosure: they were
written after the M1.4c live check, which showed fake-to-live `readout_error` ratios of about
7.7 and 15.5 on `ibm_marrakesh` qubits 11 and 13 (ADR 0007 Findings). No backfilled or
historical calibration value had been seen.

Definitions, frozen with the predictions:

- **Data:** the `historical_lookup` snapshots M1.5c stores for a device, within its backfilled
  window. **Distinct documents** are distinct content hashes.
- **Footprint qubits:** the GHZ-star footprints recorded at M1.4c (ADR 0007 Findings):
  `ibm_fez` 136, 141, 142, 143, 144; `ibm_kingston` 138, 149, 150, 151, 152; `ibm_marrakesh`
  10, 11, 12, 13, 18.
- **Minimum data:** a prediction is evaluated on a device only if it has at least 5 distinct
  documents in the window the prediction needs. Otherwise it is "not testable" on that
  device. A prediction whose data the M1.5b outcome does not allow (for example P3 without a
  30-day depth on two devices) is recorded as not testable, not amended.
- **Values:** a parameter value that is unavailable on a document is left out, never set to
  0. Each prediction is reported per device, with no pooling across devices, as supported,
  not supported or not testable.

The predictions:

- **P1 (D27).** For each device, the median over its footprint qubits of the coefficient of
  variation of `T1` (sample standard deviation with n - 1, divided by the mean) across
  distinct documents is at least 0.10.
- **P2 (D27).** For each device, at least one footprint qubit has a maximum-to-minimum ratio
  of `readout_error` across distinct documents of at least 3. A qubit whose minimum is 0 has
  an undefined ratio and does not count.
- **P3 (H2, calibration side only).** For at least two of the three devices, Kendall's tau-b
  between the footprint qubits' `readout_error` on the document returned for the newest grid
  time and on the document returned for the grid time 30 days earlier is below 0.5.
- **P4 (D24).** On every distinct document of every backfilled device, `rz` `gate_error` on
  each footprint qubit is 0, and its date equals the document's `last_update_date` for at
  least 99% of (document, qubit) pairs.

M1.5d cannot test H2 itself, which concerns execution behavior: QCI has no hardware
executions. P3 tests only whether calibration at one time is a stable description of
calibration at another, which is a precondition for H2. The analysis script is committed
before it reads any backfilled data. The values it reports are `calculated`, with methods
and versions; none is presented as a causal claim. Results are research notes, not product
output.

**Note (2026-10-18, design clarification, made before any M1.5d data was collected or
analyzed).** 2026-10-18, before collection: "across distinct documents" in P1 and P2 is
computed over distinct measurements (distinct provider dates of the parameter among distinct
documents), so that a value carried over unchanged is not counted more than once. Thresholds
unchanged. The experiment design is
[docs/experiments/2026-10-calibration-history.md](../experiments/2026-10-calibration-history.md).

**Note (2026-10-18, design clarification, made before any M1.5d data was collected or
analyzed).** 2026-10-18, before collection: unit rule clarified in
[docs/experiments/2026-10-calibration-history.md](../experiments/2026-10-calibration-history.md)
(Change history): a reading is usable without a unit; no unit counts as one unit value in the
`mixed_units` check. Thresholds unchanged.

**Note (2026-10-18, interpretation of P3, made before any M1.5d data was collected or
analyzed).** 2026-10-18, before collection, interpretation only: with 5 untied qubits,
tau-b < 0.5 means at least 3 of 10 pairs discordant. Under a uniformly random relative
ordering, P(tau-b < 0.5) = 106/120 ≈ 0.88 (only 14 of 120 permutations have at most 2
inversions). A 'supported' P3 is therefore weak evidence of rank instability; a 'not
supported' result is the more informative outcome. The analysis report states this
probability next to P3's result. No threshold or marking rule changes.

**Findings (2026-10-19, M1.5d, aggregates only).** Collected by the user on 2026-10-19 with the
design's commands: all 169 dense and 73 sparse grid times on each of the three devices, and no
too-many-requests response. Analyzed once from commit `5ba0d8e` on a clean tree, with the store
unchanged (SHA-256 `9be8d4bd12e9cfac29b3e5f66ab94dcb38ff557ec665becfa790246c6e205b1b` before
and after). Method `qci.m15d.analysis.1`; every number is `calculated`. No parameter value is
recorded, and no backfilled data is committed (section 6, D29). Results, the check that they
contain no value, and the Discussion are in
[docs/experiments/2026-10-calibration-history.md](../experiments/2026-10-calibration-history.md).

| Prediction | `ibm_fez` | `ibm_kingston` | `ibm_marrakesh` | Overall |
|---|---|---|---|---|
| P1 | supported, median T1 CV 0.19 | supported, 0.22 | supported, 0.27 | supported |
| P2 | supported, 5 of 5 qubits | supported, 5 of 5 | supported, 5 of 5 | supported |
| P3 | at or above 0.5, tau-b 0.74 (ties) | below 0.5, 0.40 | at or above 0.5, 0.60 | not supported |
| P4 | supported, 1,065 of 1,065 pairs | supported, 1,130 of 1,130 | supported, 1,110 of 1,110 | supported |

- P3 "not supported" is, by the interpretation note above, the more informative outcome. On
  two of three devices, the 30-day `readout_error` ordering of the footprint has tau-b at or
  above 0.5, which a uniformly random ordering of 5 untied qubits reaches with probability
  14/120. It rests on one time pair per device.
- None of the spreads separates physical change from provider estimation noise (D27). The
  maximum-to-minimum ratios are dominated by minima near zero (sparse `init_error` ratios up to
  9.6e+48), so CV and `d / m` are the robust figures.
- Exploratory, not pre-registered: `T1`, `T2`, `sx` and `cz` are re-measured about daily, while
  `readout_error`, `prob_meas*` and `init_error` are re-measured every 1.3 to 4.9 h on most
  series (D25). `measure` `gate_error` has the same statistics as `readout_error` on every
  footprint series (D22). `cz(a,b)` and `cz(b,a)` have the same statistics. `init_error` is
  present on only 16 of 73 sparse documents (16 of 71 on `ibm_kingston`). One `ibm_kingston`
  sparse lookup returned a document 166.8 h older than its requested time.
- Independent re-fetch (2026-10-20): the sparse sets of all three devices were re-fetched into
  a fresh store, and `verify` against the committed manifest found 225 rows present, 0
  differing, and 501 missing (dense rows not re-fetched). Every covered document, including
  `G_72` (2025-10-24), was reproduced byte for byte (experiment doc, "Data and
  reproducibility").

**Decision.** M1.5d is done, and with it M1.5.

## Consequences

- **Good:** D21 is settled by recorded server responses on three devices before any code
  depends on it, and stopping costs no code.
- **Good:** a backfilled snapshot is distinguishable from a live capture at both the
  snapshot (`source`) and the capture (`method`, `requested_before`) level, with existing rows
  and the content hash unchanged.
- **Cost:** a snapshot store schema change (version 2) with an upcast, and an adapter list of
  verified depths that must be maintained.
- **Known gap:** no configuration history, no publication times, and nothing between grid
  points. Historical snapshots cannot be scoped by a fake run's footprint in `qci snapshot
  compare` (D28).
- **Revisit when:** M1.5b's results are in, IBM changes the properties endpoint or its terms,
  or a provider offers configuration history.
