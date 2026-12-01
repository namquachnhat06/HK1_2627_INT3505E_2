param(
    [string]$BaseUrl = "http://127.0.0.1:8000",
    [int]$Rounds = 20
)

Write-Host "Sending sample traffic ($Rounds rounds) to $BaseUrl..."
for ($i = 1; $i -le $Rounds; $i++) {
    # Normal fast requests (2xx)
    $null = curl.exe -s -o NUL "$BaseUrl/health"
    $null = curl.exe -s -o NUL "$BaseUrl/orders"
    $null = curl.exe -s -o NUL -X POST "$BaseUrl/orders"
    $null = curl.exe -s -o NUL -X POST "$BaseUrl/orders?delay=0.08"

    # Every 4th round: slow request to raise p95/p99
    if ($i % 4 -eq 0) {
        $null = curl.exe -s -o NUL "$BaseUrl/api/slow?delay=0.45"
    }

    # Every 5th round: simulated 500 error for Error Rate %
    if ($i % 5 -eq 0) {
        $null = curl.exe -s -o NUL "$BaseUrl/api/error"
    }

    Start-Sleep -Milliseconds 300
}
Write-Host "Traffic generation completed."
