# The future of Strata: design and plan

Status: Proposed, 2026-12-22. Stage 0 is under way on a phone; the first version of stage 1 is built and ran on the simulated phone only. The owner starts each stage by name.

## The idea

A developer changes a screen and types one command. About a minute later they know whether they broke it, which line did it, and how to see it again.

```
$ strata check
Changed: 3 files. Screens that use them: MyUsage, Bundles.

MyUsage   9 of 14 buttons   rotated, killed and reopened   ok
Bundles   4 of 11 buttons   rotated                        CRASH

  Tapped "Renew" after a rotation
  IllegalStateException: bundle is null
  BundlesFragment.kt:142  changed by you, not committed
  See it again:  strata replay F-0001 --run latest

58 s. The phone is as it was.
```

(An example of the wanted output, not a real run.)

## What it stands on

| Needed | Today |
|---|---|
| Open one screen directly | There: 255 of the 256 screens in the MyEtisalat catalogue have a deep link |
| Which screens a change touches | `codesoul check` answers it, as text only. It needs a `--json` output (open decision D1) |
| Which button was tapped | Strata knows the labels it taps, and does not write them into a finding |
| Which buttons a screen has | In every look at the screen, and thrown away afterwards |
| Is it slower than before | Frames, CPU and memory per screen are stored after each run; nothing compares them |
| See it again | `strata replay` |

## The hard part: a minute is short

On the simulated phone a run needs about 7 s before the first tap and about 4 s per tap. A minute is therefore about 8 taps, and 8 random taps prove little. Two answers, both needed:

1. **Choose taps, do not draw them.** Each button of the screen once, the ones never tapped before first, remembered from run to run. Eight chosen taps say more than eighty random ones.
2. **Make the look cheaper, not the tap.** Measured on a phone (Xiaomi 25080RABDG, Android 17, 2026-12-22, the app's home screen with 129 nodes, medians of 4 to 6):

   | Step | Time |
   |---|---|
   | Look at the screen (`uiautomator dump`) | 2.8 s, of which 1.1 s is the start of the tool |
   | The same with `--compressed` | 2.6 s |
   | Start Monkey with an empty list | 0.5 s |
   | Ask what is in front | 0.07 s |

   One Monkey that stays open is no way out: on Android 17 `monkey --port` crashes in Android's own code (`UiAutomation`, a null `Looper`) when it is asked its first question, and it would have saved 0.5 s at most. So plan stage 1 for about 8 taps a minute. More needs a cheaper look, and that is an open question.

## Stages

Each stage is useful alone, and each ends with a question that can stop the plan.

### Stage 0: prove it on a phone (small)
One run on a real phone with a test build: a deliberate crash, network off and on, a pulled cable. In the same session, measure a tap and try the open Monkey.
**So far (2026-12-22):** the two measurements are done (above). First run on the phone: MyUsage, recipe `sweep` (no taps), production with the owner's yes, one crash sent from outside (`am crash`), 112 s, run `2026-12-22_11-26-47`.
- Worked: the crash was found once, with its stack and a screenshot; the app was opened again and the run went on; settings (both copies of auto-rotate too) and permissions were back at the end, except the first point below.
- Six faults, all in Strata, all fixed the same day: dark mode "auto, but dark for now" was not put back exactly (it is now left alone); `sweep` had room for 5 of its 8 stressors; a screen opened again could stay on the old page; after process death and background the app landed on its home screen; one crash led to two recoveries and named the wrong stressor; the large-screen effect was read too early.

**Second run (2026-12-22, the same test after the fixes):** run `2026-12-22_11-38-01`, 215 s, complete. 10 bursts, none cut. The crash was found in its own burst with one recovery. After process death and after background the app came back on MyUsage. Offline was applied and the network came back. No setting or permission of the phone differed afterwards.
- Two of the 8 stressors had no effect: rotation (the app is locked to portrait) and permissions (Android kept `ACCESS_LOCAL_NETWORK`; Strata no longer picks one that Android granted by itself). The run also reported a call the app had cancelled as an error (`Socket closed`); that is counted as cancelled now. Both changes came after this run and were not tried on the phone.
- Still open: a pulled cable, taps, and the replay of a real crash (these last two need a test build).
**Go on when:** the crash is found and replayed, and the phone is as it was.

### Stage 1: `strata check` (medium)
**Built (2026-12-22), not yet run on a phone** (the staging build is installed, and its server needs a VPN)**:** all four points below, and from stage 2 the button and the line in a finding. On the simulated phone, slowed down to the times measured above, a screen with 7 buttons takes about a minute: each button once, one rotation, one process death. A button that opens another screen costs one Back.
Left out for now: replaying each crash once by itself before it is shown. It would double the time of a check that finds something.

- `strata check MyUsage` for a named screen, `strata check --here` for the one on the phone now.
- Taps by coverage; then one rotation and one process death, the two that break most screens.
- A time limit instead of an event count: 60 s, `--minutes 5` for more.
- The short answer above, exit code 0 or 1, details in the report.

**Go on when:** three developers use it in one week without being asked.

### Stage 2: point at the code (medium)
**Built (2026-12-22), simulated phone only:** the button, the line, who changed it last or that you did and have not committed it, and `strata known`. Also built: `strata check` without a screen (`strata/changed.py`). It needs `codesoul check --json` (Codesoul `foundation` from 8987fa1f, T-260) and an index made with that version (`codesoul index`); with an older Codesoul only changed activities themselves are found. Tried on a copy of MyEtisalat: about 2 s, the right screens for an adapter, a fragment, a base class and a view model; layouts are not followed. Left: marking a finding as known on the web page.

- The finding names the button tapped, from the last look at the screen.
- The first line of the app in the stack, who changed it last, and whether this change touched it. From git; more from Codesoul when it is there.
- `strata check` without a screen takes the screens of the uncommitted change (needs Codesoul's JSON).
- Mark a finding as known, so that new ones stand out.

**Go on when:** a developer can fix a finding without opening the report.

### Stage 3: before and after (medium)
- `strata check --against main`: the same taps on both builds, on the same phone, with a verdict per screen: slower, more memory, or no clear difference.
- It says "no clear difference" unless the gap is larger than the noise between repeated runs. A wrong alarm costs more trust than a missed one.

**Go on when:** ten repeated runs of one unchanged build raise no alarm.

### Stage 4: coding agents (small, after 1 and 2)
- One small JSON answer: what broke, where, how to see it again. No log reading.
- The loop in the skill file: change, build, `strata check`, fix, `strata replay` to prove it, at most three rounds.
- Never production: an agent cannot give the two production flags. A person starts those runs.

## What we will not build
- **Written test cases.** Maestro does that.
- **A cloud or a device farm.** It would need accounts, servers and private data off the computer.
- **iOS.** None of the device tools carry over.
- **More stressors**, until `strata check` is used every week. The nine we have cover the common breaks.
- **A program installed on the phone**, unless stage 0 shows that a tap cannot get cheaper without it.

## What could go wrong

| Risk | What we do |
|---|---|
| Too slow to use daily | Stage 0 measures it before stage 1 is built |
| False alarms | A crash is shown with its stack, its last button and a replay command; replaying it by itself first is an option when alarms turn out false |
| A login that expires in the middle | Already stops the run; `check` says it in one line |
| Taps cost money | The rules of today stay on: test servers by default, no Pay, price or web view |
| It only fits MyEtisalat | From stage 1 on, try each stage on one second app |

## How we know it works
1. From the command to the answer: under 60 s for one screen.
2. Share of findings that were real: at least 9 of 10.
3. Developers who ran it this week without being asked. This one decides.
