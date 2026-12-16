# 0002 Strata is Python, standard library only, and wraps the tools on the device

Status: Proposed
Date: 2026-12-16

## Context
The team wants a stress tester that works on any connected emulator or phone, gathers statistics, never stops on a failure, and is as light as possible. Jenkins has no emulator, so it runs on developers' machines (macOS and Windows). Android already ships Monkey, `am`, `wm`, `settings`, `svc`, `cmd`, `dumpsys`, `logcat`, `screencap` and `uiautomator`.

## Decision
- Strata is a Python 3.9+ command-line tool using only the standard library at runtime.
- It writes no input engine, detector or profiler of its own: it drives the device tools through `adb` and adds orchestration, recovery, grouping, replay and reports.
- The app under test is not changed in any way.

## Consequences
- Nothing to install on the device, and only Python on the computer. Windows users install Python once.
- Parsing tool output is the fragile part: every parser gets tests on real recorded output, and a parse failure is a Strata error on that test, not a crash of the run.
- Features that need app code (bad-backend responses) stay outside Strata.

## Alternatives considered
- **Java single-file program**: no install for Android developers, but more code for the same result. The product owner chose Python on 2026-12-16.
- **Shell script**: macOS and Linux only, hard to test.
- **Gradle task**: adds Gradle configuration time to every run and nothing a script can't do.
- **Build on Appium or Firebase Test Lab**: heavy, or cloud-only while the app's backend is on the internal network.
