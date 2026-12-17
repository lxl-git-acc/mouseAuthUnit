param(
    [string]$Python = "",
    [switch]$OneFile,
    [switch]$NoZip
)

$ErrorActionPreference = "Stop"
$ProjectDir = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location -LiteralPath $ProjectDir

if (-not $Python) {
    $PythonCommand = Get-Command python -ErrorAction SilentlyContinue
    if ($PythonCommand) {
        $Python = $PythonCommand.Source
    } else {
        $PyLauncher = Get-Command py -ErrorAction SilentlyContinue
        if ($PyLauncher) {
            $Python = $PyLauncher.Source
        } else {
            throw "未找到 Python。请安装 Python 3.10～3.14，或使用 -Python 参数指定 python.exe。"
        }
    }
}

$VenvPython = Join-Path $ProjectDir ".venv\Scripts\python.exe"
if (-not (Test-Path -LiteralPath $VenvPython)) {
    & $Python -m venv (Join-Path $ProjectDir ".venv")
}

& $VenvPython -m pip install --disable-pip-version-check -r (Join-Path $ProjectDir "requirements.txt")
if ($LASTEXITCODE -ne 0) { throw "依赖安装失败，退出码：$LASTEXITCODE" }
& $VenvPython -B -m unittest discover -s tests -v
if ($LASTEXITCODE -ne 0) { throw "测试失败，退出码：$LASTEXITCODE" }
New-Item -ItemType Directory -Path (Join-Path $ProjectDir "build") -Force | Out-Null
& $VenvPython -B -c "from PySide6.QtWidgets import QApplication; from widgets import icon; app=QApplication([]); assert icon('logo', '#ffffff', 128).pixmap(128).save('build/MouseMacroTool.ico', 'ICO')"
if ($LASTEXITCODE -ne 0) { throw "图标生成失败" }

$Mode = if ($OneFile) { "--onefile" } else { "--onedir" }
$Dist = Join-Path $ProjectDir "dist"
$Staging = Join-Path $ProjectDir "build\package"
& $VenvPython -m PyInstaller `
    --noconfirm `
    --clean `
    $Mode `
    --distpath $Staging `
    --windowed `
    --name MouseMacroTool `
    --specpath (Join-Path $ProjectDir "build") `
    --icon (Join-Path $ProjectDir "build/MouseMacroTool.ico") `
    --hidden-import pynput.keyboard._win32 `
    --hidden-import pynput.mouse._win32 `
    (Join-Path $ProjectDir "main.py")
if ($LASTEXITCODE -ne 0) { throw "EXE 打包失败，退出码：$LASTEXITCODE" }

# Only archive fresh build output, never the contents of an existing dist folder.
$Name = if ($OneFile) { "MouseMacroTool.exe" } else { "MouseMacroTool" }
$Source = Join-Path $Staging $Name
$Target = Join-Path $Dist $Name
$Archive = Join-Path $Staging "MouseMacroTool.zip"
$CreateZip = -not ($OneFile -or $NoZip)
if ($CreateZip) {
    Compress-Archive -LiteralPath $Source -DestinationPath $Archive -Force
}

New-Item -ItemType Directory -Path $Dist -Force | Out-Null
if (Test-Path -LiteralPath $Target) {
    $Backup = Join-Path $ProjectDir ("build\previous-" + [guid]::NewGuid())
    New-Item -ItemType Directory -Path $Backup | Out-Null
    Move-Item -LiteralPath $Target -Destination $Backup
    Write-Host "旧版本已保留在 $Backup"
}
Move-Item -LiteralPath $Source -Destination $Target
Write-Host "打包完成：$Target"
if ($CreateZip) {
    Move-Item -LiteralPath $Archive -Destination $Dist -Force
    Write-Host "压缩包：$Dist\MouseMacroTool.zip"
}
