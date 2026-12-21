; Inno Setup script for BARD-setup.exe (#132). Unsigned: Windows SmartScreen warns once
; ("More info" -> "Run anyway"); README.md explains it.
; Built by .github/workflows/installers.yml after PyInstaller made dist\pyinstaller\BARD:
;   iscc /DAppVersion=0.1.0 packaging\windows\bard.iss
; Installs for this user only (no administrator prompt) and adds a Start menu entry and a
; desktop shortcut. Uninstalling keeps the saved coursework (~\BARD) and settings.

#ifndef AppVersion
  #define AppVersion "0.1.0"
#endif

[Setup]
AppId={{6F1C8E0A-3B2D-4C59-9E7A-BA5D0C132A01}
AppName=BARD
AppVersion={#AppVersion}
AppPublisher=CptS 322 BARD team
DefaultDirName={localappdata}\Programs\BARD
DefaultGroupName=BARD
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
OutputDir=..\..\dist
OutputBaseFilename=BARD-setup
SetupIconFile=..\bard.ico
UninstallDisplayIcon={app}\BARD.exe
Compression=lzma2
SolidCompression=yes
WizardStyle=modern

[Tasks]
Name: "desktopicon"; Description: "Put a BARD shortcut on the desktop"; Flags: checkedonce

[Files]
Source: "..\..\dist\pyinstaller\BARD\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{group}\BARD"; Filename: "{app}\BARD.exe"
Name: "{userdesktop}\BARD"; Filename: "{app}\BARD.exe"; Tasks: desktopicon

[Run]
Filename: "{app}\BARD.exe"; Description: "Open BARD now"; Flags: nowait postinstall skipifsilent
