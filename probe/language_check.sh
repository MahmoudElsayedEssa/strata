#!/bin/sh
S="$1"
OUT="$2"
a() { adb -s "$S" shell "$@" 2>&1 | grep -v "Broken pipe"; }
dump() {
  a "input keyevent KEYCODE_WAKEUP; uiautomator dump /data/local/tmp/u.xml >/dev/null; cat /data/local/tmp/u.xml; rm -f /data/local/tmp/u.xml"
}
count() {
  python3 -c '
import re, sys
x = sys.stdin.read()
texts = re.findall(r"text=\"([^\"]{2,})\"", x)
pk = sorted(set(re.findall(r"package=\"([^\"]+)\"", x)))
ar = sum(1 for t in texts if re.search(r"[؀-ۿ]", t))
en = sum(1 for t in texts if re.search(r"[A-Za-z]{3,}", t))
print(f"packages={pk} texts={len(texts)} arabic_texts={ar} english_texts={en}")
print("sample:", texts[:12])
'
}
mkdir -p "$OUT"
ORIG=$(a "cmd locale get-app-locales com.etisalat")
echo "original: $ORIG"
a "am start -W -n com.etisalat/.IconDefault" >/dev/null; sleep 8
echo "front before: $(a 'dumpsys activity activities | grep -m1 ResumedActivity:')"
dump | count | tee "$OUT/ui-before-language.txt"
a "cmd locale set-app-locales com.etisalat --locales ar"; sleep 2
a "am start -W -n com.etisalat/.IconDefault" >/dev/null; sleep 8
echo "front after: $(a 'dumpsys activity activities | grep -m1 ResumedActivity:') pid=$(a pidof com.etisalat)"
dump | count | tee "$OUT/ui-after-ar.txt"
a "cmd locale set-app-locales com.etisalat --locales ''"
echo "restored: $(a 'cmd locale get-app-locales com.etisalat')"
