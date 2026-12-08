if (-not $env:ONI_API_TOKEN) {
    $tokenFile = Join-Path $PSScriptRoot "..\.oni_local_token"
    if (Test-Path $tokenFile) { $env:ONI_API_TOKEN = (Get-Content $tokenFile -Raw).Trim() }
    else {
        $bytes = New-Object byte[] 32; (New-Object System.Security.Cryptography.RNGCryptoServiceProvider).GetBytes($bytes)
        $env:ONI_API_TOKEN = [Convert]::ToBase64String($bytes)
        Set-Content -Path $tokenFile -Value $env:ONI_API_TOKEN -NoNewline
        Write-Host "Generated local dev token and saved to $tokenFile (keep private)."
    }
}
python -m oni.app
