[Setup]
AppName=Jahad KML Organizer
AppVersion=1.0.0
DefaultDirName={autopf}\JahadKMLOrganizer
DefaultGroupName=Jahad KML Organizer
OutputDir=installer_output
OutputBaseFilename=JahadKMLOrganizer_Setup_v1.0.0
Compression=lzma
SolidCompression=yes
ArchitecturesInstallIn64BitMode=x64compatible

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "Create a &desktop shortcut"; GroupDescription: "Additional icons:"

[Files]
Source: "dist\JahadKMLOrganizer\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{group}\Jahad KML Organizer"; Filename: "{app}\JahadKMLOrganizer.exe"
Name: "{autodesktop}\Jahad KML Organizer"; Filename: "{app}\JahadKMLOrganizer.exe"; Tasks: desktopicon

[Run]
Filename: "{app}\JahadKMLOrganizer.exe"; Description: "Launch Jahad KML Organizer"; Flags: nowait postinstall skipifsilent