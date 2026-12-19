<#
  install.ps1 — 安装 / 更新「朱墨 · 高中多科阅卷（zhumo）」技能

  用法：
    # 从 GitHub 安装 / 更新（把 OWNER 换成仓库所有者）
    .\install.ps1 -Repo OWNER/zhumo

    # 在解压好的仓库目录里直接安装本地这一份
    .\install.ps1

    # 指定安装位置（默认自动定位 workspace\.user_skills\zhumo）
    .\install.ps1 -Repo OWNER/zhumo -Dest "D:\path\to\.user_skills\zhumo"

  说明：会整目录覆盖目标位置，请先确认目标目录里没有你要保留的自改内容。
#>
[CmdletBinding()]
param(
    [string]$Repo = "",
    [string]$Branch = "main",
    [string]$Dest = ""
)

$ErrorActionPreference = "Stop"

# Windows PowerShell 5.1 可能默认没开 TLS 1.2
try {
    [Net.ServicePointManager]::SecurityProtocol = [Net.ServicePointManager]::SecurityProtocol -bor [Net.SecurityProtocolType]::Tls12
} catch { }

function Find-UserSkillsDir {
    # 常见位置优先
    $candidates = @(
        (Join-Path $env:LOCALAPPDATA "DoubaoWork\User Data\Default\.doubaowork\agent_mode\workspace\.user_skills"),
        (Join-Path $env:APPDATA "DoubaoWork\User Data\Default\.doubaowork\agent_mode\workspace\.user_skills")
    )
    foreach ($c in $candidates) {
        if (Test-Path -LiteralPath $c) { return $c }
    }
    # 兜底：在 DoubaoWork 目录下找 .user_skills
    foreach ($r in @((Join-Path $env:LOCALAPPDATA "DoubaoWork"), (Join-Path $env:APPDATA "DoubaoWork"))) {
        if (Test-Path -LiteralPath $r) {
            $hit = Get-ChildItem -LiteralPath $r -Recurse -Directory -Filter ".user_skills" -ErrorAction SilentlyContinue | Select-Object -First 1
            if ($hit) { return $hit.FullName }
        }
    }
    return $null
}

if (-not $Dest) {
    $skillsDir = Find-UserSkillsDir
    if (-not $skillsDir) {
        throw "没找到 workspace\.user_skills 目录，请用 -Dest 指定目标路径（例如 …\workspace\.user_skills\zhumo）。"
    }
    $Dest = Join-Path $skillsDir "zhumo"
}

$tmp = $null
try {
    # 1) 取源：脚本旁边有 SKILL.md 就用本地这一份，否则从 GitHub 下载
    $localSkill = Join-Path $PSScriptRoot "SKILL.md"
    if (Test-Path -LiteralPath $localSkill) {
        $src = $PSScriptRoot
        Write-Host "使用本地目录: $src"
    }
    else {
        if (-not $Repo) {
            throw "请用 -Repo <owner>/<repo> 指定 GitHub 仓库；或者在解压后的仓库目录里直接运行本脚本。"
        }
        $url = "https://codeload.github.com/$Repo/zip/refs/heads/$Branch"
        $tmp = Join-Path ([IO.Path]::GetTempPath()) ("zhumo_" + [guid]::NewGuid().ToString("N"))
        New-Item -ItemType Directory -Path $tmp -Force | Out-Null
        $zip = Join-Path $tmp "zhumo.zip"
        Write-Host "下载 $url ..."
        Invoke-WebRequest -Uri $url -OutFile $zip -UseBasicParsing
        Expand-Archive -LiteralPath $zip -DestinationPath $tmp -Force
        $unpacked = Get-ChildItem -LiteralPath $tmp -Directory | Where-Object { $_.Name -ne "__MACOSX" } | Select-Object -First 1
        if (-not $unpacked -or -not (Test-Path -LiteralPath (Join-Path $unpacked.FullName "SKILL.md"))) {
            throw "下载包里没找到 SKILL.md，请检查 -Repo / -Branch 是否正确。"
        }
        $src = $unpacked.FullName
    }

    # 2) 覆盖安装到 $Dest
    $parent = Split-Path -Path $Dest -Parent
    if (-not (Test-Path -LiteralPath $parent)) { New-Item -ItemType Directory -Path $parent -Force | Out-Null }
    if (Test-Path -LiteralPath $Dest) {
        Remove-Item -LiteralPath $Dest -Recurse -Force
    }
    Copy-Item -LiteralPath $src -Destination $Dest -Recurse -Force

    # 3) 回显版本
    $verLine = Select-String -LiteralPath (Join-Path $Dest "SKILL.md") -Pattern '^version:\s*(.+)$' | Select-Object -First 1
    $ver = if ($verLine) { $verLine.Matches[0].Groups[1].Value.Trim() } else { "未知" }
    Write-Host ""
    Write-Host "朱墨（朱笔定分，墨笔批注）已装好 -> $Dest"
    Write-Host "版本: $ver"
    Write-Host ""
    Write-Host "怎么用: 把「参考答案（必需）+ 试卷 / 评分标准（可选，推荐）」发给对话，说「帮我批改这份卷」就能开始；"
    Write-Host "        或问「朱墨怎么用」看使用引导（五问定路线）；线上平台题另给已登录的阅卷页地址。"
    Write-Host "开批前可先自检: python scripts/check_environment.py"
}
finally {
    if ($tmp -and (Test-Path -LiteralPath $tmp)) { Remove-Item -LiteralPath $tmp -Recurse -Force -ErrorAction SilentlyContinue }
}