param([string]$TaskName = 'FanqieDailyRadar')
$ErrorActionPreference = 'Stop'
$Root = $PSScriptRoot
$Runner = Join-Path $Root 'run_daily.ps1'
$PythonExe = Join-Path $Root '.venv\Scripts\python.exe'
if (-not (Test-Path -LiteralPath $PythonExe)) { throw 'Install .venv first, as described in README.md.' }
$Existing = Get-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue
if ($Existing) { throw ('A task with this name already exists. Inspect it or choose another -TaskName: ' + $TaskName) }
$Action = New-ScheduledTaskAction -Execute 'powershell.exe' -Argument ('-NoProfile -ExecutionPolicy Bypass -File "{0}"' -f $Runner) -WorkingDirectory $Root
$Trigger = New-ScheduledTaskTrigger -Daily -At '09:00'
$Settings = New-ScheduledTaskSettingsSet -StartWhenAvailable -WakeToRun -MultipleInstances IgnoreNew -ExecutionTimeLimit (New-TimeSpan -Hours 3)
$UserName = [System.Security.Principal.WindowsIdentity]::GetCurrent().Name
$Principal = New-ScheduledTaskPrincipal -UserId $UserName -LogonType Interactive -RunLevel Limited
Register-ScheduledTask -TaskName $TaskName -Description 'Collect public Fanqie ranking metadata and export daily deltas at 09:00 local time.' -Action $Action -Trigger $Trigger -Settings $Settings -Principal $Principal | Out-Null
Get-ScheduledTask -TaskName $TaskName | Select-Object TaskName, State
Get-ScheduledTaskInfo -TaskName $TaskName | Select-Object NextRunTime, LastTaskResult
Write-Output 'Scheduled for 09:00 in the computer local time zone. This task runs while your account is logged in.'
