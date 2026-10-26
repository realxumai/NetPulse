<#
.SYNOPSIS
    NetPulse 服务管理交互菜单（包装 scripts/netpulse.ps1）。

.DESCRIPTION
    前端页面由后端静态托管，前后台是同一个 Python 进程（默认端口 8080），
    所以这里对「前后台」统一做 启动 / 状态 / 重启 / 停止。
    菜单本身用 PowerShell 实现，避免 .bat 在中文编码上的坑。
#>
[CmdletBinding()]
param()

$ErrorActionPreference = 'Stop'
try { [Console]::OutputEncoding = [System.Text.Encoding]::UTF8 } catch { }

$ScriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$Root      = Split-Path -Parent $ScriptDir
$PS1       = Join-Path $ScriptDir 'netpulse.ps1'
$Runtime   = Join-Path $Root 'backend\.runtime'

function Invoke-Np($Action) {
    & powershell -NoProfile -ExecutionPolicy Bypass -File $PS1 $Action
}

function Show-Log {
    $out = Join-Path $Runtime 'server.out.log'
    $err = Join-Path $Runtime 'server.err.log'
    if (Test-Path $out) {
        Write-Host "`n[日志] server.out.log 最近 30 行：" -ForegroundColor Cyan
        Get-Content $out -Tail 30
    } else {
        Write-Host "`n还没有 server.out.log（服务可能从未启动）。" -ForegroundColor Yellow
    }
    if (Test-Path $err) {
        Write-Host "`n[错误日志] server.err.log 最近 20 行：" -ForegroundColor Cyan
        Get-Content $err -Tail 20
    }
}

while ($true) {
    Clear-Host
    Write-Host "============================================================" -ForegroundColor DarkCyan
    Write-Host "          NetPulse 服务管理" -ForegroundColor Cyan
    Write-Host "   前端页面由后端静态托管，单一进程即「前后台」" -ForegroundColor Gray
    Write-Host "   默认端口 8080（可用环境变量 NETPULSE_PORT 覆盖）" -ForegroundColor Gray
    Write-Host "============================================================" -ForegroundColor DarkCyan
    Write-Host ""
    Write-Host "   1. 启动服务（后台运行）"
    Write-Host "   2. 查看状态（前后台）"
    Write-Host "   3. 重启服务（后台运行）"
    Write-Host "   4. 停止服务"
    Write-Host "   5. 前台启动（调试用，Ctrl+C 停止）"
    Write-Host "   6. 查看最近日志"
    Write-Host "   0. 退出"
    Write-Host ""
    Write-Host "------------------------------------------------------------" -ForegroundColor DarkCyan

    $choice = Read-Host "请选择 [0-6]"
    switch ($choice) {
        '1' { Write-Host "`n[启动] 后台运行 NetPulse ..." -ForegroundColor Green; Invoke-Np 'start'; break }
        '2' { Write-Host "`n[状态] 前后台 ..." -ForegroundColor Green; Invoke-Np 'status'; break }
        '3' { Write-Host "`n[重启] 停止并重新后台启动 ..." -ForegroundColor Green; Invoke-Np 'restart'; break }
        '4' { Write-Host "`n[停止] 关闭 NetPulse ..." -ForegroundColor Green; Invoke-Np 'stop'; break }
        '5' { Write-Host "`n[前台] 启动（日志直打屏幕，Ctrl+C 停止）..." -ForegroundColor Cyan; Invoke-Np 'foreground'; break }
        '6' { Show-Log; break }
        '0' { Write-Host "`n退出。" -ForegroundColor Gray; return }
        default { Write-Host "`n无效选择，请重新输入。" -ForegroundColor Red; break }
    }

    Write-Host ""
    Read-Host "按 Enter 返回菜单"
}
