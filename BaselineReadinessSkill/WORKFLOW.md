# Baseline Readiness Skill — Runtime Workflow

End-to-end flow the skill executes once invoked. Each box maps to a repo script
or an orchestrator-level check.

```
INVOKE: baseline_readiness_skill.py \
    --idrac-ip <ip> --idrac-username <user> --idrac-password <pw> \
    --shared-directory-path ./ \
    --components BIOS,IDRAC \
    --max-iterations 3
```

---

## Phase 0 — Pre-flight (orchestrator)
1. Validate required params present.
2. Resolve paths: `firmware_files/` (input), `golden_reference/` (output).
3. Verify the 3 repo scripts exist and Python/`requests` available.
   - FAIL → exit, nothing changed.

## Step 1.1 — Validate System Access
1. `ping <idrac_ip>` → network reachable?
2. Auth check via Redfish GET / `GetIdracLcSystemAttributesREDFISH.py --group-name idrac`.
3. Verify shared directory is readable/writable.
   - Any FAIL → abort with clear message.
   - PASS → "Validated system access ready for workflow execution".

## Step 1.2 — Update Firmware (conditional, first pass)
1. List `.EXE` DUPs in `firmware_files/`; classify BIOS vs iDRAC.
2. For each DUP, call:
   `DeviceFirmwareMultipartUploadCheckVersionREDFISH.py -ip .. -u .. -p .. --location firmware_files/<DUP> --reboot`
   - Script compares packaged version vs installed.
   - file > installed → update, monitor job, reboot, stabilize.
   - installed >= file → skip.
3. Record `updates_applied` count.

## Step 1.3 — Export Golden Reference SCP
1. Call:
   `ImportSystemConfigurationProfileCsvFileREDFISH.py -ip .. -u .. -p .. --export --target IDRAC,BIOS`
2. Move/rename output to `golden_reference/golden_<ip>_<UTC>.xml`.
3. Validate: file exists, non-empty, contains `<SystemConfiguration`.
   - PASS → golden reference established.

## Step 2 — Iterative Update + Export
```
iterations = min(updates_applied_in_step1, max_iterations, 3)
for i in 1..iterations:
    run Step 1.2 (firmware re-check + conditional update)
    if no newer firmware applied: break
    run Step 1.3 (export new golden reference -> timestamped file)
```
- Produces an updated golden reference after each firmware iteration.

---

## Outputs
- `golden_reference/golden_<ip>_<timestamp>.xml` (one per successful export).
- Console log with PASS/FAIL per step; non-zero exit code on failure.

## Notes
- Firmware DUPs are downloaded manually from dell.com and pasted into `firmware_files/`.
- Target server identified solely by `idrac_ip`.
- Proactive: catches config drift before it reaches customer environments.
```
