#!/bin/sh
# Build Budgy and open it on a phone. VS Code's tasks call this (.vscode/tasks.json).
#   ./run.sh nord6 | vivo_t4 | phone          build, install, open (an emulator is started if it is not running)
#   ./run.sh <which> logs                     Budgy's own log lines, live
#   ./run.sh apk                              the signed app to send to someone: ~/Downloads/Budgy-<version>.apk
#   ./run.sh release ["what is new"]          the same, put on GitHub for the phones to update themselves from (public)
set -e
cd "$(dirname "$0")"
export ANDROID_HOME="${ANDROID_HOME:-$HOME/Android/Sdk}"
adb="$ANDROID_HOME/platform-tools/adb"   # not /usr/bin/adb: two versions keep restarting each other's server
app=com.lnjstudios.budgy.debug
which=${1:?Which one? nord6, vivo_t4, phone or apk}
do=${2:-run}

if [ "$which" = apk ] || [ "$which" = release ]; then
    if [ "$which" = release ]; then
        repo=lnjStudios/Budgy
        [ "$(gh api "repos/$repo" --jq .permissions.push 2>/dev/null)" = true ] || { echo "GitHub did not let you in. Log in with: gh auth login -h github.com -p ssh -w (as an account that can write to $repo)"; exit 1; }
        git fetch -q origin main
        git merge-base --is-ancestor HEAD origin/main || { echo "Push your commits first (git push): the release points at them."; exit 1; }
        code=$(sed -n 's/.*getOrElse("\([0-9]*\)").toInt().*/\1/p' app/build.gradle.kts)
        out=$(curl -fsSL "https://github.com/$repo/releases/latest/download/latest.json" 2>/dev/null | sed -n 's/.*"code": *\([0-9]*\).*/\1/p')
        [ "$code" -gt "${out:-0}" ] || { echo "Version $out is already out: raise versionCode and versionName in app/build.gradle.kts first."; exit 1; }
    fi
    for k in BUDGY_KEYSTORE BUDGY_KEY_PASSWORD; do
        grep -qs "^$k=" "${GRADLE_USER_HOME:-$HOME/.gradle}/gradle.properties" || { echo "$k is not in ~/.gradle/gradle.properties yet: see Identity and signing in AGENTS.md."; exit 1; }
    done
    ./gradlew --console=plain -q testDebugUnitTest assembleRelease
    to="${OUT:-$HOME/Downloads}/Budgy-$(sed -n 's/.*versionName = "\(.*\)".*/\1/p' app/build.gradle.kts).apk"
    "$ANDROID_HOME/build-tools/36.0.0/apksigner" verify app/build/outputs/apk/release/app-release.apk
    cp app/build/outputs/apk/release/app-release.apk "$to"
    echo "Signed: $to"
    [ "$which" = release ] || exit 0
    name=$(basename "$to"); version=${name#Budgy-}; version=${version%.apk}
    tmp=$(mktemp -d); trap 'rm -rf "$tmp"' EXIT
    python3 -c 'import json, sys; print(json.dumps(dict(code=int(sys.argv[1]), name=sys.argv[2], file=sys.argv[3], sha256=sys.argv[4], news=sys.argv[5])))' \
        "$code" "$version" "$name" "$(sha256sum "$to" | cut -d' ' -f1)" "${2:-}" > "$tmp/latest.json"
    # Apps up to 0.14 look only at this branch (one commit, replaced each time). Drop it once every phone is past that.
    tree=$(printf '100644 blob %s\t%s\n' "$(git hash-object -w "$to")" "$name" "$(git hash-object -w "$tmp/latest.json")" latest.json | git mktree)
    git push --force origin "$(git commit-tree "$tree" -m "Budgy for Android $version"):refs/heads/app-release"
    # The phones read the repo's latest release: one for anything else must be made with --latest=false.
    gh release create "app-v$version" "$to" "$tmp/latest.json" -R "$repo" --target "$(git rev-parse HEAD)" --title "Budgy for Android $version" --notes "${2:-}" --latest
    echo "Out: phones pick up $name within a few hours."
    exit
fi

serials() { "$adb" devices | awk -v want="$1" 'NR > 1 && $2 == "device" && (($1 ~ /^emulator-/) == (want == "emulator")) { print $1 }'; }
find_it() {
    if [ "$which" = phone ]; then serials phone | head -1; return; fi
    for s in $(serials emulator); do
        [ "$("$adb" -s "$s" emu avd name 2>/dev/null | head -1 | tr -d '\r')" = "$which" ] && { echo "$s"; return; }
    done
    return 0
}

serial=$(find_it)
if [ -z "$serial" ] && [ "$which" = phone ]; then
    echo "No phone found. Plug it in, turn on USB debugging (Settings > Developer options), and allow this laptop on its screen."
    exit 1
elif [ -z "$serial" ]; then
    [ "$do" = logs ] && { echo "$which is not running."; exit 1; }
    echo "Starting $which..."
    setsid ./emu.sh "$which" > "${TMPDIR:-/tmp}/budgy-$which.log" 2>&1 < /dev/null &
    n=0
    while serial=$(find_it); [ -z "$serial" ] || [ "$("$adb" -s "$serial" shell getprop sys.boot_completed 2>/dev/null | tr -d '\r')" != 1 ]; do
        n=$((n + 1)); [ $n -gt 90 ] && { echo "$which did not start. Its log: ${TMPDIR:-/tmp}/budgy-$which.log"; exit 1; }
        sleep 1
    done
fi

pid() { "$adb" -s "$serial" shell pidof "$app" | tr -d '\r'; }
if [ "$do" = logs ]; then
    [ -n "$(pid)" ] || { echo "Budgy is not running on $which."; exit 1; }
    exec "$adb" -s "$serial" logcat -v color -v time --pid="$(pid)"
fi

./gradlew --console=plain -q assembleDebug
"$adb" -s "$serial" install -r app/build/outputs/apk/debug/app-debug.apk
"$adb" -s "$serial" shell am start -n "$app/com.lnjstudios.budgy.MainActivity" > /dev/null
echo "Budgy is open on $which."
