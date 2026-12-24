#!/bin/sh
# Installs Budgy on Linux for the current user (no root):
#
#   curl -LsSf https://raw.githubusercontent.com/lnjStudios/Budgy/main/install.sh | sh
#
# Run it again to update. After "| sh -s --" it takes:
#   --service      start Budgy at login, without asking
#   --no-service   do not, without asking
#   --uninstall    remove Budgy; your data and backups stay
#
# BUDGY_SOURCE installs from somewhere else: a folder with the code, or another zip or wheel.

set -eu

SOURCE=${BUDGY_SOURCE:-https://github.com/lnjStudios/Budgy/archive/refs/heads/main.zip}
URL=http://127.0.0.1:8765
DATA=${XDG_DATA_HOME:-$HOME/.local/share}
UNIT=${XDG_CONFIG_HOME:-$HOME/.config}/systemd/user/budgy.service
ENTRY=$DATA/applications/budgy.desktop
ICON=$DATA/icons/hicolor/scalable/apps/budgy.svg
MARK="# Written by Budgy's install.sh"

say() { printf '%s\n' "$*"; }
fail() { say "$*" >&2; exit 1; }

has_systemd() { command -v systemctl >/dev/null 2>&1 && systemctl --user show-environment >/dev/null 2>&1; }
ours() { [ ! -e "$UNIT" ] || grep -qF "$MARK" "$UNIT"; }

find_uv() {
    UV=$(command -v uv || true)
    [ -n "$UV" ] || for UV in "$HOME/.local/bin/uv" "$HOME/.cargo/bin/uv" ""; do
        [ ! -x "$UV" ] || break
    done
    [ -n "$UV" ]
}

get_uv() {
    find_uv && return
    say "Installing uv (it runs Python programs and brings its own Python) from astral.sh..."
    script=$(mktemp)
    if command -v curl >/dev/null 2>&1; then
        curl -LsSf https://astral.sh/uv/install.sh -o "$script"
    else
        wget -qO "$script" https://astral.sh/uv/install.sh
    fi || fail "uv could not be downloaded. Check the connection and try again."
    sh "$script"
    rm -f "$script"
    find_uv || fail "uv was installed but cannot be found. Open a new terminal and run this again."
}

# Piped into sh, the script itself is on stdin, so questions go to the terminal.
ask_login() {
    ( : </dev/tty ) 2>/dev/null || return 1   # in a subshell: dash exits when this fails
    printf 'Start Budgy by itself when you log in? [Y/n] ' >/dev/tty
    read -r answer </dev/tty || return 1
    case $answer in [nN]*) return 1 ;; esac
}

write_unit() {
    mkdir -p "$(dirname "$UNIT")"
    cat >"$UNIT" <<EOF
$MARK; running that again rewrites this file.
[Unit]
Description=Budgy, personal money tracker

[Service]
Type=notify
ExecStart=$BUDGY
Environment=PYTHONUNBUFFERED=1
Restart=on-failure
RestartSec=30

[Install]
WantedBy=default.target
EOF
    systemctl --user daemon-reload
}

write_entry() {   # $1: yes when the icon can start and stop the service
    logo=$(find "$("$UV" tool dir)/budgy" -path '*/budgy/static/logo.svg' | head -n 1)
    mkdir -p "$(dirname "$ENTRY")" "$(dirname "$ICON")"
    [ -z "$logo" ] || cp "$logo" "$ICON"
    if [ "$1" = yes ]; then
        run="sh -c \"systemctl --user start budgy; exec $BUDGY --open\""
        more="Actions=stop;

[Desktop Action stop]
Name=Stop Budgy
Exec=systemctl --user stop budgy"
    else
        run="$BUDGY --open"
        more=""
    fi
    cat >"$ENTRY" <<EOF
[Desktop Entry]
Type=Application
Name=Budgy
Comment=Spending, salary plan and net worth
Exec=$run
Icon=budgy
Terminal=false
Categories=Office;Finance;
$more
EOF
    refresh_menu
}

refresh_menu() {
    command -v update-desktop-database >/dev/null 2>&1 && update-desktop-database -q "$DATA/applications" || true
}

uninstall() {
    if has_systemd && [ -e "$UNIT" ] && ours; then
        systemctl --user disable --now budgy >/dev/null 2>&1 || true
        rm -f "$UNIT"
        systemctl --user daemon-reload
    fi
    rm -f "$ENTRY" "$ICON"
    refresh_menu
    if find_uv; then
        "$UV" tool uninstall budgy || true
    fi
    say "Budgy is removed. Your data and backups are still in $DATA/budgy; delete that folder if you want them gone too."
}

main() {
    login=ask
    for arg in "$@"; do
        case $arg in
            --service) login=yes ;;
            --no-service) login=no ;;
            --uninstall) uninstall; return ;;
            *) fail "Unknown option $arg. It takes --service, --no-service or --uninstall." ;;
        esac
    done
    [ "$(uname -s)" = Linux ] || fail "This installer is for Linux only."
    [ "$(id -u)" != 0 ] || fail "Run this as yourself, not as root: Budgy installs for one user."

    get_uv
    say "Installing Budgy..."
    "$UV" tool install --quiet --reinstall-package budgy --refresh-package budgy "$SOURCE" ||
        fail "Budgy could not be installed; the reason is above."
    BUDGY=$("$UV" tool dir --bin)/budgy

    service=no
    if ! has_systemd; then
        say "No systemd for your user here, so there is no service."
    elif ! ours; then
        say "Left $UNIT as it is: it was not written by this installer."
    else
        service=yes
        was_on=no
        ! systemctl --user is-enabled --quiet budgy 2>/dev/null || was_on=yes
        was_up=no
        ! systemctl --user is-active --quiet budgy || was_up=yes
        write_unit
        if [ "$login" = ask ]; then   # an update keeps what was chosen before
            if [ "$was_on" = yes ] || ask_login; then login=yes; else login=no; fi
        fi
        if [ "$login" = yes ]; then
            systemctl --user enable --quiet budgy
        else
            systemctl --user disable --quiet budgy 2>/dev/null || true
        fi
        if [ "$login" = yes ] || [ "$was_up" = yes ]; then
            systemctl --user restart budgy ||
                say "The service did not start. Is another Budgy running? See: journalctl --user -u budgy"
        fi
    fi
    write_entry "$service"

    say ""
    say "Budgy is installed."
    say "  Open       Budgy in your app menu, or $URL while it runs"
    if [ "$service" = yes ]; then
        say "  Start      systemctl --user start budgy"
        say "  Stop       systemctl --user stop budgy   (or right-click the icon > Stop Budgy)"
        [ "$login" = yes ] || say "  At login   systemctl --user enable budgy"
        [ -n "${DISPLAY:-}${WAYLAND_DISPLAY:-}" ] || say "  Logged out loginctl enable-linger   (on a server: keeps it running)"
    else
        say "  Start      $BUDGY   (Ctrl+C stops it)"
    fi
    say "  Try it     $BUDGY --demo   (made-up data)"
    say "  Update     run this installer again"
    say "  Remove     run it with --uninstall; your data stays"
    say "  Your data  $DATA/budgy"
}

main "$@"   # last, so a download cut short runs nothing
