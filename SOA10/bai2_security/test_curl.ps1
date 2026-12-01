param(
    [int]$Port = 8050,
    [string]$BaseUrl = "",
    [string]$EvidenceFile = "$PSScriptRoot\curl_evidence.txt",
    [switch]$UseRunningServer
)

$ErrorActionPreference = "Stop"

if ([string]::IsNullOrWhiteSpace($BaseUrl)) {
    $BaseUrl = "http://127.0.0.1:$Port"
}

$lines = New-Object System.Collections.Generic.List[string]
function Add-Section([string]$Title, [string]$Output) {
    $lines.Add("========================================================================")
    $lines.Add($Title)
    $lines.Add("========================================================================")
    $lines.Add($Output.TrimEnd())
    $lines.Add("")
}

function Invoke-CurlJson([string]$Method, [string]$Url, [string]$JsonBody, [string[]]$ExtraArgs = @()) {
    $tmp = [System.IO.Path]::GetTempFileName()
    try {
        [System.IO.File]::WriteAllText($tmp, $JsonBody, [System.Text.UTF8Encoding]::new($false))
        $argsList = @("-sS", "-i", "-X", $Method, $Url, "-H", "Content-Type: application/json", "--data-binary", "@$tmp") + $ExtraArgs
        return (& curl.exe @argsList | Out-String)
    } finally {
        Remove-Item $tmp -Force -ErrorAction SilentlyContinue
    }
}

$serverProc = $null
$tempDb = Join-Path $env:TEMP "bai2_curl_demo_$Port.db"
$errLog = Join-Path $env:TEMP "bai2_curl_err_$Port.log"
$outLog = Join-Path $env:TEMP "bai2_curl_out_$Port.log"

$prevEnv = @{
    PORT         = $env:PORT
    JWT_SECRET   = $env:JWT_SECRET
    DATABASE_URL = $env:DATABASE_URL
    REDIS_URL    = $env:REDIS_URL
    FORCE_HTTPS  = $env:FORCE_HTTPS
}

try {
    if (-not $UseRunningServer) {
        $venvPython = [System.IO.Path]::GetFullPath((Join-Path $PSScriptRoot "..\.venv\Scripts\python.exe"))
        $pythonExe = if (Test-Path $venvPython) { $venvPython } else { "python" }
        $appScript = Join-Path $PSScriptRoot "app.py"

        Remove-Item $tempDb, $errLog, $outLog -Force -ErrorAction SilentlyContinue

        $env:PORT = "$Port"
        if ([string]::IsNullOrWhiteSpace($env:JWT_SECRET)) {
            $env:JWT_SECRET = "local-demo-secret-key-at-least-32-bytes"
        }
        $env:DATABASE_URL = "sqlite:///$($tempDb -replace '\\', '/')"
        $env:REDIS_URL = "memory://"
        $env:FORCE_HTTPS = "false"

        Write-Host "Starting temporary Bai 2 Flask server on $BaseUrl ..."
        $serverProc = Start-Process -FilePath $pythonExe `
            -ArgumentList "`"$appScript`"" `
            -RedirectStandardError $errLog `
            -RedirectStandardOutput $outLog `
            -PassThru `
            -WindowStyle Hidden

        $ready = $false
        $savedPref = $ErrorActionPreference
        $ErrorActionPreference = "Continue"
        try {
            for ($i = 0; $i -lt 40; $i++) {
                if ($serverProc.HasExited) {
                    $errText = if (Test-Path $errLog) { Get-Content $errLog -Raw } else { "" }
                    throw "Temporary server exited early (code $($serverProc.ExitCode)): $errText"
                }
                $health = (& curl.exe -sS "$BaseUrl/healthz" 2>$null | Out-String)
                if ($LASTEXITCODE -eq 0 -and $health -match '"status"\s*:\s*"ok"') {
                    $ready = $true
                    break
                }
                Start-Sleep -Milliseconds 250
            }
        } finally {
            $ErrorActionPreference = $savedPref
        }
        if (-not $ready) {
            $errText = if (Test-Path $errLog) { Get-Content $errLog -Raw } else { "" }
            throw "Temporary server failed to become ready on $BaseUrl. $errText"
        }
    }

    # 1. Missing JWT -> 401 + Security Headers
    $out1 = (& curl.exe -sS -i "$BaseUrl/api/v1/posts" | Out-String)
    Add-Section "1. Missing JWT -> 401 Unauthorized + Security Headers" $out1

    # 2. Invalid JWT -> 401
    $out2 = (& curl.exe -sS -i -H "Authorization: Bearer invalid.token.here" "$BaseUrl/api/v1/posts" | Out-String)
    Add-Section "2. Invalid JWT -> 401 Unauthorized" $out2

    # 3. Login -> 200 + Cache-Control: no-store + X-RateLimit headers
    $out3 = Invoke-CurlJson "POST" "$BaseUrl/api/v1/auth/login" '{"email":"alice@example.com","password":"AlicePass123!"}'
    Add-Section "3. Valid Login (POST /api/v1/auth/login) -> 200 OK + Cache-Control: no-store" $out3

    $jsonPart = ($out3 -split "`r?`n`r?`n", 2)[1]
    $tokens = $jsonPart | ConvertFrom-Json
    $accessToken = $tokens.access_token
    if (-not $accessToken) { throw "Failed to obtain access_token from login response:`n$out3" }

    # 4. Authenticated /api/v1/me behind HTTPS proxy header -> 200 + Strict-Transport-Security + no-store
    $out4 = (& curl.exe -sS -i -H "Authorization: Bearer $accessToken" -H "X-Forwarded-Proto: https" "$BaseUrl/api/v1/me" | Out-String)
    Add-Section "4. Authenticated /api/v1/me (X-Forwarded-Proto: https) -> 200 OK + HSTS + no-store" $out4

    # 5. BOLA protection: Alice reading Bob private post #2 -> 403 Forbidden
    $out5 = (& curl.exe -sS -i -H "Authorization: Bearer $accessToken" "$BaseUrl/api/v1/posts/2" | Out-String)
    Add-Section "5. BOLA Protection (Alice GET /api/v1/posts/2) -> 403 Forbidden" $out5

    # 6. Input Validation + Mass Assignment rejection -> 400 Bad Request
    $out6 = Invoke-CurlJson "POST" "$BaseUrl/api/v1/posts" '{"content":"hack","author_id":999}' @("-H", "Authorization: Bearer $accessToken")
    Add-Section "6. Input Validation / Mass Assignment Rejected (POST /api/v1/posts) -> 400 Bad Request" $out6

    # 7. Valid CRUD create post -> 201 Created
    $out7 = Invoke-CurlJson "POST" "$BaseUrl/api/v1/posts" '{"content":"Hello secure SOA10 world","is_private":false}' @("-H", "Authorization: Bearer $accessToken")
    Add-Section "7. Valid CRUD Create Post (POST /api/v1/posts) -> 201 Created" $out7

    # 8. Rate Limiting on POST /items (10/minute -> 11th request returns 429)
    $rlLog = New-Object System.Collections.Generic.List[string]
    for ($i = 1; $i -le 11; $i++) {
        $resp = Invoke-CurlJson "POST" "$BaseUrl/items" '{"name":"book"}' @("-H", "Authorization: Bearer $accessToken")
        if ($i -eq 1 -or $i -eq 10 -or $i -eq 11) {
            $rlLog.Add("--- Request #$i ---")
            $rlLog.Add($resp.TrimEnd())
        } else {
            $statusLine = ($resp -split "`r?`n")[0]
            $remainingLine = (($resp -split "`r?`n") | Where-Object { $_ -match "^X-RateLimit-Remaining:" }) -join ""
            $rlLog.Add("--- Request #$i : $statusLine | $remainingLine ---")
        }
    }
    Add-Section "8. Rate Limiting (POST /items, 10/minute -> 11th returns 429 Too Many Requests)" ($rlLog -join "`n")

    [System.IO.File]::WriteAllText($EvidenceFile, ($lines -join "`n"), [System.Text.UTF8Encoding]::new($false))
    Write-Host "Saved curl evidence to $EvidenceFile"
} finally {
    if ($serverProc -and -not $serverProc.HasExited) {
        Stop-Process -Id $serverProc.Id -Force -ErrorAction SilentlyContinue
    }
    Remove-Item $tempDb, $errLog, $outLog -Force -ErrorAction SilentlyContinue
    foreach ($k in $prevEnv.Keys) {
        if ($null -eq $prevEnv[$k]) {
            Remove-Item "Env:$k" -ErrorAction SilentlyContinue
        } else {
            Set-Item "Env:$k" $prevEnv[$k]
        }
    }
}
