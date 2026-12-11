param(
    [Parameter(ValueFromRemainingArguments = $true)]
    [string[]]$ForwardArgs
)

$ErrorActionPreference = "Stop"

# Optional: set $env:WSL_DISTRO (e.g., "Ubuntu-22.04") to target a specific WSL2 distribution
$wslPrefix = if ($env:WSL_DISTRO) { @("-d", $env:WSL_DISTRO) } else { @() }

# Convert Windows script directory to WSL path (/mnt/...)
$winDir = $PSScriptRoot
$wslDir = (& wsl @wslPrefix -- wslpath -u ($winDir -replace '\\', '/')).Trim()

$quotedArgs = ($ForwardArgs | ForEach-Object {
    "'" + ($_ -replace "'", "'""'""'") + "'"
}) -join " "

& wsl @wslPrefix -- bash -lc "chmod +x '$wslDir/colab-qwen4.sh' && '$wslDir/colab-qwen4.sh' $quotedArgs"
