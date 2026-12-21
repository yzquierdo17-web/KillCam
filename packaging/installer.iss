; Killcam installer (Inno Setup 6). Built by .github/workflows/build.yml
#ifndef AppVersion
  #define AppVersion "3.4.0"
#endif

[Setup]
CloseApplications=force
RestartApplications=no
AppId={{60E8BD16-37B6-44BB-8740-E46639CF5121}
AppName=Killcam
AppVersion={#AppVersion}
AppVerName=Killcam {#AppVersion}
AppPublisher=yzquierdo17
DefaultDirName={autopf}\Killcam
DefaultGroupName=Killcam
DisableProgramGroupPage=yes
OutputDir=..\dist
OutputBaseFilename=KillcamSetup-{#AppVersion}
SetupIconFile=killcam.ico
UninstallDisplayIcon={app}\Killcam.exe
Compression=lzma2/ultra64
SolidCompression=yes
WizardStyle=modern
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
PrivilegesRequiredOverridesAllowed=dialog
ChangesAssociations=yes

[Tasks]
Name: "desktopicon"; Description: "Create a &desktop shortcut"; GroupDescription: "Shortcuts:"
Name: "assoc"; Description: "Open .killcam project files with Killcam"; GroupDescription: "File types:"

[Files]
Source: "..\dist\Killcam\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{group}\Killcam"; Filename: "{app}\Killcam.exe"
Name: "{group}\Uninstall Killcam"; Filename: "{uninstallexe}"
Name: "{autodesktop}\Killcam"; Filename: "{app}\Killcam.exe"; Tasks: desktopicon

[Registry]
Root: HKA; Subkey: "Software\Classes\.killcam"; ValueType: string; ValueName: ""; ValueData: "Killcam.Project"; Flags: uninsdeletevalue; Tasks: assoc
Root: HKA; Subkey: "Software\Classes\Killcam.Project"; ValueType: string; ValueName: ""; ValueData: "Killcam Project"; Flags: uninsdeletekey; Tasks: assoc
Root: HKA; Subkey: "Software\Classes\Killcam.Project\DefaultIcon"; ValueType: string; ValueName: ""; ValueData: "{app}\Killcam.exe,0"; Tasks: assoc
Root: HKA; Subkey: "Software\Classes\Killcam.Project\shell\open\command"; ValueType: string; ValueName: ""; ValueData: """{app}\Killcam.exe"" ""%1"""; Tasks: assoc

[Run]
Filename: "{app}\Killcam.exe"; Description: "Launch Killcam"; Flags: nowait postinstall skipifsilent
; in-app auto-update runs the installer silently: start Killcam again afterwards
Filename: "{app}\Killcam.exe"; Flags: nowait runasoriginaluser; Check: WizardSilent
