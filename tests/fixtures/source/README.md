# Source fixtures

A made-up app source folder for the profile builder (step 4c): `DeeplinkRegistry.kt` (5 entries: one case-insensitive duplicate, two screens sharing `HomeActivity`), `values/strings.xml`, `values-ar/strings.xml` and a Retrofit interface. Written, not recorded; it names no real app. Most tests read it in place (the build only reads); the tests that change or add files, and the no-write test, work on a temp copy. `values/extra_texts.xml` holds a blocked text outside `strings.xml`.
