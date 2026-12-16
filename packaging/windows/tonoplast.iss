; Inno Setup 6 installer script for Tonoplast Desktop (Windows x64)
; Invoked by CI: ISCC.exe /DMyAppVersion=0.3.3 packaging\windows\tonoplast.iss

#ifndef MyAppVersion
  #define MyAppVersion "0.3.7"
#endif

[Setup]
AppId={{8D7B2B5C-2D92-4E4B-8B7E-44E2D15A1F91}
AppName=Tonoplast
AppVersion={#MyAppVersion}
AppPublisher=Tonoplast Labs
AppPublisherURL=https://tonoplast-labs.github.io/
AppSupportURL=https://github.com/tonoplast-labs/tonoplast/issues
AppUpdatesURL=https://github.com/tonoplast-labs/tonoplast/releases
DefaultDirName={localappdata}\Programs\Tonoplast
DefaultGroupName=Tonoplast
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
CloseApplications=yes
RestartApplications=no
LicenseFile=..\..\LICENSE
OutputDir=..\..\dist
OutputBaseFilename=tonoplast-desktop-windows-x64-setup
Compression=lzma2/ultra64
SolidCompression=yes
WizardStyle=modern
#ifexist "..\..\build\tonoplast.ico"
SetupIconFile=..\..\build\tonoplast.ico
#endif
UninstallDisplayIcon={app}\Tonoplast.exe

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"

[Files]
Source: "..\..\dist\Tonoplast\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{autoprograms}\Tonoplast"; Filename: "{app}\Tonoplast.exe"
Name: "{autodesktop}\Tonoplast"; Filename: "{app}\Tonoplast.exe"; Tasks: desktopicon

[Run]
Filename: "{app}\Tonoplast.exe"; Description: "{cm:LaunchProgram,Tonoplast}"; Flags: nowait postinstall skipifsilent
