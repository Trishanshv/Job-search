[CmdletBinding()]
param(
    [string]$Database = (Join-Path $env:LOCALAPPDATA 'JobSearch\workspace.sqlite3'),
    [string]$TaskName = 'Job Search Quiet Monitor'
)

$ErrorActionPreference = 'Stop'
$jobSearchRoot = Split-Path -Parent $PSScriptRoot
$jobSearchPython = (Get-Command python.exe -CommandType Application | Select-Object -First 1).Source
$jobSearchWindowless = Join-Path (Split-Path -Parent $jobSearchPython) 'pythonw.exe'
if (-not (Test-Path -LiteralPath $jobSearchWindowless -PathType Leaf)) {
    throw 'The selected Python installation does not include pythonw.exe.'
}
$jobSearchDatabase = $ExecutionContext.SessionState.Path.GetUnresolvedProviderPathFromPSPath($Database)
$jobSearchAction = New-ScheduledTaskAction -Execute $jobSearchWindowless -WorkingDirectory $jobSearchRoot `
    -Argument ('-m job_search --db "{0}" monitor' -f $jobSearchDatabase)
$jobSearchTrigger = New-ScheduledTaskTrigger -Once -At (Get-Date).AddMinutes(1) `
    -RepetitionInterval (New-TimeSpan -Minutes 1)
$jobSearchTaskSettings = New-ScheduledTaskSettingsSet -StartWhenAvailable -AllowStartIfOnBatteries `
    -DontStopIfGoingOnBatteries -MultipleInstances IgnoreNew -ExecutionTimeLimit (New-TimeSpan -Minutes 10)
$jobSearchAccount = [System.Security.Principal.WindowsIdentity]::GetCurrent().Name
$jobSearchPrincipal = New-ScheduledTaskPrincipal -UserId $jobSearchAccount -LogonType Interactive -RunLevel Limited
Register-ScheduledTask -TaskName $TaskName -Action $jobSearchAction -Trigger $jobSearchTrigger `
    -Settings $jobSearchTaskSettings -Principal $jobSearchPrincipal `
    -Description 'Run the local Job Search worker without a console window.' -Force | Out-Null
Write-Output "Registered $TaskName. Monitoring starts when enabled in the Job Search app."
