[CmdletBinding()]
param()

$ErrorActionPreference = 'Stop'
Import-Module (Join-Path $env:SystemRoot 'System32\WindowsPowerShell\v1.0\Modules\ScheduledTasks\ScheduledTasks.psd1') -ErrorAction Stop
$taskName = 'E-NAS Web Server'
$task = Get-ScheduledTask -TaskName $taskName -ErrorAction Stop
$oldLauncher = Join-Path $PSScriptRoot 'run-nas-server.ps1'
$backgroundLauncher = Join-Path $PSScriptRoot 'run-nas-background.py'
$pythonw = Join-Path $env:LOCALAPPDATA 'Programs\Python\Python314\pythonw.exe'
if (-not [IO.File]::Exists($pythonw) -or -not [IO.File]::Exists($backgroundLauncher)) {
    throw 'Console-free Python or NAS launcher is missing.'
}
if (@($task.Actions).Count -ne 1 -or
    -not ([string]$task.Actions[0].Arguments).Contains($oldLauncher)) {
    if ([string]$task.Actions[0].Execute -eq $pythonw -and
        [string]$task.Actions[0].Arguments -eq ('"' + $backgroundLauncher + '"')) {
        Write-Output 'NAS startup is already console-free. The running server was not changed.'
        exit 0
    }
    throw 'The existing NAS task action differs from the expected launcher; no changes were made.'
}

$backupDirectory = Join-Path $PSScriptRoot ('startup-backup-' + (Get-Date -Format 'yyyyMMdd-HHmmss-fff'))
[IO.Directory]::CreateDirectory($backupDirectory) | Out-Null
$beforeXml = Export-ScheduledTask -InputObject $task -ErrorAction Stop
[IO.File]::WriteAllText((Join-Path $backupDirectory 'E-NAS-Web-Server.before.xml'), $beforeXml, (New-Object Text.UnicodeEncoding($false, $true)))
Copy-Item -LiteralPath $oldLauncher -Destination (Join-Path $backupDirectory 'run-nas-server.ps1') -ErrorAction Stop
$action = New-ScheduledTaskAction -Execute $pythonw -Argument ('"' + $backgroundLauncher + '"') -WorkingDirectory $PSScriptRoot
Set-ScheduledTask -TaskName $task.TaskName -TaskPath $task.TaskPath -Action $action -ErrorAction Stop | Out-Null
$updated = Get-ScheduledTask -TaskName $taskName -ErrorAction Stop
if ([string]$updated.Actions[0].Execute -ne $pythonw -or
    [string]$updated.Actions[0].Arguments -ne ('"' + $backgroundLauncher + '"')) {
    throw 'The NAS task action did not match the requested console-free startup.'
}
# Verify that only Actions changed. Keep triggers, identity, settings and the
# long-running service policy exactly as they were; do not restart any process.
[xml]$beforeDocument = $beforeXml
[xml]$afterDocument = Export-ScheduledTask -InputObject $updated
$beforeDocument.Task.RemoveChild($beforeDocument.Task.Actions) | Out-Null
$afterDocument.Task.RemoveChild($afterDocument.Task.Actions) | Out-Null
if ($beforeDocument.OuterXml -cne $afterDocument.OuterXml) {
    throw 'Other task fields unexpectedly changed; the original XML is saved for recovery.'
}
Write-Output ('Updated NAS startup only; existing server kept running. Backup: ' + $backupDirectory)
