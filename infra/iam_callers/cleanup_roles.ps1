<#
Delete the two capstone caller roles created by create_roles.ps1 (draft; review before running).

For each role: refuse unless it is tagged Project=capstone AND Owner=agent-router; refuse if any managed policy is attached
(create_roles.ps1 attaches none, so that would mean someone changed it); delete every inline policy; delete the role.
Missing roles are skipped.

Default is a dry run that only prints what would be deleted. Pass -Execute to delete.
CLI output is limited to role / policy names (no ARNs, no account ID).

  powershell -ExecutionPolicy Bypass -File cleanup_roles.ps1            # dry run
  powershell -ExecutionPolicy Bypass -File cleanup_roles.ps1 -Execute   # delete
#>
param([switch]$Execute)
$ErrorActionPreference = "Stop"
$Aws = @("--profile", "default", "--region", "us-east-2")
$RoleNames = @("capstone-caller-risk-analyst", "capstone-caller-ops-analyst")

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

foreach ($name in $RoleNames) {
    if (-not (Test-RoleExists $name)) { Write-Host "skip ${name}: not found"; continue }

    $tags = (Invoke-Aws @("iam", "list-role-tags", "--role-name", $name, "--output", "json")) -join "`n" | ConvertFrom-Json
    $t = @{}; foreach ($x in $tags.Tags) { $t[$x.Key] = $x.Value }
    if ($t["Project"] -ne "capstone" -or $t["Owner"] -ne "agent-router") {
        throw "role $name is not tagged Project=capstone / Owner=agent-router; refusing to delete"
    }
    $attached = (Invoke-Aws @("iam", "list-attached-role-policies", "--role-name", $name,
                              "--query", "AttachedPolicies[].PolicyName", "--output", "json")) -join "`n" | ConvertFrom-Json
    if ($attached) { throw "role $name has attached managed policies ($($attached -join ', ')); refusing - review manually" }
    # 5.1's ConvertFrom-Json emits a JSON array as ONE object; enumerate it explicitly
    $inline = @()
    foreach ($x in ((Invoke-Aws @("iam", "list-role-policies", "--role-name", $name,
                                  "--query", "PolicyNames", "--output", "json")) -join "`n" | ConvertFrom-Json)) { $inline += $x }
    $profiles = (Invoke-Aws @("iam", "list-instance-profiles-for-role", "--role-name", $name,
                              "--query", "InstanceProfiles[].InstanceProfileName", "--output", "json")) -join "`n" | ConvertFrom-Json
    if ($profiles) { throw "role $name is in instance profiles ($($profiles -join ', ')); refusing - review manually" }

    Write-Host ("{0}: inline policies to delete = [{1}]" -f $name, ($inline -join ", "))
    if (-not $Execute) { continue }
    foreach ($p in $inline) {
        $null = Invoke-Aws @("iam", "delete-role-policy", "--role-name", $name, "--policy-name", $p)
        Write-Host "  deleted inline policy: $p"
    }
    $null = Invoke-Aws @("iam", "delete-role", "--role-name", $name)
    Write-Host "  deleted role: $name"
}
if (-not $Execute) { Write-Host "Dry run only. Re-run with -Execute to delete." }
