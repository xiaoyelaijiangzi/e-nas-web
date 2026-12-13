$python = Join-Path $env:LOCALAPPDATA 'Programs\Python\Python314\python.exe'
$script = Join-Path $PSScriptRoot 'nas_web_v2.py'
$stdout = Join-Path $PSScriptRoot 'nas-server.log'
$stderr = Join-Path $PSScriptRoot 'nas-server-error.log'

Set-Location -LiteralPath $PSScriptRoot
$process = Start-Process -FilePath $python -ArgumentList ('"' + $script + '"') -WorkingDirectory $PSScriptRoot -WindowStyle Hidden -RedirectStandardOutput $stdout -RedirectStandardError $stderr -PassThru
$process.WaitForExit()
exit $process.ExitCode
