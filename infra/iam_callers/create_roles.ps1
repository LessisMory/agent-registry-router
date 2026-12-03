<#
Create the two capstone caller roles (draft; review before running).

  capstone-caller-risk-analyst  trust: trust-caller-v2.json   inline: caller-risk-analyst.json
  capstone-caller-ops-analyst   trust: trust-caller-v2.json   inline: caller-ops-analyst.json
  tags on both: Project=capstone, Owner=agent-router

Default is a dry run that only prints the plan. Pass -Execute to call IAM.
The account ID is read from STS at run time and substituted for ${ACCT} in memory only; it is never written to disk
and never printed (CLI output is limited to role / policy names).
Stops if either role already exists. Undo with cleanup_roles.ps1.

  powershell -ExecutionPolicy Bypass -File create_roles.ps1            # dry run
  powershell -ExecutionPolicy Bypass -File create_roles.ps1 -Execute   # create
#>
param(
    [switch]$Execute,
    [string]$TrustFile = "trust-caller-v2.json"
)
$ErrorActionPreference = "Stop"
$Here = Split-Path -Parent $MyInvocation.MyCommand.Path
$Aws = @("--profile", "default", "--region", "us-east-2")

$Roles = @(
    @{ Name = "capstone-caller-risk-analyst"; PolicyName = "invoke-risk-runtime";       PolicyFile = "caller-risk-analyst.json";
       Description = "Capstone demo caller: may invoke only the Risk AgentCore runtime" },
    @{ Name = "capstone-caller-ops-analyst";  PolicyName = "invoke-settlement-runtime"; PolicyFile = "caller-ops-analyst.json";
       Description = "Capstone demo caller: may invoke only the Settlement AgentCore runtime" }
)
$Tags = @("Key=Project,Value=capstone", "Key=Owner,Value=agent-router")

function Invoke-Aws([string[]]$CliArgs) {
    $ErrorActionPreference = "Continue"   # local: in 5.1, native stderr under "Stop" throws NativeCommandError
    $out = & aws @CliArgs @Aws
    if ($LASTEXITCODE -ne 0) { throw "aws $($CliArgs[0]) $($CliArgs[1]) failed (exit $LASTEXITCODE)" }
    return $out
}

function Test-RoleExists([string]$Name) {
    $ErrorActionPreference = "Continue"
    & aws iam get-role --role-name $Name --query "Role.RoleName" --output text @Aws 2>$null | Out-Null
    return ($LASTEXITCODE -eq 0)
}

# Windows PowerShell 5.1 (and 7.0-7.2) strip embedded double quotes when passing arguments to native programs,
# so JSON must be passed with \" there. PowerShell 7.3+ passes arguments correctly.
function ConvertTo-NativeJsonArg([string]$Json) {
    $compact = ($Json | ConvertFrom-Json | ConvertTo-Json -Depth 20 -Compress)
    if ($PSVersionTable.PSVersion -ge [version]"7.3") { return $compact }
    return $compact.Replace('"', '\"')
}

function Read-Policy([string]$File, [string]$Acct) {
    $text = Get-Content -Raw -Encoding UTF8 (Join-Path $Here $File)
    if ($text -notmatch '\$\{ACCT\}') { throw "$File has no `${ACCT} placeholder; refusing (unexpected content)" }
    return ConvertTo-NativeJsonArg ($text.Replace('${ACCT}', $Acct))
}

# --- preflight (read-only)
$acct = (Invoke-Aws @("sts", "get-caller-identity", "--query", "Account", "--output", "text")).Trim()
if ($acct -notmatch '^\d{12}$') { throw "could not read account from STS" }
$trust = Read-Policy $TrustFile $acct
foreach ($r in $Roles) {
    $null = Read-Policy $r.PolicyFile $acct          # parse check
    if (Test-RoleExists $r.Name) { throw "role $($r.Name) already exists; stopping (run cleanup_roles.ps1 first if intended)" }
}

Write-Host "Plan (account hidden):"
foreach ($r in $Roles) {
    Write-Host ("  create-role {0}  trust={1}  tags=Project=capstone,Owner=agent-router" -f $r.Name, $TrustFile)
    Write-Host ("  put-role-policy {0} / {1}  from {2}" -f $r.Name, $r.PolicyName, $r.PolicyFile)
}
if (-not $Execute) { Write-Host "Dry run only. Re-run with -Execute to create."; exit 0 }

# --- create
foreach ($r in $Roles) {
    $createArgs = @("iam", "create-role", "--role-name", $r.Name,
                    "--assume-role-policy-document", $trust,
                    "--description", $r.Description, "--max-session-duration", "3600",
                    "--tags") + $Tags + @("--query", "Role.RoleName", "--output", "text")
    $name = Invoke-Aws $createArgs
    Write-Host "created role: $name"
    $null = Invoke-Aws @("iam", "put-role-policy", "--role-name", $r.Name,
                         "--policy-name", $r.PolicyName, "--policy-document", (Read-Policy $r.PolicyFile $acct))
    Write-Host "  put inline policy: $($r.PolicyName)"
}
Write-Host "Done. Verify with real_iam_sim.py (simulation) before invoking anything."
