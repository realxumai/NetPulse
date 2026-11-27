<#
.SYNOPSIS
    NetPulse 本机服务的启动 / 停止 / 重启 / 状态。

.DESCRIPTION
    仓库里原本没有启动脚本，手动启动只有一条命令：
        cd backend; .\.venv\Scripts\python.exe -m netpulse.main
    这个脚本把那一条包起来，补上三件手工做的事：
      1. 停的时候**按监听端口找 PID**，不按进程名。按进程名会把无关的 python 一起杀掉，
         而本机可能还有达梦的工具进程。
      2. 启动前检查前置条件（.venv / 口令文件 / 达梦 5236 在不在），
         少一样就早说，别等界面报一句「请求失败」。
      3. 日志落到 backend/.runtime/，**该目录已在 .gitignore 里**，
         所以不会有运行日志被提交进仓库。

    **只管应用进程，不管达梦，也不管 Redis。**
    达梦是独立服务（根目录 docker-compose.yml，2026-11-26 起与 Redis 合并为一份），Redis 一期用不到——
    main.py 的 FileReplicaStore 把副本数写在文件里，没有连 Redis。
    应用也不挂载 Docker socket、不自己启停容器，见 AGENTS.md。

.EXAMPLE
    .\scripts\netpulse.ps1 status
    .\scripts\netpulse.ps1 restart
    .\scripts\netpulse.ps1 start -Port 8081

.NOTES
    行尾符必须是 LF。仓库里存的一律是 LF，.gitattributes 只保证入库归一化，
    工作区里被写成 CRLF 的话 git diff 干净、校验脚本却会报行尾符不对。
    修改本文件后请确认没有引入 CRLF。
#>

[CmdletBinding()]
param(
    # 省略动作时只查状态，不做任何改动
    [Parameter(Position = 0)]
    [ValidateSet('start', 'stop', 'restart', 'status', 'foreground')]
    [string]$Action = 'status',

    # 0 = 取环境变量 NETPULSE_PORT，取不到用 8080
    [int]$Port = 0,

    # 跳过前置检查（排障用：明知达梦没起、就是要看报什么错）
    [switch]$NoCheck
)

$ErrorActionPreference = 'Stop'
try { [Console]::OutputEncoding = [System.Text.Encoding]::UTF8 } catch { }

# 仓库根 = 本脚本所在目录的上一级。**不依赖当前工作目录**，
# 这样从任何地方调用行为一致（PowerShell 里 $PSScriptRoot 在 -File 调用下才有值，
# 被点源调用时才有 $MyInvocation，兜底用 Split-Path）。
$scriptDir = if ($PSScriptRoot) { $PSScriptRoot }
             else { Split-Path -Parent $MyInvocation.MyCommand.Path }
$Root = Split-Path -Parent $scriptDir
$Backend = Join-Path $Root 'backend'
$Python = Join-Path $Backend '.venv\Scripts\python.exe'
$PwdFile = Join-Path $Root 'dm8\netpulse.pwd'
$Runtime = Join-Path $Backend '.runtime'
$LogOut = Join-Path $Runtime 'server.out.log'
$LogErr = Join-Path $Runtime 'server.err.log'

if ($Port -le 0) {
    $envPort = [Environment]::GetEnvironmentVariable('NETPULSE_PORT')
    if ($envPort) { $Port = [int]$envPort } else { $Port = 8080 }
}

function Get-Listener {
    Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue |
        Select-Object -First 1
}

function Test-TcpPort {
    # **判「能不能连」就直接连一次，不要用 Get-NetTCPConnection -State Listen。**
    # 本机达梦由 Docker Desktop(WSL2) 的 wslrelay.exe 代持，5236 的 socket 集合会反复
    # 变化（Listen / FinWait1 之间跳），同一条 `Get-NetTCPConnection -LocalPort 5236
    # -State Listen` 连查 6 次得到 0,1,0,1,1,1；Redis 6379 同样 0,1,0。
    # 于是容器明明在跑、dmPython 也能连上，前置检查却间歇性判「没在监听」。
    param(
        [string]$Target = '127.0.0.1',
        [int]$TcpPort = 5236,
        [int]$TimeoutMs = 1500
    )
    $client = New-Object System.Net.Sockets.TcpClient
    try {
        $iar = $client.BeginConnect($Target, $TcpPort, $null, $null)
        if (-not $iar.AsyncWaitHandle.WaitOne($TimeoutMs)) { return $false }
        $client.EndConnect($iar)
        return $true
    } catch {
        return $false
    } finally {
        $client.Close()
    }
}

function Get-NetpulseProcess {
    $conn = Get-Listener
    if (-not $conn) { return $null }
    $proc = Get-Process -Id $conn.OwningProcess -ErrorAction SilentlyContinue
    if (-not $proc) { return $null }
    # 端口被别的东西占着（数据库、别的服务）不算「服务在跑」。
    # 认不出来就当没有——stop 的时候宁可杀不掉，也不要误报已停。
    try {
        $cmd = (Get-CimInstance Win32_Process -Filter "ProcessId=$($proc.Id)").CommandLine
    } catch { $cmd = '' }
    if ($cmd -notmatch 'netpulse') { return $null }
    return [pscustomobject]@{ Id = $proc.Id; Command = $cmd }
}

function Test-Prereqs {
    $missing = @()
    if (-not (Test-Path $Python)) {
        $missing += "虚拟环境不在：$Python`n            装依赖：cd backend; .\.venv\Scripts\python.exe -m pip install -r requirements.txt"
    }
    if (-not (Test-Path $PwdFile)) {
        $missing += "达梦口令文件不在：$PwdFile`n            它是 NETPULSE_PASSWORD 的默认值；也可以改用环境变量 NETPULSE_PASSWORD"
    }
    if (-not (Test-Path (Join-Path $Runtime 'master.key'))) {
        # 不是错。首次启动会自己生成，凭证密文都用它加密，**删掉等于全部凭证读不出来**。
        Write-Host '  提示：master.key 还没有，首次启动会自动生成。生成后不要删。' -ForegroundColor Yellow
    }
    if (-not $NoCheck) {
        # 判据是「真的能连上」，不是「socket 表里有 Listen 行」——两者的区别见 Test-TcpPort。
        if (-not (Test-TcpPort -Target '127.0.0.1' -TcpPort 5236)) {
            $missing += "达梦在 127.0.0.1:5236 连不上（TCP 探测超时或拒绝）。应用启动即报错。`n            它是独立服务，不归本脚本管：先确认根目录 docker-compose.yml 的 dm_NetPulse 起着（restart: no，开机不自启）。`n            容器在跑却报这条，先查 docker ps 的端口映射与 IPv4 可达性，别急着重建容器。"
        }
    }
    return $missing
}

function Show-Status {
    $running = Get-NetpulseProcess
    if ($running) {
        Write-Host ("在跑：PID {0}，端口 {1}" -f $running.Id, $Port) -ForegroundColor Green
        return 0
    }
    $conn = Get-Listener
    if ($conn) {
        Write-Host ("端口 {0} 被 PID {1} 占着，但不是 NetPulse。" -f $Port, $conn.OwningProcess) -ForegroundColor Yellow
        return 1
    }
    Write-Host ("没在跑：端口 {0} 没有监听。" -f $Port) -ForegroundColor Gray
    return 2
}

function Stop-Service {
    $running = Get-NetpulseProcess
    if (-not $running) {
        Show-Status | Out-Null
        Write-Host '没有可停的 NetPulse 进程。'
        return 0
    }
    Write-Host ("停止 PID {0}…" -f $running.Id)
    Stop-Process -Id $running.Id -Force -ErrorAction SilentlyContinue
    # 端口从 Listen 变成 None 要一小会儿。等它真的空出来，否则紧接着的 start 会撞 10048
    for ($i = 0; $i -lt 20; $i++) {
        Start-Sleep -Milliseconds 250
        if (-not (Get-Listener)) { break }
    }
    if (Get-Listener) {
        Write-Host '端口没有在预期时间内释放，请手工确认占用进程。' -ForegroundColor Yellow
        return 1
    }
    Write-Host '已停。'
    return 0
}

function Start-Service {
    $missing = Test-Prereqs
    if ($missing.Count -gt 0) {
        Write-Host '前置条件不满足：' -ForegroundColor Red
        foreach ($m in $missing) { Write-Host ('  - ' + $m) -ForegroundColor Red }
        Write-Host '确实要跳过检查就用 -NoCheck。'
        return 1
    }
    if (Get-NetpulseProcess) {
        Write-Host '已经在跑了。要重启请用 restart。'
        return 0
    }
    if (-not (Test-Path $Runtime)) { New-Item -ItemType Directory -Path $Runtime | Out-Null }

    Write-Host ("启动 NetPulse：端口 {0}，日志 {1}" -f $Port, $LogOut)
    # **清掉大小写重复的环境变量（2026-10-27 实测故障）。**
    # Windows 的环境变量名不区分大小写，但 PS 5.1 的 Start-Process 组装子进程环境块时
    # 用的是区分大小写的字典。同时存在 `HTTPS_PROXY` 和 `https_proxy` 就会抛：
    #   已添加项。字典中的关键字:"HTTPS_PROXY"所添加的关键字:"https_proxy"
    # 更糟的是这个异常发生在**旧进程已经停掉之后**——`restart` 于是变成「只停不起」。
    # 装了代理工具的机器默认就是这种环境，所以不能当成偶发。
    # 只删小写那几个：大写版仍在，Python 侧读到的代理设置不变。
    foreach ($dup in @('http_proxy', 'https_proxy', 'no_proxy', 'all_proxy')) {
        if (Test-Path "Env:$dup") { Remove-Item "Env:$dup" -ErrorAction SilentlyContinue }
    }
    # **必须用 Start-Process 起独立进程，不要用 & 或 Start-Job。**
    # 前两者都会让服务挂在当前 PowerShell 会话上：会话一关服务就没了，
    # 从别处（IDE 的终端、计划任务）调用时更是直接不返回。
    try {
        Start-Process -FilePath $Python `
            -ArgumentList @('-m', 'netpulse.main') `
            -WorkingDirectory $Backend `
            -RedirectStandardOutput $LogOut `
            -RedirectStandardError $LogErr `
            -WindowStyle Hidden | Out-Null
    } catch {
        Write-Host ('启动失败：' + $_.Exception.Message) -ForegroundColor Red
        Write-Host '旧进程已经停了，服务当前不可用。修掉上面的原因后重跑 start。' -ForegroundColor Red
        return 1
    }

    for ($i = 0; $i -lt 40; $i++) {
        Start-Sleep -Milliseconds 250
        $running = Get-NetpulseProcess
        if ($running) {
            Write-Host ("已启动：PID {0}，界面 http://127.0.0.1:{1}/" -f $running.Id, $Port) -ForegroundColor Green
            Write-Host ("  日志：Get-Content '{0}' -Tail 30" -f $LogOut)
            return 0
        }
        # 进程起来了但端口还没监听 -> 可能是还在导入模块；
        # 真启动失败的话 err 日志会有内容，且进程已经退出。
    }
    Write-Host '10 秒内没有监听端口，启动多半失败了。看错误日志：' -ForegroundColor Red
    if (Test-Path $LogErr) { Get-Content $LogErr -Tail 20 | ForEach-Object { Write-Host ('  ' + $_) -ForegroundColor Red } }
    return 1
}

switch ($Action) {
    'status' { exit (Show-Status) }
    'start' { exit (Start-Service) }
    'stop' { exit (Stop-Service) }
    'restart' {
        Stop-Service | Out-Null
        exit (Start-Service)
    }
    'foreground' {
        # 前台跑，日志直接打屏幕。Ctrl+C 停。
        # 调试用：要看 uvicorn 的访问日志、要看启动异常栈，就用这个。
        Write-Host ("前台启动（端口 {0}），Ctrl+C 停止。" -f $Port) -ForegroundColor Cyan
        $env:NETPULSE_PORT = $Port
        Push-Location $Backend
        try { & $Python -m netpulse.main }
        finally { Pop-Location }
        exit 0
    }
}