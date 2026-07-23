# Firmware Drop Folder

Paste your Dell firmware Update Packages (`.EXE` DUPs) downloaded manually from
https://www.dell.com into this folder.

## Rules

- **BIOS and iDRAC only** (per workflow requirements).
- Use the original Dell DUP filenames, e.g.:
  - `BIOS_xxxxx_WN64_2.11.2.EXE`
  - `iDRAC-with-Lifecycle-Controller_Firmware_xxxxx_WN64_7.10.50.10_A00.EXE`
- The skill auto-detects BIOS vs iDRAC from the filename and reads the
  packaged `package.xml` `vendorVersion` to compare against the installed version.
- A DUP is only applied when its packaged version is **higher** than what is
  currently installed. If installed >= file version, it is skipped.

This folder is intentionally tracked but empty. Place files here before running the skill.
