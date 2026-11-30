Unicode true
!include "MUI2.nsh"
!include "LogicLib.nsh"

!ifndef APP_DIR
  !error "APP_DIR must point to the built application output directory."
!endif
!ifndef STARTUP_SCRIPT
  !error "STARTUP_SCRIPT must point to KafiaNetStartup.ps1."
!endif
!ifndef SERVICE_SCRIPT
  !error "SERVICE_SCRIPT must point to KafiaNetService.ps1."
!endif
!ifndef README_PATH
  !error "README_PATH must point to SelfishNet README.md."
!endif
!ifndef SOURCE_NOTES_PATH
  !error "SOURCE_NOTES_PATH must point to SOURCE-NOTES.md."
!endif
!ifndef OUT_FILE
  !define OUT_FILE "KafiaNet-SelfishNet-Setup.exe"
!endif

Name "KafiaNet SelfishNet"
OutFile "${OUT_FILE}"
InstallDir "$PROGRAMFILES\KafiaNet\SelfishNet"
InstallDirRegKey HKLM "Software\Microsoft\Windows\CurrentVersion\Uninstall\KafiaNetSelfishNet" "InstallLocation"
RequestExecutionLevel admin
SetCompressor /SOLID zlib
SetDatablockOptimize on
ShowInstDetails show
ShowUnInstDetails show

!define PRODUCT_VERSION "1.3.0"
!define PRODUCT_KEY "Software\Microsoft\Windows\CurrentVersion\Uninstall\KafiaNetSelfishNet"

VIProductVersion "1.3.0.0"
VIAddVersionKey "ProductName" "KafiaNet SelfishNet"
VIAddVersionKey "ProductVersion" "${PRODUCT_VERSION}"
VIAddVersionKey "CompanyName" "KafiaNet"
VIAddVersionKey "FileDescription" "KafiaNet SelfishNet Installer"
VIAddVersionKey "FileVersion" "${PRODUCT_VERSION}"

!insertmacro MUI_PAGE_WELCOME
!insertmacro MUI_PAGE_DIRECTORY
!insertmacro MUI_PAGE_INSTFILES
!insertmacro MUI_UNPAGE_CONFIRM
!insertmacro MUI_UNPAGE_INSTFILES
!insertmacro MUI_LANGUAGE "English"

Section "KafiaNet SelfishNet" SEC_MAIN
  SetShellVarContext all
  SetOutPath "$INSTDIR"
  File /r "${APP_DIR}\*.*"
  File /oname=KafiaNetStartup.ps1 "${STARTUP_SCRIPT}"
  File /oname=KafiaNetService.ps1 "${SERVICE_SCRIPT}"
  File /oname=README.md "${README_PATH}"
  File /oname=SOURCE-NOTES.md "${SOURCE_NOTES_PATH}"

  WriteUninstaller "$INSTDIR\Uninstall.exe"

  CreateDirectory "$SMPROGRAMS\KafiaNet SelfishNet"
  CreateShortcut "$SMPROGRAMS\KafiaNet SelfishNet\KafiaNet SelfishNet.lnk" "$INSTDIR\KafiaNetSelfishNet.exe" "" "$INSTDIR\KafiaNetSelfishNet.exe" 0
  CreateShortcut "$SMPROGRAMS\KafiaNet SelfishNet\Uninstall.lnk" "$INSTDIR\Uninstall.exe"

  WriteRegStr HKLM "${PRODUCT_KEY}" "DisplayName" "KafiaNet SelfishNet"
  WriteRegStr HKLM "${PRODUCT_KEY}" "DisplayVersion" "${PRODUCT_VERSION}"
  WriteRegStr HKLM "${PRODUCT_KEY}" "Publisher" "KafiaNet"
  WriteRegStr HKLM "${PRODUCT_KEY}" "InstallLocation" "$INSTDIR"
  WriteRegStr HKLM "${PRODUCT_KEY}" "UninstallString" '"$INSTDIR\Uninstall.exe"'
  WriteRegDWORD HKLM "${PRODUCT_KEY}" "NoModify" 1
  WriteRegDWORD HKLM "${PRODUCT_KEY}" "NoRepair" 1

  DetailPrint "Registering a per-user logon task..."
  ExecWait '"$SYSDIR\WindowsPowerShell\v1.0\powershell.exe" -NoLogo -NoProfile -ExecutionPolicy Bypass -File "$INSTDIR\KafiaNetStartup.ps1" -Mode Install -Executable "$INSTDIR\KafiaNetSelfishNet.exe"' $0
  ${If} $0 != 0
    MessageBox MB_ICONSTOP|MB_OK "Could not register the SelfishNet logon task. Setup will stop."
    Abort
  ${EndIf}

  DetailPrint "Installing the independent Windows packet-engine service..."
  ExecWait '"$SYSDIR\WindowsPowerShell\v1.0\powershell.exe" -NoLogo -NoProfile -ExecutionPolicy Bypass -File "$INSTDIR\KafiaNetService.ps1" -Mode Install -Executable "$INSTDIR\KafiaNetSelfishNetService.exe"' $0
  ${If} $0 != 0
    ExecWait '"$SYSDIR\WindowsPowerShell\v1.0\powershell.exe" -NoLogo -NoProfile -ExecutionPolicy Bypass -File "$INSTDIR\KafiaNetService.ps1" -Mode Remove'
    ExecWait '"$SYSDIR\WindowsPowerShell\v1.0\powershell.exe" -NoLogo -NoProfile -ExecutionPolicy Bypass -File "$INSTDIR\KafiaNetStartup.ps1" -Mode Remove'
    MessageBox MB_ICONSTOP|MB_OK "Could not install the KafiaNet background engine service. Setup will stop."
    Abort
  ${EndIf}
SectionEnd

Section "Uninstall"
  SetShellVarContext all
  IfFileExists "$INSTDIR\KafiaNetService.ps1" removeService removeServiceDone
  removeService:
    ExecWait '"$SYSDIR\WindowsPowerShell\v1.0\powershell.exe" -NoLogo -NoProfile -ExecutionPolicy Bypass -File "$INSTDIR\KafiaNetService.ps1" -Mode Remove' $0
    ${If} $0 != 0
      MessageBox MB_ICONEXCLAMATION|MB_OK "The background engine service could not be removed automatically. Remove KafiaNetSelfishNetEngine from Windows Services before deleting the installation folder."
    ${EndIf}
  removeServiceDone:
  IfFileExists "$INSTDIR\KafiaNetStartup.ps1" removeTask removeTaskDone
  removeTask:
    ExecWait '"$SYSDIR\WindowsPowerShell\v1.0\powershell.exe" -NoLogo -NoProfile -ExecutionPolicy Bypass -File "$INSTDIR\KafiaNetStartup.ps1" -Mode Remove'
  removeTaskDone:
  Delete "$SMPROGRAMS\KafiaNet SelfishNet\KafiaNet SelfishNet.lnk"
  Delete "$SMPROGRAMS\KafiaNet SelfishNet\Uninstall.lnk"
  RMDir "$SMPROGRAMS\KafiaNet SelfishNet"
  DeleteRegKey HKLM "${PRODUCT_KEY}"
  RMDir /r "$INSTDIR"
  ; User settings and the unlock verifier in LocalAppData are intentionally preserved.
SectionEnd
