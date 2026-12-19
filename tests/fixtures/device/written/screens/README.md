# Written screen-opening output

These files were written from the documented format of each command, not recorded; T-003 replaces them with recorded output.

Values are made up; the package is `com.etisalat` and the build is the one in `../dumpsys-package-com.etisalat.txt`.

| File | Command the code sends |
|---|---|
| `am-start-ok.txt` | `am start -W ...` (the part with `TotalTime`) |
| `am-start-error.txt` | `am start -W ...` for a class that does not exist |
| `activities-home.txt`, `activities-usage.txt`, `activities-main.txt`, `activities-pin.txt` | `dumpsys activity activities \| grep -E 'topResumedActivity\|ResumedActivity:'` with that activity in front |
| `window-unlocked.txt`, `window-locked.txt` | `dumpsys window \| grep -E 'mKeyguardShowing\|isKeyguardShowing'` |
| `ui-dump-card-list.xml` | `cat /data/local/tmp/strata-ui.xml` after `uiautomator dump`, a screen with resource id `AdminTool.CardList`, Arabic text and a clickable child `com.etisalat:id/card_row` |
| `ui-dump-pay.xml` | written UI dump for `strata/elements.py`: clickable buttons `Pay now`, `CONFIRM`, `Buy bundle`, `Subscribe`, `Details`, Arabic `ادفع الآن`, `تأكيد`, `إِشْتَرِك` (hamza, tashkeel), a clickable layout with a child saying `Pay`, and a button at the screen edge |
| `ui-dump-home.xml` | the same for a screen without a marker |
| `front-task-api37.txt`, `front-task-api26.txt` | `screens.FRONT_TASK_COMMAND` (`dumpsys activity activities` filtered to the resumed record and the `* Hist` records): API 37 with two records in the resumed task and one launcher record in another task; API 26 with `mResumedActivity:` and one record |
| `ui-dump-account.xml` | written UI dump for the account-changing skip words (T-006 D10): buttons `Log out`, `Delete address`, `Remove device`, `Balance transfer`, `Redeem`, Arabic `تسجيل الخروج`, `حذف`, `إزالة`, `تحويل الرصيد`, `استبدال النقاط`, and `Details` |
| `ui-dump-big-card.xml` | written UI dump of a big clickable container (68% of the input area) holding four labelled TextViews, for the inner points (T-006 D11) |
