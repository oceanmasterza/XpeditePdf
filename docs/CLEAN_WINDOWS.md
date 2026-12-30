# Clean Windows acceptance probe

**Clean OS verification pending.** The [standalone PowerShell script](../packaging/installer/Verify-CleanWindows.ps1) needs only built-in Windows components. Use a fresh disposable Windows 10 x64 VM and a separate Windows 11 x64 VM. Keep the interactive desktop unlocked and the VM offline. Use a standard user in stock 64-bit Windows PowerShell 5.1. Record the clean image revision, runtime inventory and scaling before testing. Do not install developer tools or optional language packs first.

Copy the reviewed script, XpeditePdf-Setup.exe, XpeditePdf-portable.zip and XpeditePdf-samples-REVISION.zip into a local folder. Obtain all three SHA-256 values independently from a trusted release record. These engineering packages are unsigned. Follow local execution policy. No policy changes, registration or file associations are required.

~~~powershell
Set-Location -LiteralPath C:\Acceptance
.\Verify-CleanWindows.ps1 -Artifacts C:\Acceptance -Build REVISION -SetupSha256 SETUP_HASH -PortableSha256 PORTABLE_HASH -SamplesSha256 SAMPLES_HASH
~~~

Use the exact revision string from the sample ZIP filename. Replace the hash placeholders with 64 hexadecimal characters each. The script checks both the delivered files and private copies, then validates every extracted payload against the portable manifest. Silent setup targets a random per-user folder with spaces. The unregistered marker and uninstall binary must match before uninstallation.

The probe starts Reader and Editor from each payload. In each process it checks the synthetic report title, searches for AZ-1203, verifies the single match on page 2 and the enabled scrolling control, then requires a normal exit and unchanged document hash. It checks the expected uninstall entry, Start menu folder, default install path and selected PDF handler values at each deployment boundary.

The console prints the local evidence folder under %LOCALAPPDATA%. Retain events.jsonl and verified-manifest.json with the image inventory. Only a final PASS counts. An unexpected file, altered payload, link, timeout or any other failure blocks a pass. Record the failure and revert the VM snapshot. Avoid manual recursive cleanup. Use an external timeout for a stalled UI Automation provider.

This probes a silent per-user installation and application startup. It does not test interactive setup, registration, crash recovery, rendered pixel accuracy, printing, optional pack installation, publisher authenticity or all Windows registry activity.

## Rehearsal on the development PC

29 December 2026. Windows 11 Pro x64 build 22631. Standard user, Windows PowerShell 5.1. The first rehearsal opened and searched all four application instances and uninstalled successfully. The final inventory detected a copy of the NSIS uninstaller in the isolated temp profile. Verified its exact SHA-256 against the installed uninstaller and removed only the 276 individually checked scratch files. The script now checks the temporary name pattern and binary digest before allowing cleanup.

Second rehearsal on 78c3c3a passed. All four applications opened the report, found AZ-1203 on page two and exited normally. The handler checks matched. Both distributions matched the payload inventory, and all 276 scratch files were verified before removal. See build/accept-host-78c3c3a.log, build/accept-host2-78c3c3a.log and build/acceptance-78c3c3a. This script was developed after the source archive was built. No clean image, upgrade or registration tested.

Windows Sandbox is absent. The current non-admin account cannot query application-specific Hyper-V guests. There is no test OS image in the repository. No elevation or system feature changes requested. A disposable Windows 10 and Windows 11 test environment remains necessary.
On ec8dc63 the same probe passed on the development PC using the hashes from [the test report](TEST_RESULTS.md). Both apps found the expected code in each distribution and exited with code 0. The uninstaller digest and all 279 scratch files checked out before cleanup. See build/accept-host-ec8dc63.log and build/acceptance-ec8dc63. Clean image testing remains outstanding.
The 45d8fe1 developer rehearsal on 29 December used the same built-in PowerShell procedure and the [three package hashes](TEST_RESULTS.md). Four app runs, search checks, a temporary install and removal, unchanged handlers and 280 scratch file checks passed. See build/accept-host-45d8fe1.log and build/acceptance-45d8fe1. No clean Windows image was available.
