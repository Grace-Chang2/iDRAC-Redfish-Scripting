#!/usr/bin/python3
#
# baseline_readiness_skill.py
#
# Baseline Readiness Skill: a single, reusable automation that orchestrates the
# existing iDRAC-Redfish-Scripting repo scripts to:
#   1.1  Validate iDRAC access (network, credentials, shared directory)
#   1.2  Conditionally update BIOS/iDRAC firmware (only if a newer DUP exists)
#   1.3  Export a BIOS+iDRAC "golden reference" System Configuration Profile (SCP)
#   2    Iterate 1.2 -> 1.3, capped at max_iterations (hard cap 3)
#
# This is an ORCHESTRATOR. It shells out to the battle-tested repo scripts rather
# than re-implementing Redfish calls:
#   - GetIdracLcSystemAttributesREDFISH.py              (attribute read / validation)
#   - DeviceFirmwareMultipartUploadCheckVersionREDFISH.py (version-check + update)
#   - ExportSystemConfigurationLocalREDFISH.py            (golden reference export)
#
# NOTE: The wrapped scripts call sys.exit(0) even on failure, so success/failure
# is determined by parsing their stdout for "- FAIL" / "- ERROR" markers.
#
# _version_ = 1.0
#

import argparse
import glob
import logging
import os
import platform
import subprocess
import sys
import time

from datetime import datetime, timezone

try:
    import requests
    import warnings
    warnings.filterwarnings("ignore")
    REQUESTS_AVAILABLE = True
except ImportError:
    REQUESTS_AVAILABLE = False


# --------------------------------------------------------------------------- #
# Paths and constants
# --------------------------------------------------------------------------- #
SKILL_DIR = os.path.dirname(os.path.abspath(__file__))
REPO_ROOT = os.path.dirname(SKILL_DIR)
REDFISH_PYTHON_DIR = os.path.join(REPO_ROOT, "Redfish Python")

ATTRIBUTES_SCRIPT = os.path.join(REDFISH_PYTHON_DIR, "GetIdracLcSystemAttributesREDFISH.py")
FIRMWARE_SCRIPT = os.path.join(REDFISH_PYTHON_DIR, "DeviceFirmwareMultipartUploadCheckVersionREDFISH.py")
EXPORT_SCRIPT = os.path.join(REDFISH_PYTHON_DIR, "ExportSystemConfigurationLocalREDFISH.py")

HARD_ITERATION_CAP = 3
FAILURE_MARKERS = ("- FAIL", "- ERROR")

logging.basicConfig(format="%(message)s", stream=sys.stdout, level=logging.INFO)
log = logging.getLogger("baseline_readiness")


# --------------------------------------------------------------------------- #
# Helpers
# --------------------------------------------------------------------------- #
class SkillError(Exception):
    """Raised on any non-recoverable workflow failure."""


def banner(title):
    line = "=" * 78
    log.info("\n%s\n%s\n%s", line, title, line)


def run_script(script_path, script_args, cwd=None, timeout=None):
    """Run a repo script, stream+capture its output, return combined text.

    The wrapped scripts exit 0 regardless of success, so callers must inspect
    the returned text for failure markers.
    """
    cmd = [sys.executable, script_path] + script_args
    log.info("- INFO, executing: %s", " ".join(os.path.basename(c) if c == script_path else c for c in cmd))
    try:
        proc = subprocess.run(
            cmd,
            cwd=cwd,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            universal_newlines=True,
            timeout=timeout,
        )
    except subprocess.TimeoutExpired as exc:
        captured = exc.output or ""
        log.error(captured)
        raise SkillError("Script %s exceeded timeout of %s seconds" % (os.path.basename(script_path), timeout))
    output = proc.stdout or ""
    # Echo wrapped script output so the operator/agent sees full detail.
    for raw_line in output.splitlines():
        log.info("    | %s", raw_line)
    return output


def output_failed(output):
    return any(marker in output for marker in FAILURE_MARKERS)


def ping_host(ip):
    ping_flag = "-n" if platform.system().lower() == "windows" else "-c"
    rc = subprocess.call(
        ["ping", ping_flag, "3", ip],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    return rc == 0


# --------------------------------------------------------------------------- #
# Step 1.1 - Validate System Access
# --------------------------------------------------------------------------- #
def validate_environment(firmware_dir, output_dir):
    banner("Phase 0: Pre-flight environment validation")
    for script in (ATTRIBUTES_SCRIPT, FIRMWARE_SCRIPT, EXPORT_SCRIPT):
        if not os.path.isfile(script):
            raise SkillError("Required repo script not found: %s" % script)
        log.info("- PASS, found repo script: %s", os.path.basename(script))

    if not REQUESTS_AVAILABLE:
        raise SkillError("Python 'requests' module is required. Install with: pip3 install requests")
    log.info("- PASS, Python 'requests' module available")

    if not os.path.isdir(firmware_dir):
        raise SkillError("Firmware directory does not exist: %s" % firmware_dir)
    log.info("- PASS, firmware directory present: %s", firmware_dir)

    os.makedirs(output_dir, exist_ok=True)
    if not os.access(output_dir, os.W_OK):
        raise SkillError("Output directory is not writable: %s" % output_dir)
    log.info("- PASS, golden reference output directory writable: %s", output_dir)


def validate_system_access(idrac_ip, idrac_username, idrac_password, verify_cert=False):
    banner("Step 1.1: Validate System Access")

    log.info("- INFO, checking network reachability to %s", idrac_ip)
    if not ping_host(idrac_ip):
        raise SkillError("iDRAC %s is not reachable on the network (ping failed)" % idrac_ip)
    log.info("- PASS, iDRAC %s is reachable", idrac_ip)

    log.info("- INFO, validating credentials via Redfish")
    url = "https://%s/redfish/v1/Managers/iDRAC.Embedded.1?$select=Model,FirmwareVersion" % idrac_ip
    try:
        resp = requests.get(url, verify=verify_cert, auth=(idrac_username, idrac_password), timeout=30)
    except requests.exceptions.RequestException as exc:
        raise SkillError("Unable to connect to iDRAC Redfish API: %s" % exc)
    if resp.status_code == 401:
        raise SkillError("Authentication failed (401). Check iDRAC username/password and privileges.")
    if resp.status_code != 200:
        raise SkillError("Unexpected Redfish status code %s during credential validation." % resp.status_code)
    data = resp.json()
    log.info("- PASS, authenticated. Model: %s, iDRAC FW: %s",
             data.get("Model", "unknown"), data.get("FirmwareVersion", "unknown"))

    # Use the named attribute script as an additional access sanity check.
    output = run_script(ATTRIBUTES_SCRIPT,
                        ["-ip", idrac_ip, "-u", idrac_username, "-p", idrac_password,
                         "--group-name", "idrac"],
                        timeout=300)
    if output_failed(output):
        raise SkillError("GetIdracLcSystemAttributes access check reported a failure.")
    log.info("- PASS, attribute read access confirmed")
    log.info("\n- OUTPUT: Validated system access ready for workflow execution")


# --------------------------------------------------------------------------- #
# Step 1.2 - Update Firmware (conditional)
# --------------------------------------------------------------------------- #
def classify_dup(filename):
    name = filename.lower()
    if "idrac" in name:
        return "iDRAC"
    if "bios" in name:
        return "BIOS"
    return None


def extract_version(filename):
    """Extract version number from DUP filename (e.g., '1.1.3' from BIOS_8W40R_WN64_1.1.3.EXE)."""
    import re
    match = re.search(r'_WN64_([\d.]+)', filename)
    if match:
        version_str = match.group(1).split('_')[0]  # Handle suffixes like _02
        parts = version_str.split('.')
        try:
            return tuple(int(p) for p in parts if p)
        except ValueError:
            return (0, 0, 0)
    return (0, 0, 0)  # Default if version not found


def discover_firmware_files(firmware_dir):
    dups = []
    for path in glob.glob(os.path.join(firmware_dir, "*")):
        if not os.path.isfile(path):
            continue
        if not path.lower().endswith(".exe"):
            continue
        component = classify_dup(os.path.basename(path))
        if component is None:
            log.warning("- WARNING, skipping unrecognized DUP (not BIOS/iDRAC): %s", os.path.basename(path))
            continue
        dups.append((component, path))
    # Sort by version number to ensure incremental updates
    dups.sort(key=lambda x: extract_version(os.path.basename(x[1])))
    return dups


def update_firmware(idrac_ip, idrac_username, idrac_password, firmware_dir, auto_reboot=True):
    banner("Firmware Update: compare and conditionally update BIOS/iDRAC")
    dups = discover_firmware_files(firmware_dir)
    if not dups:
        log.info("- INFO, no BIOS/iDRAC DUPs found in %s, nothing to update", firmware_dir)
        return 0

    updates_applied = 0
    for component, path in dups:
        log.info("\n- INFO, processing %s DUP: %s", component, os.path.basename(path))
        script_args = ["-ip", idrac_ip, "-u", idrac_username, "-p", idrac_password,
                       "--location", path]
        if auto_reboot:
            script_args.append("--reboot")
        # Firmware updates + reboot can take a long time; allow up to 90 minutes.
        output = run_script(FIRMWARE_SCRIPT, script_args, timeout=5400)

        if output_failed(output):
            raise SkillError("Firmware update failed for %s (%s)" % (component, os.path.basename(path)))

        if "update will NOT be applied" in output:
            log.info("- INFO, %s already at/above DUP version, skipped", component)
        elif "successfully marked completed" in output or "completed in" in output:
            log.info("- PASS, %s firmware update applied", component)
            updates_applied += 1
        else:
            # Job created but final state ambiguous; treat conservatively as applied.
            log.info("- INFO, %s update job processed (no explicit skip detected)", component)
            updates_applied += 1
        # Allow the iDRAC to stabilize between component updates.
        time.sleep(15)

    log.info("\n- OUTPUT: Firmware update phase complete. Updates applied: %s", updates_applied)
    return updates_applied


# --------------------------------------------------------------------------- #
# SCP Diff Generation
# --------------------------------------------------------------------------- #
def parse_scp_attributes(path):
    """Parse Name/Value attribute pairs out of an SCP XML file (commented-out
    attributes, i.e. those matching factory default, are included too)."""
    import re
    with open(path, "r", encoding="utf-8", errors="ignore") as fh:
        content = fh.read()
    attrs = {}
    for match in re.finditer(r'<Attribute Name="([^"]+)">(.*?)</Attribute>', content, re.DOTALL):
        name, value = match.group(1).strip(), match.group(2).strip()
        attrs[name] = value
    return attrs


def generate_diff_report(previous_path, current_path, output_dir, idrac_ip, label):
    """Compare two SCP exports and write a human-readable diff report."""
    previous_attrs = parse_scp_attributes(previous_path)
    current_attrs = parse_scp_attributes(current_path)

    added = sorted(set(current_attrs) - set(previous_attrs))
    removed = sorted(set(previous_attrs) - set(current_attrs))
    changed = sorted(
        name for name in (set(current_attrs) & set(previous_attrs))
        if previous_attrs[name] != current_attrs[name]
    )

    timestamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    diff_name = "diff_%s_%s.txt" % (idrac_ip.replace(".", "-"), timestamp)
    diff_path = os.path.join(output_dir, diff_name)

    with open(diff_path, "w", encoding="utf-8") as fh:
        fh.write("SCP Diff Report (%s)\n" % label)
        fh.write("Previous: %s\n" % os.path.basename(previous_path))
        fh.write("Current:  %s\n" % os.path.basename(current_path))
        fh.write("=" * 78 + "\n\n")

        fh.write("Changed attributes (%d):\n" % len(changed))
        for name in changed:
            fh.write("  %s: %r -> %r\n" % (name, previous_attrs[name], current_attrs[name]))

        fh.write("\nAdded attributes (%d):\n" % len(added))
        for name in added:
            fh.write("  %s: %r\n" % (name, current_attrs[name]))

        fh.write("\nRemoved attributes (%d):\n" % len(removed))
        for name in removed:
            fh.write("  %s: %r\n" % (name, previous_attrs[name]))

    total_diffs = len(added) + len(removed) + len(changed)
    log.info("- PASS, diff report generated (%d changed, %d added, %d removed): %s",
              len(changed), len(added), len(removed), diff_path)
    if total_diffs == 0:
        log.info("- INFO, no attribute differences detected between %s and %s",
                  os.path.basename(previous_path), os.path.basename(current_path))
    return diff_path


# --------------------------------------------------------------------------- #
# Step 1.3 - Export Golden Reference SCP
# --------------------------------------------------------------------------- #
def export_golden_reference(idrac_ip, idrac_username, idrac_password, output_dir, components, label):
    banner("Export Golden Reference SCP (%s)" % label)

    before = set(glob.glob(os.path.join(output_dir, "*_export.xml")))
    # Export script writes <date>_export.xml into its CWD; run it inside output_dir.
    output = run_script(EXPORT_SCRIPT,
                        ["-ip", idrac_ip, "-u", idrac_username, "-p", idrac_password,
                         "--target", components],
                        cwd=output_dir,
                        timeout=900)
    if output_failed(output):
        raise SkillError("SCP export reported a failure.")

    after = set(glob.glob(os.path.join(output_dir, "*_export.xml")))
    new_files = sorted(after - before, key=os.path.getmtime)
    if not new_files:
        raise SkillError("SCP export did not produce an output file in %s" % output_dir)
    raw_file = new_files[-1]

    # Validate file integrity.
    if os.path.getsize(raw_file) == 0:
        raise SkillError("Exported SCP file is empty: %s" % raw_file)
    with open(raw_file, "r", encoding="utf-8", errors="ignore") as fh:
        content = fh.read()
    if "<SystemConfiguration" not in content:
        raise SkillError("Exported file does not contain a valid SystemConfiguration profile: %s" % raw_file)

    timestamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    golden_name = "golden_%s_%s.xml" % (idrac_ip.replace(".", "-"), timestamp)
    golden_path = os.path.join(output_dir, golden_name)
    os.rename(raw_file, golden_path)
    log.info("- PASS, golden reference validated and saved: %s", golden_path)
    log.info("\n- OUTPUT: Golden reference file containing %s configuration", components)
    return golden_path


# --------------------------------------------------------------------------- #
# Orchestration
# --------------------------------------------------------------------------- #
def run_skill(args):
    shared_dir = os.path.abspath(args.shared_directory_path)
    firmware_dir = os.path.join(shared_dir, "firmware_files")
    output_dir = os.path.join(shared_dir, "golden_reference")
    components = args.components
    max_iterations = min(args.max_iterations, HARD_ITERATION_CAP)
    auto_reboot = not args.schedule_only

    start = datetime.now()

    # Phase 0 + Step 1.1
    validate_environment(firmware_dir, output_dir)
    validate_system_access(args.idrac_ip, args.idrac_username, args.idrac_password)

    # Step 1.2 + 1.3 (baseline)
    baseline_updates = update_firmware(args.idrac_ip, args.idrac_username, args.idrac_password,
                                       firmware_dir, auto_reboot=auto_reboot)
    previous_golden = export_golden_reference(args.idrac_ip, args.idrac_username, args.idrac_password,
                                              output_dir, components, label="baseline")

    # Step 2: iterate based on number of updates applied in Step 1 (capped)
    iterations = min(baseline_updates, max_iterations)
    banner("Step 2: Iterative firmware update + export (planned iterations: %s)" % iterations)
    for i in range(1, iterations + 1):
        log.info("\n- INFO, Step 2 iteration %s of %s", i, iterations)
        applied = update_firmware(args.idrac_ip, args.idrac_username, args.idrac_password,
                                  firmware_dir, auto_reboot=auto_reboot)
        if applied == 0:
            log.info("- INFO, no newer firmware remaining to apply, stopping iterations early")
            break
        current_golden = export_golden_reference(args.idrac_ip, args.idrac_username, args.idrac_password,
                                                  output_dir, components, label="iteration %s" % i)
        generate_diff_report(previous_golden, current_golden, output_dir,
                             args.idrac_ip, label="previous export vs iteration %s" % i)
        previous_golden = current_golden

    elapsed = str(datetime.now() - start)[0:7]
    banner("Baseline Readiness Skill COMPLETED in %s" % elapsed)


def build_parser():
    parser = argparse.ArgumentParser(
        description="Baseline Readiness Skill: validate iDRAC access, conditionally update "
                    "BIOS/iDRAC firmware, and export a BIOS+iDRAC golden reference SCP.")
    parser.add_argument("--idrac-ip", dest="idrac_ip", required=True,
                        help="iDRAC IP address for the target server")
    parser.add_argument("--idrac-username", dest="idrac_username", required=True,
                        help="iDRAC username")
    parser.add_argument("--idrac-password", dest="idrac_password", required=True,
                        help="iDRAC password")
    parser.add_argument("--shared-directory-path", dest="shared_directory_path",
                        default=SKILL_DIR,
                        help="Shared directory containing firmware_files/ (input) and "
                             "golden_reference/ (output). Default: skill directory.")
    parser.add_argument("--components", dest="components", default="IDRAC,BIOS",
                        help="Components to export. Locked to BIOS+iDRAC per requirements. "
                             "Default: IDRAC,BIOS")
    parser.add_argument("--max-iterations", dest="max_iterations", type=int, default=3,
                        help="Maximum firmware update/export iterations (hard cap 3). Default: 3")
    parser.add_argument("--schedule-only", dest="schedule_only", action="store_true",
                        help="Schedule firmware updates without auto-reboot (applied on next "
                             "manual reboot). Default is auto-reboot.")
    return parser


def main():
    args = build_parser().parse_args()
    try:
        run_skill(args)
    except SkillError as exc:
        log.error("\n- FAIL, %s", exc)
        sys.exit(1)
    except KeyboardInterrupt:
        log.error("\n- FAIL, interrupted by user")
        sys.exit(1)


if __name__ == "__main__":
    main()
