# Installs Budgy on Windows for the current user (no administrator). In PowerShell:
#
#   irm https://raw.githubusercontent.com/lnjStudios/Budgy/main/install.ps1 | iex
#
# Run it again to update. With options, the line becomes:
#
#   & ([scriptblock]::Create((irm https://raw.githubusercontent.com/lnjStudios/Budgy/main/install.ps1))) -Uninstall
#
#   -Startup     start Budgy at sign-in, without asking
#   -NoStartup   do not, without asking
#   -Uninstall   remove Budgy; your data and backups stay
#
# $env:BUDGY_SOURCE installs from somewhere else: a folder with the code, or another zip or wheel.
# Plain ASCII only: Windows PowerShell 5.1 misreads anything else.

param([switch]$Startup, [switch]$NoStartup, [switch]$Uninstall)

function Install-Budgy {
    param([bool]$Startup, [bool]$NoStartup, [bool]$Uninstall)
    $ErrorActionPreference = 'Stop'   # in here only: piped into iex, this runs in the user's own session

    $source = if ($env:BUDGY_SOURCE) { $env:BUDGY_SOURCE } else { 'https://github.com/lnjStudios/Budgy/archive/refs/heads/main.zip' }
    $data = Join-Path $env:LOCALAPPDATA 'budgy'
    $programs = [Environment]::GetFolderPath('Programs')
    $open = Join-Path $programs 'Budgy.lnk'
    $stop = Join-Path $programs 'Stop Budgy.lnk'
    $atSignIn = Join-Path ([Environment]::GetFolderPath('Startup')) 'Budgy.lnk'
    # The Budgy the shortcuts start: pythonw.exe, which has no console window.
    $find = "Get-CimInstance Win32_Process | Where-Object { `$_.Name -eq 'pythonw.exe' -and `$_.CommandLine -like '*-m budgy*' }"
    $kill = "$find | ForEach-Object { Stop-Process -Id `$_.ProcessId -Force -ErrorAction SilentlyContinue }"

    function Find-Uv {
        $found = Get-Command uv -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1
        if ($found) { return $found.Source }
        $usual = Join-Path $env:USERPROFILE '.local\bin\uv.exe'
        if (Test-Path $usual) { return $usual }
    }

    function New-Shortcut($path, $target, $arguments, $icon, $about) {
        $link = (New-Object -ComObject WScript.Shell).CreateShortcut($path)
        $link.TargetPath = $target
        $link.Arguments = $arguments
        $link.WorkingDirectory = $env:USERPROFILE
        $link.IconLocation = $icon
        $link.Description = $about
        $link.Save()
    }

    if ($env:OS -ne 'Windows_NT') { throw 'This installer is for Windows only. On Linux, use install.sh.' }
    $uv = Find-Uv

    if ($Uninstall) {
        Invoke-Expression $kill
        Start-Sleep -Seconds 1
        Remove-Item $open, $stop, $atSignIn -ErrorAction SilentlyContinue
        if ($uv) { & $uv tool uninstall budgy }
        Write-Host "Budgy is removed. Your data and backups are still in $data; delete that folder if you want them gone too."
        return
    }

    if (-not $uv) {
        Write-Host 'Installing uv (it runs Python programs and brings its own Python) from astral.sh...'
        # In a PowerShell of its own: uv's installer refuses to run under the default execution policy.
        powershell.exe -NoProfile -ExecutionPolicy Bypass -Command 'irm https://astral.sh/uv/install.ps1 | iex'
        $uv = Find-Uv
        if (-not $uv) { throw 'uv could not be installed. Check the connection, open a new PowerShell and run this again.' }
    }

    $wasUp = [bool](Invoke-Expression $find)
    if ($wasUp) {   # Windows cannot replace files in use
        Write-Host 'Stopping Budgy to update it...'
        Invoke-Expression $kill
        Start-Sleep -Seconds 1
    }
    Write-Host 'Installing Budgy...'
    & $uv tool install --quiet --reinstall-package budgy --refresh-package budgy $source
    if ($LASTEXITCODE -ne 0) {
        throw 'Budgy could not be installed; the reason is above. If a Budgy is open in a terminal, stop it with Ctrl+C and run this again.'
    }

    $tool = Join-Path (& $uv tool dir) 'budgy'
    $python = Join-Path $tool 'Scripts\pythonw.exe'
    $icon = Join-Path $tool 'Lib\site-packages\budgy\logo.ico'
    New-Shortcut $open $python '-P -m budgy --open' $icon 'Spending, salary plan and net worth'
    New-Shortcut $stop 'powershell.exe' "-NoProfile -WindowStyle Hidden -Command `"$kill`"" $icon 'Stop the Budgy running in the background'

    # An update keeps a yes given before.
    $yes = $Startup -or (-not $NoStartup -and ((Test-Path $atSignIn) -or
        (Read-Host 'Start Budgy by itself when you sign in? [Y/n]') -notmatch '^\s*n'))
    if ($yes) {
        New-Shortcut $atSignIn $python '-P -m budgy' $icon 'Budgy, in the background'
    } else {
        Remove-Item $atSignIn -ErrorAction SilentlyContinue
    }
    if ($yes -or $wasUp) {
        Start-Process $python -ArgumentList '-P -m budgy' -WorkingDirectory $env:USERPROFILE
    }

    $command = Join-Path (& $uv tool dir --bin) 'budgy.exe'
    Write-Host ''
    Write-Host 'Budgy is installed.'
    Write-Host '  Open       Budgy in the Start menu, or http://127.0.0.1:8765 while it runs'
    Write-Host '  Stop       Stop Budgy in the Start menu'
    Write-Host "  Try it     & '$command' --demo   (made-up data)"
    Write-Host "  Trouble    & '$command'   (shows what it says; Ctrl+C stops it)"
    Write-Host '  Update     run this installer again'
    Write-Host '  Remove     run it with -Uninstall; your data stays'
    Write-Host "  Your data  $data"
    Write-Host 'If Windows asks about network access: only phone form updates over Wi-Fi need it.'
}

Install-Budgy -Startup $Startup -NoStartup $NoStartup -Uninstall $Uninstall
