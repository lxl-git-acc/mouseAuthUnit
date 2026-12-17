param(
    [string]$Python = ""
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
& $VenvPython -m PyInstaller `
    --noconfirm `
    --clean `
    --onefile `
    --windowed `
    --name MouseMacroTool `
    --specpath (Join-Path $ProjectDir "build") `
    --icon (Join-Path $ProjectDir "build/MouseMacroTool.ico") `
    --hidden-import pynput.keyboard._win32 `
    --hidden-import pynput.mouse._win32 `
    (Join-Path $ProjectDir "main.py")
if ($LASTEXITCODE -ne 0) { throw "EXE 打包失败，退出码：$LASTEXITCODE" }

Write-Host "打包完成：$ProjectDir\dist\MouseMacroTool.exe"
