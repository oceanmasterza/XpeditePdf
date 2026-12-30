Unicode true
RequestExecutionLevel user
ManifestSupportedOS all
SetCompressor /SOLID zlib
CRCCheck force
AllowSkipFiles off
SetOverwrite off
Name "XpeditePdf Reader and Editor"
OutFile "XpeditePdf-Setup.exe"
InstallDir "$LOCALAPPDATA\Programs\XpeditePdf"
BrandingText "Private engineering build"
ShowInstDetails show
ShowUninstDetails show

!include MUI2.nsh
!include FileFunc.nsh
!include WinVer.nsh
!include x64.nsh
!include payload.nsh

!define KEY "Software\Microsoft\Windows\CurrentVersion\Uninstall\XpeditePdf-Engineering"
!define SHORTCUTS "$SMPROGRAMS\XpeditePdf (engineering)"
!define MARKER ".xpeditepdf.ini"
!define MUI_WELCOMEPAGE_TITLE "Install XpeditePdf Reader and Editor"
!define MUI_WELCOMEPAGE_TEXT "This private engineering build installs both applications for your Windows account. It leaves the default PDF application unchanged.$\r$\n$\r$\nChoose a new folder. To replace an earlier build, uninstall it first. Keep your documents in a separate folder."
!define MUI_FINISHPAGE_TEXT "Open Reader or Editor from the Start menu. Use copies of test documents.$\r$\n$\r$\nFor offline help, open HELP.html in the installation folder."
; The interactive finish page uses the Windows file association only on request.
!define MUI_FINISHPAGE_SHOWREADME "$INSTDIR\HELP.html"
!define MUI_FINISHPAGE_SHOWREADME_TEXT "Open offline help in my browser"
!define MUI_FINISHPAGE_SHOWREADME_NOTCHECKED
!insertmacro MUI_PAGE_WELCOME
!insertmacro MUI_PAGE_DIRECTORY
!insertmacro MUI_PAGE_INSTFILES
!insertmacro MUI_PAGE_FINISH
!insertmacro MUI_UNPAGE_CONFIRM
!insertmacro MUI_UNPAGE_INSTFILES
!insertmacro MUI_LANGUAGE "English"

Var Stage
Var Target
Var PathToCheck
Var Expected
Var Digest
Var Integrate
Var Failed

!macro Fail MESSAGE
    MessageBox MB_OK|MB_ICONSTOP "${MESSAGE}" /SD IDOK
    SetErrorLevel 1
    Abort
!macroend

; Hash a read-only mapping with Windows SHA-256. Reject inaccessible files,
; links and files larger than the 32-bit installer can map. No shell or PATH.
!macro FileChecks PREFIX
Function ${PREFIX}Fingerprint
    StrCpy $Digest ""
    StrCpy $0 $PathToCheck
    System::Call 'kernel32::GetFileAttributesW(w r0)i.r1'
    IntOp $1 $1 & 0x410
    StrCmp $1 0 0 done
    System::Call 'kernel32::CreateFileW(w r0,i 0x80000000,i 1,p 0,i 3,i 0,p 0)p.r1'
    StrCmp $1 -1 done
    System::Call 'kernel32::GetFileSizeEx(p r1,*l .r2)i.r3'
    StrCmp $3 0 close_file
    System::Int64Op $2 > 2147483647
    Pop $3
    StrCmp $3 1 close_file
    StrCmp $2 0 0 map
    StrCpy $Digest "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855"
    Goto close_file
  map:
    System::Call 'kernel32::CreateFileMappingW(p r1,p 0,i 2,i 0,i 0,p 0)p.r3'
    StrCmp $3 0 close_file
    System::Call 'kernel32::MapViewOfFile(p r3,i 4,i 0,i 0,p 0)p.r4'
    StrCmp $4 0 close_map
    System::Alloc 32
    Pop $5
    StrCmp $5 0 release
    System::Call 'crypt32::CryptHashCertificate2(w "SHA256",i 0,p 0,p r4,i r2,p r5,*i 32)i.r6'
    StrCmp $6 0 free_hash
    System::Call 'crypt32::CryptBinaryToStringW(p r5,i 32,i 0x4000000C,w .r7,*i 65)i.r6'
    StrCmp $6 0 free_hash
    StrCpy $Digest $7
  free_hash:
    System::Free $5
  release:
    System::Call 'kernel32::UnmapViewOfFile(p r4)'
  close_map:
    System::Call 'kernel32::CloseHandle(p r3)'
  close_file:
    System::Call 'kernel32::CloseHandle(p r1)'
  done:
FunctionEnd

Function ${PREFIX}RemoveIfOwned
    IfFileExists "$PathToCheck" 0 done
    Call ${PREFIX}Fingerprint
    StrCmp $Digest "" error
    StrCmp $Digest $Expected 0 changed
    ClearErrors
    Delete "$PathToCheck"
    IfErrors error done
  changed:
    DetailPrint "Preserved changed file $PathToCheck"
    Return
  error:
    StrCpy $Failed 1
  done:
FunctionEnd
!macroend
!insertmacro FileChecks ""
!insertmacro FileChecks "un."

!macro InstallShortcut APP
    StrCpy $PathToCheck "${SHORTCUTS}\XpeditePdf ${APP}.lnk"
    IfFileExists "$PathToCheck" registration_failed
    ClearErrors
    CreateShortcut "$PathToCheck" "$INSTDIR\${APP}.exe"
    IfErrors registration_failed
    Call Fingerprint
    StrCmp $Digest "" registration_failed
    ClearErrors
    WriteINIStr "$INSTDIR\${MARKER}" "Shortcuts" "${APP}" "$Digest"
    IfErrors registration_failed
!macroend

!macro RemoveShortcut APP
    ReadINIStr $Expected "$INSTDIR\${MARKER}" "Shortcuts" "${APP}"
    StrCpy $PathToCheck "${SHORTCUTS}\XpeditePdf ${APP}.lnk"
    Call un.RemoveIfOwned
!macroend

Function .onInit
    ${IfNot} ${IsNativeAMD64}
        !insertmacro Fail "This build requires Windows x64."
    ${EndIf}
    ${IfNot} ${AtLeastWin10}
        !insertmacro Fail "This build requires Windows 10 or later."
    ${EndIf}
    SetShellVarContext current
    StrCpy $Integrate 0
    ; Silent installations are isolated and never register or add shortcuts.
    IfSilent isolated
    ReadRegStr $0 HKCU "${KEY}" "InstallLocation"
    StrCmp $0 "" 0 conflict
    ReadRegStr $0 HKCU "${KEY}" "DisplayName"
    StrCmp $0 "" 0 conflict
    IfFileExists "${SHORTCUTS}\XpeditePdf Reader.lnk" conflict
    IfFileExists "${SHORTCUTS}\XpeditePdf Editor.lnk" conflict
    StrCpy $Integrate 1
    Return
  conflict:
    !insertmacro Fail "An installation or its shortcuts already exist. Uninstall it before continuing."
  isolated:
    ; NSIS ignores /D when quoted. Never fall back to the profile in tests.
    StrCmp $INSTDIR "$LOCALAPPDATA\Programs\XpeditePdf" 0 +2
    Abort
FunctionEnd

Function .onInstFailed
    ; Only clean a staging folder this process created successfully.
    StrCmp $Stage "" done
    StrCpy $Target $Stage
    SetOutPath "$TEMP"
    !insertmacro RemovePayload ""
    Delete "$Target\Uninstall.exe"
    Delete "$Target\${MARKER}"
    RMDir "$Target"
  done:
FunctionEnd

Section "XpeditePdf Reader and Editor"
    StrLen $0 $INSTDIR
    IntCmp $0 ${MAX_ROOT} length_ok length_ok too_long
  too_long:
    !insertmacro Fail "Choose a shorter installation path."
  length_ok:
    IfFileExists "$INSTDIR" conflict
    ${GetParent} "$INSTDIR" $0
    ClearErrors
    CreateDirectory "$0"
    IfErrors unavailable
    GetTempFileName $1 "$0"
    IfErrors unavailable
    Delete "$1"
    System::Call 'kernel32::CreateDirectoryW(w r1,p 0)i.r2'
    StrCmp $2 0 unavailable
    StrCpy $Stage $1
    !insertmacro InstallPayload
    SetOutPath "$Stage"
    ClearErrors
    WriteUninstaller "$Stage\Uninstall.exe"
    IfErrors bad_payload
    StrCpy $PathToCheck "$Stage\Uninstall.exe"
    Call Fingerprint
    StrCmp $Digest "" bad_payload
    ClearErrors
    WriteINIStr "$Stage\${MARKER}" "Build" "Manifest" "${ID}"
    WriteINIStr "$Stage\${MARKER}" "Build" "Uninstaller" "$Digest"
    WriteINIStr "$Stage\${MARKER}" "Build" "Registered" "$Integrate"
    IfErrors bad_payload
    SetOutPath "$TEMP"
    ClearErrors
    Rename "$Stage" "$INSTDIR"
    IfErrors unavailable
    StrCpy $Stage ""
    StrCmp $Integrate 1 0 done
    SetOutPath "$INSTDIR"
    ClearErrors
    WriteRegStr HKCU "${KEY}" "InstallLocation" "$INSTDIR"
    WriteRegStr HKCU "${KEY}" "DisplayName" "XpeditePdf (engineering)"
    WriteRegStr HKCU "${KEY}" "DisplayIcon" "$INSTDIR\Reader.exe"
    WriteRegStr HKCU "${KEY}" "UninstallString" '"$INSTDIR\Uninstall.exe"'
    WriteRegDWORD HKCU "${KEY}" "NoModify" 1
    WriteRegDWORD HKCU "${KEY}" "NoRepair" 1
    CreateDirectory "${SHORTCUTS}"
    IfErrors registration_failed
    !insertmacro InstallShortcut "Reader"
    !insertmacro InstallShortcut "Editor"
    Goto done
  conflict:
    !insertmacro Fail "Choose a new installation folder. Existing folders are never overwritten."
  unavailable:
    !insertmacro Fail "Could not create the installation folder. Check permissions and free space."
  bad_payload:
    !insertmacro Fail "Could not verify the installed files. Check disk space and try again."
  registration_failed:
    !insertmacro Fail "Files installed, but Windows registration failed. Run Uninstall.exe in the chosen folder before retrying."
  done:
SectionEnd

Function un.CheckDirectory
    StrCpy $0 $PathToCheck
    System::Call 'kernel32::GetFileAttributesW(w r0)i.r1'
    StrCmp $1 -1 missing
    IntOp $1 $1 & 0x410
    IntCmp $1 16 missing
    !insertmacro Fail "An application folder was replaced by a file or a link. Restore it before uninstalling."
  missing:
FunctionEnd

Section "Uninstall"
    SetShellVarContext current
    StrCpy $Target $INSTDIR
    StrCpy $PathToCheck $Target
    Call un.CheckDirectory
    ReadINIStr $0 "$INSTDIR\${MARKER}" "Build" "Manifest"
    StrCmp $0 "${ID}" 0 mismatch
    ReadINIStr $Integrate "$INSTDIR\${MARKER}" "Build" "Registered"
    ReadINIStr $Expected "$INSTDIR\${MARKER}" "Build" "Uninstaller"
    StrCpy $PathToCheck "$INSTDIR\Uninstall.exe"
    Call un.Fingerprint
    StrCmp $Digest "" mismatch
    StrCmp $Digest $Expected 0 mismatch
    !insertmacro CheckDirectories
    StrCpy $Failed 0
    !insertmacro RemovePayload "un."
    StrCmp $Failed 1 locked
    StrCmp $Integrate 1 0 finish
    ReadRegStr $0 HKCU "${KEY}" "InstallLocation"
    StrCmp $0 "$INSTDIR" 0 finish
    StrCpy $PathToCheck "${SHORTCUTS}"
    Call un.CheckDirectory
    !insertmacro RemoveShortcut "Reader"
    !insertmacro RemoveShortcut "Editor"
    StrCmp $Failed 1 locked
    RMDir "${SHORTCUTS}"
    DeleteRegValue HKCU "${KEY}" "DisplayName"
    DeleteRegValue HKCU "${KEY}" "DisplayIcon"
    DeleteRegValue HKCU "${KEY}" "UninstallString"
    DeleteRegValue HKCU "${KEY}" "NoModify"
    DeleteRegValue HKCU "${KEY}" "NoRepair"
    DeleteRegValue HKCU "${KEY}" "InstallLocation"
    DeleteRegKey /ifempty HKCU "${KEY}"
  finish:
    Delete "$INSTDIR\${MARKER}"
    Delete "$INSTDIR\Uninstall.exe"
    RMDir "$INSTDIR"
    Goto done
  mismatch:
    !insertmacro Fail "This uninstaller cannot verify the installation. No files have been removed."
  locked:
    !insertmacro Fail "Some files are still in use. Close XpeditePdf Reader and Editor and rerun this uninstaller."
  done:
SectionEnd
