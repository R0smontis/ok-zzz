Unicode true
!include "MUI2.nsh"
!include "LogicLib.nsh"
!include "FileFunc.nsh"

!define PRODUCT "ok-zzz"
!define UNINSTALL "Software\Microsoft\Windows\CurrentVersion\Uninstall\ok-zzz-standalone"
!ifndef APP_VERSION
  !error "APP_VERSION is required"
!endif
!ifndef ROOT
  !define ROOT "${__FILEDIR__}\.."
!endif

Var InstallMode
Name "ok-zzz"
OutFile "${ROOT}\dist\ok-zzz-windows-x64-setup.exe"
InstallDir "$LOCALAPPDATA\Programs\ok-zzz"
RequestExecutionLevel user
SetCompressor /FINAL zlib
CRCCheck force
!define MUI_ICON "${ROOT}\desktop\windows\runner\resources\app_icon.ico"
!insertmacro MUI_PAGE_DIRECTORY
!insertmacro MUI_PAGE_INSTFILES
!insertmacro MUI_PAGE_FINISH
!insertmacro MUI_UNPAGE_CONFIRM
!insertmacro MUI_UNPAGE_INSTFILES
!insertmacro MUI_LANGUAGE "SimpChinese"

Function .onInit
  SetShellVarContext current
  ${GetParameters} $0
  ClearErrors
  ${GetOptions} $0 "/PORTABLE" $1
  ${If} ${Errors}
    StrCpy $InstallMode "installed"
    ReadRegStr $2 HKCU "${UNINSTALL}" "InstallLocation"
    StrCmp $2 "" +2
    StrCpy $INSTDIR "$2"
  ${Else}
    StrCpy $InstallMode "portable"
  ${EndIf}
FunctionEnd

Section "ok-zzz"
  SetOutPath "$INSTDIR"
  IfFileExists "$INSTDIR\app\*.*" 0 stage
  IfFileExists "$INSTDIR\app\ok-zzz-version.txt" stage
  MessageBox MB_OK|MB_ICONSTOP "请选择空目录或已有的独立版安装目录。" /SD IDOK
  SetErrorLevel 2
  Abort
stage:
  IfFileExists "$INSTDIR\.installing\*.*" busy
  IfFileExists "$INSTDIR\.previous\*.*" busy
  SetOutPath "$INSTDIR\.installing"
  ClearErrors
  File /r "${ROOT}\dist\ok-zzz\*.*"
  IfErrors failed
  SetOutPath "$INSTDIR"
  ExecWait '"$INSTDIR\.installing\ok-zzz.exe" --verify-update' $0
  IfErrors failed
  StrCmp $0 "0" 0 failed
  IfFileExists "$INSTDIR\app\ok-zzz-version.txt" 0 activate
  ClearErrors
  Rename "$INSTDIR\app" "$INSTDIR\.previous"
  IfErrors failed
activate:
  ClearErrors
  Rename "$INSTDIR\.installing" "$INSTDIR\app"
  IfErrors rollback
  IfFileExists "$INSTDIR\.previous\ok-zzz-version.txt" 0 register
  RMDir /r "$INSTDIR\.previous"
register:
  StrCmp $InstallMode "portable" done
  WriteUninstaller "$INSTDIR\uninstall.exe"
  WriteRegStr HKCU "${UNINSTALL}" "DisplayName" "ok-zzz"
  WriteRegStr HKCU "${UNINSTALL}" "DisplayVersion" "${APP_VERSION}"
  WriteRegStr HKCU "${UNINSTALL}" "DisplayIcon" "$INSTDIR\app\ok-zzz.exe"
  WriteRegStr HKCU "${UNINSTALL}" "Publisher" "R0smontis"
  WriteRegStr HKCU "${UNINSTALL}" "InstallLocation" "$INSTDIR"
  WriteRegStr HKCU "${UNINSTALL}" "UninstallString" '"$INSTDIR\uninstall.exe"'
  SetOutPath "$INSTDIR\app"
  CreateShortcut "$SMPROGRAMS\ok-zzz 独立版.lnk" "$INSTDIR\app\ok-zzz.exe"
  CreateShortcut "$DESKTOP\ok-zzz 独立版.lnk" "$INSTDIR\app\ok-zzz.exe"
  Goto done
rollback:
  Rename "$INSTDIR\.previous" "$INSTDIR\app"
failed:
  SetOutPath "$INSTDIR"
  RMDir /r "$INSTDIR\.installing"
busy:
  MessageBox MB_OK|MB_ICONSTOP "安装未完成。请关闭正在运行的助手后重试。" /SD IDOK
  SetErrorLevel 1
  Abort
done:
SectionEnd

Section "Uninstall"
  SetShellVarContext current
  IfFileExists "$INSTDIR\app\ok-zzz-version.txt" 0 refused
  Rename "$INSTDIR\app" "$INSTDIR\.uninstalling"
  IfErrors refused
  RMDir /r "$INSTDIR\.uninstalling"
  Delete "$DESKTOP\ok-zzz 独立版.lnk"
  Delete "$SMPROGRAMS\ok-zzz 独立版.lnk"
  DeleteRegKey HKCU "${UNINSTALL}"
  Delete "$INSTDIR\uninstall.exe"
  RMDir "$INSTDIR"
  Goto done
refused:
  MessageBox MB_OK|MB_ICONSTOP "请关闭助手并检查安装目录。" /SD IDOK
  SetErrorLevel 1
  Abort
done:
SectionEnd
