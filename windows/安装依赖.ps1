$ErrorActionPreference = 'Stop'
Set-Location -LiteralPath $PSScriptRoot

if (Get-Command py -ErrorAction SilentlyContinue) {
    & py -3.12 -m venv .venv
} elseif (Get-Command python -ErrorAction SilentlyContinue) {
    & python -c "import struct,sys; sys.exit(0 if sys.version_info[:2] == (3,12) and struct.calcsize('P') == 8 else 1)"
    if ($LASTEXITCODE) { throw '需要 64 位 Python 3.12。' }
    & python -m venv .venv
} else {
    throw '请先安装 64 位 Python 3.12，然后重新运行此脚本。'
}

if ($LASTEXITCODE) { throw '虚拟环境创建失败。' }
& .\.venv\Scripts\python.exe -m pip install -r requirements.txt
if ($LASTEXITCODE) { throw '依赖安装失败。' }
Write-Host '依赖已安装。运行 启动指挥猫助手.cmd。'
