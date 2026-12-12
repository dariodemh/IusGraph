; Script de Inno Setup para generar LexGraph-Setup.exe (instalador Windows con wizard doble clic y soporte de actualización in-place)
; Compilar con: iscc /DMyAppVersion=0.2.0 installer\lexgraph.iss

#ifndef MyAppVersion
  #define MyAppVersion "0.2.0"
#endif

[Setup]
AppId={{8D6F3E21-4B9A-4F12-9C7A-2B5E8A1D0C44}
AppName=LexGraph Desktop
AppVersion={#MyAppVersion}
AppPublisher=Darío Morales — LexGraph
AppPublisherURL=https://lexgraph.dariomorales.com
AppUpdatesURL=https://github.com/dariodemh/LexGraph/releases/latest
DefaultDirName={autopf}\LexGraph
DefaultGroupName=LexGraph
OutputDir=Output
OutputBaseFilename=LexGraph-Setup-{#MyAppVersion}-win64
Compression=lzma
SolidCompression=yes
WizardStyle=modern
PrivilegesRequired=lowest
CloseApplications=force
RestartApplications=yes

[Languages]
Name: "spanish"; MessagesFile: "compiler:Languages\Spanish.isl"
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "Crear acceso directo en el Escritorio"; GroupDescription: "Accesos directos:"; Flags: checkedonce

[Files]
Source: "..\dist_desktop\LexGraph\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{group}\LexGraph"; Filename: "{app}\LexGraph.exe"
Name: "{group}\Actualizar base LexGraph (Hugging Face)"; Filename: "{app}\LexGraph.exe"; Parameters: "--update"
Name: "{group}\Actualizar LexGraph Desktop (GitHub)"; Filename: "{app}\LexGraph.exe"; Parameters: "--upgrade-app"
Name: "{autodesktop}\LexGraph"; Filename: "{app}\LexGraph.exe"; Tasks: desktopicon

[Run]
Filename: "{app}\LexGraph.exe"; Description: "Abrir LexGraph ahora"; Flags: nowait postinstall skipifsilent
