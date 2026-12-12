# Empaqueta LexGraph Desktop para Windows (PyInstaller) y genera LexGraph-Setup.exe si Inno Setup (iscc) está instalado.
$ErrorActionPreference = "Stop"

Write-Host "1. Verificando PyInstaller en .venv..."
.\.venv\Scripts\python.exe -m pip install --quiet pyinstaller

Write-Host "2. Construyendo binario portátil en dist_desktop\LexGraph..."
.\.venv\Scripts\pyinstaller.exe `
    --noconfirm `
    --clean `
    --onedir `
    --name "LexGraph" `
    --distpath "dist_desktop" `
    --workpath "build\pyinstaller" `
    --paths "src" `
    scripts\lexgraph_desktop.py

$iscc = Get-Command iscc -ErrorAction SilentlyContinue
if ($iscc) {
    Write-Host "3. Compilando wizard instalador con Inno Setup..."
    & $iscc.Source "installer\lexgraph.iss"
    Write-Host "Instalador generado en installer\Output\"
} else {
    Write-Host "3. [AVISO] Inno Setup (iscc) no está instalado localmente."
    Write-Host "   Binario listo en dist_desktop\LexGraph\LexGraph.exe."
    Write-Host "   Para el wizard .exe, instala Inno Setup (winget install JRSoftware.InnoSetup) o usa GitHub Actions (release-installers.yml)."
}
