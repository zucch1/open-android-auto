# Proto Stream Validator

Capture-based protobuf regression gate for `oaa/**/*.proto` changes.

## Purpose

Given a recorded non-media AA capture, this tool decodes frames with the current
protobuf schema and compares normalized output to a committed baseline.

- `validate` mode: fails on any diff
- `--bless` mode: explicitly rewrites baseline (requires `--reason`)

## Capture Format

Input capture is JSONL (`analysis/captures/non_media/*.jsonl`), one frame per line:

- `ts_ms`
- `direction` (`Phone->HU` or `HU->Phone`)
- `channel_id`
- `message_id`
- `message_name`
- `payload_hex`

Include `service_type` when available. This selects the negotiated service
even when its channel number overlaps a legacy AV assignment. Without it, a
frame that also lacks a known message name is unmapped, because channel numbers
are negotiated per session. The validator
skips raw AV media, named AV acknowledgments and AV IDs without published
payloads. A hex message name is usable when the numeric mapping is known.

Wire data the schema does not describe is listed in a row's `unknown_fields`,
as dotted paths at any nesting depth. An unlisted proto2 enum value appears as
`field=value`. The baselines lock this list, so a newly seen unknown field fails
validation until the schema is extended or the baseline is blessed.

A missing proto2 required field fails decoding. Navigation message `0x8008`
uses the `VehicleEnergyForecastMessage` wrapper. Its optional
`vehicle_energy_forecast` bytes decode to a nested object when present.

## Usage

Validate against baseline:

```bash
PYTHONPATH=. python3 analysis/tools/proto_stream_validator/run.py \
  --capture analysis/captures/non_media/active-navigation.converted.jsonl \
  --baseline analysis/baselines/non_media/active-navigation.normalized.json
```

Bless intentional schema changes:

```bash
PYTHONPATH=. python3 analysis/tools/proto_stream_validator/run.py \
  --capture analysis/captures/non_media/active-navigation.converted.jsonl \
  --baseline analysis/baselines/non_media/active-navigation.normalized.json \
  --bless \
  --reason "intentional proto update for <message>"
```

## Requirements

- `protoc` in `PATH`
- Python protobuf runtime (`google.protobuf`)

Install the repository test dependencies before running the capture suite.

## Smoke / Tests

Tool tests:

```bash
PYTHONPATH=. pytest analysis/tools/proto_stream_validator/tests -v
```

CLI help:

```bash
PYTHONPATH=. python3 analysis/tools/proto_stream_validator/run.py --help
```
