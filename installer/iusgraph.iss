; Script de Inno Setup para generar IusGraph-Setup.exe (instalador Windows con wizard doble clic y soporte de actualización in-place)
; Compilar con: iscc /DMyAppVersion=0.2.0 installer\iusgraph.iss

#ifndef MyAppVersion
  #define MyAppVersion "0.3.3"
#endif

[Setup]
AppId={{8D6F3E21-4B9A-4F12-9C7A-2B5E8A1D0C44}
AppName=IusGraph Desktop
AppVersion={#MyAppVersion}
AppPublisher=Darío Morales — IusGraph
AppPublisherURL=https://iusgraph.dariomorales.com
AppUpdatesURL=https://github.com/dariodemh/IusGraph/releases/latest
DefaultDirName={autopf}\IusGraph
DefaultGroupName=IusGraph
OutputDir=Output
OutputBaseFilename=IusGraph-Setup-{#MyAppVersion}-win64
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
Source: "..\dist_desktop\IusGraph\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{group}\IusGraph"; Filename: "{app}\IusGraph.exe"
Name: "{group}\Actualizar base IusGraph (Hugging Face)"; Filename: "{app}\IusGraph.exe"; Parameters: "--update"
Name: "{group}\Actualizar IusGraph Desktop (GitHub)"; Filename: "{app}\IusGraph.exe"; Parameters: "--upgrade-app"
Name: "{autodesktop}\IusGraph"; Filename: "{app}\IusGraph.exe"; Tasks: desktopicon

[Run]
Filename: "{app}\IusGraph.exe"; Description: "Abrir IusGraph ahora"; Flags: nowait postinstall skipifsilent
