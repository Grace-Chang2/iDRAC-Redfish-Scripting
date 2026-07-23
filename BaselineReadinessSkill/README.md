# Baseline Readiness Skill

A single, reusable automation that prepares a Dell PowerEdge server for
configuration comparison. It validates iDRAC access, conditionally updates
BIOS/iDRAC firmware, and exports a BIOS+iDRAC "golden reference" System
Configuration Profile (SCP).

It is an **orchestrator** built on top of three existing repo scripts in
`../Redfish Python/`:

| Phase | Wrapped script |
|-------|----------------|
| Access validation | `GetIdracLcSystemAttributesREDFISH.py` |
| Firmware version-check + update | `DeviceFirmwareMultipartUploadCheckVersionREDFISH.py` |
| Golden reference SCP export | `ImportSystemConfigurationProfileCsvFileREDFISH.py` (`--export`) |

See `IMPLEMENTATION_PLAN.md` and `WORKFLOW.md` for full detail.

## Setup

```bash
pip3 install -r requirements.txt
```

## Usage

1. Download BIOS and/or iDRAC firmware `.EXE` DUPs from https://www.dell.com.
2. Paste them into `firmware_files/`.
3. Run:

```bash
python3 baseline_readiness_skill.py \
    --idrac-ip 192.168.0.120 \
    --idrac-username root \
    --idrac-password calvin \
    --shared-directory-path . \
    --components IDRAC,BIOS \
    --max-iterations 3
```

Golden reference SCP files are written to `golden_reference/` as
`golden_<ip>_<UTC-timestamp>.xml`.

### Parameters

| Flag | Default | Description |
|------|---------|-------------|
| `--idrac-ip` | required | iDRAC IP address |
| `--idrac-username` | required | iDRAC username |
| `--idrac-password` | required | iDRAC password |
| `--shared-directory-path` | skill dir | Holds `firmware_files/` + `golden_reference/` |
| `--components` | `IDRAC,BIOS` | Components exported (locked to BIOS+iDRAC) |
| `--max-iterations` | `3` | Firmware update/export iterations (hard cap 3) |
| `--schedule-only` | off | Schedule firmware without auto-reboot |

## Workflow

- **Phase 0** – validate scripts, `requests`, directories.
- **Step 1.1** – ping + Redfish auth + shared-dir write check (fail fast).
- **Step 1.2** – for each BIOS/iDRAC DUP, update only if version differs; auto-reboot + stabilize.
- **Step 1.3** – export BIOS+iDRAC SCP, validate integrity, save as golden reference.
- **Step 2** – repeat 1.2→1.3, iterations = `min(updates_applied, max_iterations, 3)`, stop early when nothing newer remains.

## Notes / Known behavior

- The wrapped scripts always `exit(0)`, so this skill parses their stdout for
  `- FAIL` / `- ERROR` markers to detect failures.
- The firmware script applies an update when the DUP version **differs** from
  installed (and skips when identical). It does not independently block a
  lower-version DUP, so only place intended (newer) DUPs in `firmware_files/`.
