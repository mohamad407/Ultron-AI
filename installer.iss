[Setup]
AppName=ULTRON
AppVersion=1.0
AppPublisher=Mohamad Asihf
DefaultDirName={autopf}\ULTRON
DefaultGroupName=ULTRON
OutputDir=Output
OutputBaseFilename=ULTRON-Setup
Compression=lzma2
SolidCompression=yes
PrivilegesRequired=lowest
UninstallDisplayIcon={app}\ULTRON.exe

[Files]
Source: "dist\ULTRON\*"; DestDir: "{app}"; Flags: recursesubdirs createallsubdirs ignoreversion

[Icons]
Name: "{group}\ULTRON"; Filename: "{app}\ULTRON.exe"
Name: "{group}\Uninstall ULTRON"; Filename: "{uninstallexe}"

[UninstallDelete]
Type: files; Name: "{userstartup}\ULTRON.bat"

[Run]
Filename: "{app}\ULTRON.exe"; Description: "Start ULTRON now"; Flags: nowait postinstall skipifsilent