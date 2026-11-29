<#
.SYNOPSIS
    Windows Bootstrapper for Laboratory Chemical Safety System (LCSS).
    Checks/installs uv + Python 3.12, creates isolated .venv, installs dependencies,
    and creates Desktop / Start Menu shortcuts launching without a console window.
#>
param(
    [string]$InstallDir = "$env:LOCALAPPDATA\LCSS",
    [switch]$InstallOllama
)

$ErrorActionPreference = "Stop"
$ProgressPreference = "SilentlyContinue"
[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
Write-Host "=== GEMS Laboratory Chemical Safety System (GLCSS) Setup ===" -ForegroundColor Cyan

$SourceRoot = Split-Path -Parent $PSScriptRoot
if (-not (Test-Path $InstallDir)) {
    New-Item -ItemType Directory -Path $InstallDir -Force | Out-Null
}

# Step 1: Locate or install portable uv
$UvExe = Get-Command uv -ErrorAction SilentlyContinue | Select-Object -ExpandProperty Source
if (-not $UvExe) {
    $LocalUv = Join-Path $InstallDir "bin\uv.exe"
    if (-not (Test-Path $LocalUv)) {
        Write-Host "[1/4] 正在下載獨立版 uv 套件管理器..." -ForegroundColor Yellow
        $BinDir = Join-Path $InstallDir "bin"
        New-Item -ItemType Directory -Path $BinDir -Force | Out-Null
        $env:UV_INSTALL_DIR = $BinDir
        Invoke-RestMethod https://astral.sh/uv/install.ps1 | Invoke-Expression
    }
    $UvExe = $LocalUv
}
Write-Host "[1/4] uv 就緒: $UvExe" -ForegroundColor Green

# Step 2: Ensure Python 3.12 via uv
Write-Host "[2/4] 檢查 / 安裝 Python 3.12..." -ForegroundColor Yellow
& $UvExe python install 3.12

# Step 3: Create isolated .venv and install dependencies
$VenvDir = Join-Path $SourceRoot ".venv"
$VenvPython = Join-Path $VenvDir "Scripts\python.exe"
if (-not (Test-Path $VenvPython)) {
    Write-Host "[3/4] 建立獨立虛擬環境 (.venv)..." -ForegroundColor Yellow
    & $UvExe venv --python 3.12 --clear $VenvDir
    if ($LASTEXITCODE -ne 0) { throw "建立虛擬環境失敗" }
}

Write-Host "[3/4] 安裝 GLCSS 專案依賴套件..." -ForegroundColor Yellow
Push-Location $SourceRoot
try {
    $Wheelhouse = Join-Path $SourceRoot "wheelhouse"
    if (Test-Path $Wheelhouse) {
        & $UvExe pip install --python $VenvPython --no-index --find-links $Wheelhouse -e .
    } else {
        & $UvExe pip install --python $VenvPython -e .
    }
    if ($LASTEXITCODE -ne 0) { throw "安裝依賴套件失敗" }
} finally {
    Pop-Location
}

# Step 4: Create Desktop shortcut pointing to launch.vbs (silent pythonw)
Write-Host "[4/4] 建立桌面捷徑..." -ForegroundColor Yellow
$WshShell = New-Object -ComObject WScript.Shell
$DesktopPath = [Environment]::GetFolderPath("Desktop")
$Shortcut = $WshShell.CreateShortcut((Join-Path $DesktopPath "勤思實驗室藥品安全管理系統(GLCSS).lnk"))
$Shortcut.TargetPath = "wscript.exe"
$Shortcut.Arguments = "`"$(Join-Path $SourceRoot 'installer\launch.vbs')`""
$Shortcut.WorkingDirectory = $SourceRoot
$Shortcut.IconLocation = (Join-Path $SourceRoot "data\icons\app_icon.ico")
$Shortcut.Description = "勤思實驗室藥品安全管理系統(GLCSS)"
$Shortcut.Save()

# Step 5 (Optional): Install Ollama and pull gemma4:e2b if requested
if ($InstallOllama) {
    $LogFile = Join-Path $PSScriptRoot "ollama_install.log"
    Write-Host "[5/5] Checking/Installing Ollama (Local AI) and model gemma4:e2b..." -ForegroundColor Yellow
    function Find-OllamaExe {
        $cmd = Get-Command ollama -ErrorAction SilentlyContinue | Select-Object -ExpandProperty Source
        if ($cmd -and (Test-Path $cmd)) { return $cmd }
        $c1 = Join-Path $env:LOCALAPPDATA "Programs\Ollama\ollama.exe"
        if (Test-Path $c1) { return $c1 }
        $c2 = Join-Path $env:ProgramFiles "Ollama\ollama.exe"
        if (Test-Path $c2) { return $c2 }
        return $null
    }

    try {
        $OllamaExe = Find-OllamaExe

        if (-not $OllamaExe) {
            $WingetExe = Get-Command winget -ErrorAction SilentlyContinue | Select-Object -ExpandProperty Source
            if ($WingetExe) {
                Write-Host "  Installing Ollama via winget..." -ForegroundColor Yellow
                & $WingetExe install -e --id Ollama.Ollama --silent --accept-package-agreements --accept-source-agreements 2>&1 | Tee-Object -FilePath $LogFile -Append
                Start-Sleep -Seconds 3
                $OllamaExe = Find-OllamaExe
            }
        }

        if (-not $OllamaExe) {
            Write-Host "  Downloading OllamaSetup.exe (~1.95 GB)..." -ForegroundColor Yellow
            $OllamaSetup = Join-Path $env:TEMP "OllamaSetup.exe"
            $CurlExe = Get-Command curl.exe -ErrorAction SilentlyContinue | Select-Object -ExpandProperty Source
            if ($CurlExe) {
                & $CurlExe -L --fail --progress-bar -o $OllamaSetup "https://ollama.com/download/OllamaSetup.exe"
                if ($LASTEXITCODE -ne 0) { throw "curl.exe download failed with exit code $LASTEXITCODE" }
            } else {
                Invoke-WebRequest -Uri "https://ollama.com/download/OllamaSetup.exe" -OutFile $OllamaSetup -UseBasicParsing
            }
            Write-Host "  Running OllamaSetup.exe silently..." -ForegroundColor Yellow
            $proc = Start-Process -FilePath $OllamaSetup -ArgumentList "/VERYSILENT", "/NORESTART" -Wait -PassThru
            "OllamaSetup exit code: $($proc.ExitCode)" | Out-File -FilePath $LogFile -Append -Encoding utf8
            Remove-Item $OllamaSetup -Force -ErrorAction SilentlyContinue

            for ($i = 0; $i -lt 15 -and -not $OllamaExe; $i++) {
                Start-Sleep -Seconds 1
                $OllamaExe = Find-OllamaExe
            }
        }

        if ($OllamaExe -and (Test-Path $OllamaExe)) {
            Write-Host "  Ollama ready: $OllamaExe" -ForegroundColor Green
            $OllamaUp = $false
            try {
                $null = Invoke-RestMethod -Uri "http://localhost:11434/api/tags" -TimeoutSec 2
                $OllamaUp = $true
            } catch {
                $OllamaUp = $false
            }
            if (-not $OllamaUp) {
                Start-Process -FilePath $OllamaExe -ArgumentList "serve" -WindowStyle Hidden
                for ($i = 0; $i -lt 10; $i++) {
                    Start-Sleep -Seconds 1
                    try {
                        $null = Invoke-RestMethod -Uri "http://localhost:11434/api/tags" -TimeoutSec 2
                        $OllamaUp = $true
                        break
                    } catch {}
                }
            }
            Write-Host "  Pulling recommended model gemma4:e2b (this may take several minutes)..." -ForegroundColor Yellow
            & $OllamaExe pull gemma4:e2b 2>&1 | Tee-Object -FilePath $LogFile -Append
            if ($LASTEXITCODE -eq 0) {
                Write-Host "  Model gemma4:e2b downloaded successfully!" -ForegroundColor Green
            } else {
                Write-Warning "Failed to pull gemma4:e2b. You can run later: ollama pull gemma4:e2b"
            }
        } else {
            Write-Warning "Ollama executable not found after install. Please install manually from https://ollama.com"
        }
    } catch {
        $_ | Out-File -FilePath $LogFile -Append -Encoding utf8
        Write-Warning "Ollama auto-install encountered an error (GLCSS main app is still usable): $_"
    }
}

Write-Host "=== 安裝完成！可雙擊桌面捷徑啟動 LCSS ===" -ForegroundColor Green
