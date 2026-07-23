# Baseline Readiness Skill — Implementation Plan

A single, reusable automation that prepares a Dell PowerEdge server for
configuration comparison: validate access, update BIOS/iDRAC firmware if newer
packages are available, and export a BIOS+iDRAC "golden reference" System
Configuration Profile (SCP). Designed to be invoked by an agent or a user.

---

## 1. Skill Parameters

| Parameter | Required | Default | Description |
|-----------|----------|---------|-------------|
| `idrac_ip` | yes | — | iDRAC IP address of the target server |
| `idrac_username` | yes | — | iDRAC username |
| `idrac_password` | yes | — | iDRAC password |
| `shared_directory_path` | no | `./` | Shared dir holding firmware DUPs (`firmware_files/`) and SCP output (`golden_reference/`) |
| `components` | no | `BIOS,IDRAC` | Components to export (locked to BIOS + iDRAC per requirements) |
| `max_iterations` | no | `3` | Max firmware-update/export iterations (hard cap 3) |

---

## 2. Reused Repository Scripts (NOT reinvented)

The skill is an **orchestrator** that shells out to existing, battle-tested
repo scripts rather than re-implementing Redfish calls.

| Purpose | Script | Mode used |
|---------|--------|-----------|
| Read current attribute state (validation + sanity) | `Redfish Python/GetIdracLcSystemAttributesREDFISH.py` | `--group-name idrac` / `system` |
| Export SCP golden reference (BIOS+iDRAC) | `Redfish Python/ImportSystemConfigurationProfileCsvFileREDFISH.py` | `--export --target IDRAC,BIOS` |
| Firmware version-check + conditional update | `Redfish Python/DeviceFirmwareMultipartUploadCheckVersionREDFISH.py` | `--location <DUP> --reboot` |

> NOTE: The firmware script is the **third** script flagged in chat. It is
> required because the two originally named scripts cannot perform firmware
> updates. Pending your confirmation.

---

## 3. Architecture

```
BaselineReadinessSkill/
├── baseline_readiness_skill.py     # orchestrator (to be built after confirmation)
├── IMPLEMENTATION_PLAN.md          # this file
├── WORKFLOW.md                     # step-by-step runtime workflow
├── firmware_files/                 # << paste BIOS/iDRAC .EXE DUPs here
│   └── README.md
└── golden_reference/               # << exported SCP XML files land here
    └── .gitkeep
```

The orchestrator wraps each repo script via `subprocess`, captures output,
parses PASS/FAIL, and enforces validation, retries, and the iteration cap.

---

## 4. Execution Phases

### Phase 0 — Parameter & Environment Validation (fail fast)
- Verify `shared_directory_path`, `firmware_files/`, `golden_reference/` exist (create output dir if missing).
- Confirm the three repo scripts are present and Python 3 + `requests` available.

### Step 1.1 — Validate System Access
- Ping `idrac_ip` for network reachability.
- Authenticate via a lightweight Redfish GET (or `GetIdracLcSystemAttributesREDFISH.py`) to confirm credentials/privileges.
- Confirm read/write access to the shared directory.
- Any failure → abort immediately with a clear message.

### Step 1.2 — Update Firmware (conditional)
- Enumerate `.EXE` DUPs in `firmware_files/`; classify BIOS vs iDRAC by filename.
- For each: extract packaged `package.xml` `vendorVersion`, compare to installed version (handled inside the firmware script's check-version logic).
- If file version > installed → apply update (`--reboot`), monitor job, handle reboot/stabilization, timeouts, and retries.
- If installed >= file version → skip.
- Track how many updates were actually applied → drives Step 2 iteration count.

### Step 1.3 — Export Golden Reference SCP
- Run the SCP export filtered to `IDRAC,BIOS`, XML format.
- Save to `golden_reference/` with a timestamped name (e.g. `golden_<ip>_<UTC>.xml`).
- Validate the file exists, is non-empty, and contains `<SystemConfiguration`.

### Step 2 — Iterative Firmware Update + Export
- Repeat the 1.2 → 1.3 cycle.
- Iteration count = number of updates applied in Step 1, **capped at `max_iterations` (max 3)**.
- After each successful firmware iteration, export a fresh golden reference file.
- Stop early when no newer firmware remains to apply.

---

## 5. Error Handling & Validation

- **Fail fast** on access/credential/directory errors before any change.
- **Idempotent firmware**: never re-applies same-or-lower versions.
- **Timeouts/retries**: inherited from the firmware script (connection-loss retry, 30-min job timeout) plus an orchestrator-level guard.
- **File integrity**: every exported SCP is verified before being accepted as golden reference.
- **Structured logging**: each phase prints `PASS`/`FAIL`/`INFO`; non-zero exit on failure for agent consumption.

---

## 6. Open Questions (need your confirmation)
1. Include `DeviceFirmwareMultipartUploadCheckVersionREDFISH.py` as the 3rd script for firmware updates? (Required to satisfy Steps 1.2 / 2.)
2. Confirm "import system config local csv" = `ImportSystemConfigurationProfileCsvFileREDFISH.py` used in `--export` mode for the golden reference.
3. Golden reference format: XML (recommended for SCP) — OK?
4. Should the skill auto-`--reboot` for firmware, or schedule and require a manual reboot?
