param(
    [ValidateSet("cpu")]
    [string]$TorchIndex = "cpu",
    [string]$Python = ".venv\Scripts\python.exe",
    [string]$DistributionName = "UnipusAI-Helper"
)

$ErrorActionPreference = "Stop"
$ProjectRoot = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location -LiteralPath $ProjectRoot

if (-not (Test-Path -LiteralPath $Python)) {
    throw "Python 环境不存在：$Python。请先安装 requirements.txt 中的运行依赖。"
}

$Python = (Resolve-Path -LiteralPath $Python).Path
& $Python -m pip install --upgrade pyinstaller
if ($LASTEXITCODE -ne 0) {
    throw "安装 PyInstaller 失败。"
}

if ($TorchIndex -eq "cpu") {
    & $Python -m pip install --index-url https://download.pytorch.org/whl/cpu torch
    if ($LASTEXITCODE -ne 0) {
        throw "安装 CPU 版 PyTorch 失败。"
    }
}

& $Python -m pip install -r requirements.txt
if ($LASTEXITCODE -ne 0) {
    throw "安装应用运行依赖失败。"
}

& $Python -m pip check
if ($LASTEXITCODE -ne 0) {
    throw "Python 依赖检查失败。"
}

$Executable = Join-Path $ProjectRoot "dist\$DistributionName\$DistributionName.exe"
$DistributionDirectory = Split-Path -Parent $Executable
$DistributionConfig = Join-Path $DistributionDirectory "config.json"
$ConfigBackup = Join-Path $env:TEMP ("UnipusAI-Helper-config-" + [guid]::NewGuid().ToString("N") + ".json")
$HadDistributionConfig = Test-Path -LiteralPath $DistributionConfig

try {
    $PreviousDistributionName = [Environment]::GetEnvironmentVariable("UNIPUS_DIST_NAME", "Process")
    [Environment]::SetEnvironmentVariable("UNIPUS_DIST_NAME", $DistributionName, "Process")
    if ($HadDistributionConfig) {
        Copy-Item -LiteralPath $DistributionConfig -Destination $ConfigBackup
    }

    & $Python -m PyInstaller --noconfirm --clean UnipusAI-Helper.spec
    if ($LASTEXITCODE -ne 0) {
        throw "Windows EXE 构建失败。"
    }

    if (-not (Test-Path -LiteralPath $Executable)) {
        throw "打包完成但没有找到 EXE：$Executable"
    }

    $SmokeDirectory = Join-Path $DistributionDirectory "logs"
    New-Item -ItemType Directory -Force -Path $SmokeDirectory | Out-Null
    $SmokeError = Join-Path $SmokeDirectory "frozen-smoke-error.txt"
    $BuildLogDirectory = Join-Path $ProjectRoot "logs"
    New-Item -ItemType Directory -Force -Path $BuildLogDirectory | Out-Null
    $SmokeStdout = Join-Path $BuildLogDirectory "frozen-smoke-stdout.log"
    $SmokeStderr = Join-Path $BuildLogDirectory "frozen-smoke-stderr.log"
    Remove-Item -LiteralPath $SmokeError -Force -ErrorAction SilentlyContinue
    Remove-Item -LiteralPath $SmokeStdout, $SmokeStderr -Force -ErrorAction SilentlyContinue

    $SmokeEnvironment = @{
        QT_QPA_PLATFORM = "offscreen"
        TEMP = Join-Path $env:TEMP "UnipusAI-Smoke"
        TMP = Join-Path $env:TEMP "UnipusAI-Smoke"
    }
    New-Item -ItemType Directory -Force -Path $SmokeEnvironment.TEMP | Out-Null
    $PreviousEnvironment = @{}
    try {
        foreach ($Name in $SmokeEnvironment.Keys) {
            $PreviousEnvironment[$Name] = [Environment]::GetEnvironmentVariable($Name, "Process")
            [Environment]::SetEnvironmentVariable($Name, $SmokeEnvironment[$Name], "Process")
        }
        $SmokeProcess = Start-Process -FilePath $Executable -ArgumentList "--smoke-test" `
            -WorkingDirectory $ProjectRoot -WindowStyle Hidden -Wait -PassThru `
            -RedirectStandardOutput $SmokeStdout -RedirectStandardError $SmokeStderr
    } finally {
        foreach ($Name in $SmokeEnvironment.Keys) {
            [Environment]::SetEnvironmentVariable($Name, $PreviousEnvironment[$Name], "Process")
        }
    }
    if ($SmokeProcess.ExitCode -ne 0) {
        throw "EXE 离线自检失败，诊断信息：$SmokeError 或 $SmokeStderr"
    }
    if (-not (Test-Path -LiteralPath $SmokeStdout)) {
        throw "EXE 未生成离线自检输出：$SmokeStdout"
    }
    $SmokeResultLine = Get-Content -LiteralPath $SmokeStdout |
        Where-Object { $_.TrimStart().StartsWith('{') } | Select-Object -Last 1
    if (-not $SmokeResultLine) {
        throw "EXE 未能完成离线自检，详细输出：$SmokeStdout"
    }
    $SmokeResult = $SmokeResultLine | ConvertFrom-Json
    if (-not $SmokeResult.frozen -or -not $SmokeResult.config_editor -or
            -not $SmokeResult.selenium_chrome -or -not $SmokeResult.low_score_redo -or
            -not $SmokeResult.single_instance -or -not $SmokeResult.startup_entry -or
            $SmokeResult.qml_files.Count -ne 2) {
        throw "EXE 离线自检返回了不完整结果：$SmokeStdout"
    }
} finally {
    [Environment]::SetEnvironmentVariable("UNIPUS_DIST_NAME", $PreviousDistributionName, "Process")
    if ($HadDistributionConfig -and (Test-Path -LiteralPath $ConfigBackup)) {
        New-Item -ItemType Directory -Force -Path $DistributionDirectory | Out-Null
        Move-Item -LiteralPath $ConfigBackup -Destination $DistributionConfig -Force
    }
    if (Test-Path -LiteralPath $ConfigBackup) {
        Remove-Item -LiteralPath $ConfigBackup -Force
    }
}

if (-not (Test-Path -LiteralPath $DistributionConfig) -and
        (Test-Path -LiteralPath (Join-Path $ProjectRoot "config.json"))) {
    Copy-Item -LiteralPath (Join-Path $ProjectRoot "config.json") -Destination $DistributionConfig
}

Write-Output "构建完成：$Executable"
Write-Output "发布文件夹：$DistributionDirectory"
Write-Output "EXE 自检通过：Torch $($SmokeResult.torch)，Whisper $($SmokeResult.whisper)"
if (Test-Path -LiteralPath $DistributionConfig) {
    Write-Output "已保留原有发布配置：$DistributionConfig"
} else {
    Write-Output "首次启动时将创建 config.json 并显示配置窗口。"
}
