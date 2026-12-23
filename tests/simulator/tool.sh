#!/bin/sh
# One tool of the simulated device, chosen by the name it is started under. Its state is the files in $SIM; with
# SIM_COST set it also takes about as long as on a phone (the figures were measured on a Xiaomi on 2026-12-22).
name=${0##*/}
app=com.example.app

cost() { [ -z "$SIM_COST" ] || sleep "$1"; }
setting() { cat "$SIM/settings/$1/$2" 2>/dev/null || echo null; }
put() { printf '%s\n' "$3" >"$SIM/settings/$1/$2"; }
front() { [ "$(cat "$SIM/front")" = app ] && tail -n 1 "$SIM/stack" || cat "$SIM/front"; }
pid() { cat "$SIM/pid" 2>/dev/null; }
say() { printf '%s.000 %5d %5d I %s: %s\n' "$(/bin/date '+%m-%d %H:%M:%S')" "$1" "$1" "$2" "$3" >>"$SIM/log"; }  # pid, tag, message

start_process() {
    [ -s "$SIM/pid" ] && return
    n=$(($(cat "$SIM/pids") + 1)); echo $n >"$SIM/pids"; echo $n >"$SIM/pid"
    say 900 ActivityManager "Start proc $n:$app/u0a200 for top-activity {$app/$app.MainActivity}"
    while IFS= read -r line; do say $n okhttp.OkHttpClient "$line"; done <"$SIM/calls"
}

show() {  # the app's activity $1 is now in front
    say 900 ActivityTaskManager "START u0 {flg=0x10000000 cmp=$app/$1} from uid 10200"
    say 900 ActivityTaskManager "Displayed $app/$1: +210ms"
}

case "$name $1 $2" in
"settings get "*) cost 0.03; setting "$2" "$3" ;;
"settings put "*) cost 0.03; put "$2" "$3" "$4" ;;
"settings delete "*) cost 0.03; rm -f "$SIM/settings/$2/$3" ;;
"getprop  ") cost 0.03; cat "$SIM/props" ;;
"getprop "*) sed -n "s/^\[$1\]: \[\(.*\)\]$/\1/p" "$SIM/props" ;;
"dumpsys activity "*)
    cost 0.15
    if [ "$(cat "$SIM/front")" = app ]; then
        awk '{a[NR] = $0} END {for (i = NR; i > 0; i--) printf "      * Hist  #%d: ActivityRecord{1a%d u0 %s t12}\n", i - 1, i, a[i]
            printf "    topResumedActivity=ActivityRecord{1a%d u0 %s t12}\n", NR, a[NR]}' "$SIM/stack"
    else
        printf '      * Hist  #0: ActivityRecord{2b u0 %s t7}\n    topResumedActivity=ActivityRecord{2b u0 %s t7}\n' "$(front)" "$(front)"
    fi ;;
"dumpsys window windows")
    cost 0.15
    [ ! -f "$SIM/drawing" ] || { rm -f "$SIM/drawing"; exit; }  # the app draws itself again: no window for a moment
    night=; [ "$(cat "$SIM/night")" = yes ] && night=" night"
    rotation=0; [ "$(setting system accelerometer_rotation)" = 0 ] && rotation=$(($(setting system user_rotation | sed 's/null/0/') * 90))
    width=$((1080 * 160 / $(cat "$SIM/density" 2>/dev/null || echo 420)))
    echo "  Window #3 Window{9c u0 $app/$app.MainActivity}:"
    echo "    mLastReportedConfiguration={$(setting system font_scale) 602mcc3mnc [en_US] ldltr sw${width}dp w${width}dp h842dp 420dpi nrml long port$night finger winConfig={ mRotation=ROTATION_$rotation} s.7}" ;;
"dumpsys window "*)
    cost 0.1
    echo "    isKeyguardShowing=$(cat "$SIM/locked")"
    echo "    mCurrentRotation=ROTATION_0"
    echo "      InsetsSource id=8001 type=statusBars frame=[0,0][1080,63] visible=true sideHint=TOP" ;;
"dumpsys gfxinfo "*)
    cost 0.05
    printf '** Graphics info for pid %s [%s] **\nTotal frames rendered: 120\nJanky frames: 6 (5.00%%)\nHISTOGRAM: 5ms=100 16ms=14 32ms=6\n' "$(pid)" "$app" ;;
"dumpsys meminfo "*) cost 0.3; echo "           TOTAL PSS:   151000" ;;
"dumpsys battery "*) printf '  level: 80\n  temperature: 301\n' ;;
"dumpsys package "*) cat "$SIM/package" ;;
"dumpsys connectivity "*)
    if [ "$(setting global wifi_on)$(setting global mobile_data)" = 00 ]; then echo "Active default network: none"; else echo "Active default network: 101"; fi ;;
"wm size "*) echo "Physical size: 1080x2400" ;;
"wm density ") echo "Physical density: 420"; [ ! -s "$SIM/density" ] || echo "Override density: $(cat "$SIM/density")" ;;
"wm density reset") rm -f "$SIM/density" ;;
"wm density "*) echo "$2" >"$SIM/density"; : >"$SIM/drawing" ;;
"pm list packages") printf 'package:com.android.settings\npackage:%s\n' "$app" ;;
"pm list features") printf 'feature:android.hardware.telephony\nfeature:android.hardware.touchscreen\n' ;;
"pm revoke "*) sed -i.bak "s/$3: granted=true/$3: granted=false/" "$SIM/package"; rm -f "$SIM/pid" ;;
"pm grant "*) sed -i.bak "s/$3: granted=false/$3: granted=true/" "$SIM/package" ;;
"pm "*) ;;
"cmd uimode night") [ -z "$3" ] && echo "Night mode: $(cat "$SIM/night")" || { echo "$3" >"$SIM/night"; echo false/false >"$SIM/override"; } ;;
"dumpsys uimode ") echo "  mNightMode=0 ($(cat "$SIM/night"))  mOverrideOn/Off=$(cat "$SIM/override")" ;;
"cmd package "*) echo "  $app/$app.MainActivity" ;;
"cmd "*) cost 0.03 ;;
"svc wifi "*|"svc data "*)  # it answers at once; the setting follows when the radio has changed
    [ "$1" = wifi ] && setting=wifi_on || setting=mobile_data
    [ "$2" = enable ] && value=1 || value=0
    (sleep "$(cat "$SIM/radio_takes")"; put global $setting $value) >/dev/null 2>&1 </dev/null & ;;
"svc "*) ;;
"am start "*)
    cost 0.4
    start_process
    target=$(echo "$*" | sed -n "s#.*-n '\{0,1\}$app/\([^ ']*\).*#\1#p"); id=$(echo "$*" | sed -n 's#.*screen=\([A-Za-z]*\).*#\1#p')
    case "$target" in .*) target=$app$target ;; esac
    if [ -n "$id" ]; then target=$app.${id}Activity; fi
    case "$*" in *--activity-clear-task*) : >"$SIM/stack" ;; esac
    if [ ! -s "$SIM/stack" ]; then
        echo "$target" >"$SIM/root"
        [ "$target" = "$app.MainActivity" ] || echo "$app/$app.MainActivity" >"$SIM/stack"
    elif [ "$(cat "$SIM/root")" = "$target" ]; then  # the task began with this intent: Android only shows it
        echo app >"$SIM/front"
        echo "Warning: Activity not started, its current task has been brought to the front"; exit
    fi
    echo "$app/$target" >>"$SIM/stack"
    echo app >"$SIM/front"
    show "$target"
    printf 'Starting: Intent { cmp=%s/%s }\nStatus: ok\nLaunchState: COLD\nTotalTime: 321\nWaitTime: 330\nComplete\n' "$app" "$target" ;;
"am force-stop "*) rm -f "$SIM/pid"; : >"$SIM/stack"; echo com.android.launcher/.Home >"$SIM/front" ;;
"am kill "*) [ "$(cat "$SIM/front")" = app ] || rm -f "$SIM/pid" ;;
"input keyevent KEYCODE_HOME") cost 0.1; echo com.android.launcher/.Home >"$SIM/front" ;;
"input keyevent KEYCODE_BACK")
    cost 0.1
    [ "$(cat "$SIM/front")" = app ] || { echo app >"$SIM/front"; exit; }
    sed -i.bak '$d' "$SIM/stack"
    [ -s "$SIM/stack" ] || echo com.android.launcher/.Home >"$SIM/front" ;;
"uiautomator dump "*)
    cost 2.8
    shown=$(front); shown=${shown##*.}
    [ -f "$SIM/screens/$shown.xml" ] || { echo "ERROR: could not get idle state."; exit 1; }
    cp "$SIM/screens/$shown.xml" "$2"; echo "UI hierchary dumped to: $2" ;;
"screencap  ") cost 0.35; cat "$SIM/picture" ;;
"ps "*) cost 0.03; echo "  PID    RSS NAME"; [ ! -s "$SIM/pid" ] || printf '%5s 181000 %s\n' "$(pid)" "$app"; echo "  900  90000 system_server" ;;
"pidof "*) pid ;;
"pkill "*uiautomator) ;;  # a dump here ends with its shell
"pkill "*) [ ! -s "$SIM/monkey" ] || kill "$(cat "$SIM/monkey")" 2>/dev/null ;;
"date "*) /bin/date "$(echo "$1" | sed 's/%N/000000000/')" ;;
"df "*) printf 'Filesystem 1K-blocks Used Available Use%% Mounted on\n/dev/x 1000000 1 900000 1%% /data\n' ;;
"log -t "*) say 2000 "$2" "$3" ;;
*) echo "$name: the simulator does not know: $*" >&2; exit 127 ;;
esac
