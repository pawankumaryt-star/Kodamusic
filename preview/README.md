# Preview download page

PN STREAM is an Android app, so it has no web UI for the Base44 preview to show.
This folder is the one page the preview serves: the APK behind a direct download
link, with the build it is handing out.

```
docker compose -f docker-compose.base44.yml up -d
```

`docker-compose.base44.yml` runs `server.py` (stdlib only, no dependencies) on
host port 3000, mounts this folder read-only at `/srv` and the repository at
`/src`, and keeps fetched APKs in the `apk-cache` volume at `/apk`.

## Routes

| Route | What it is |
| --- | --- |
| `/` | The download page |
| `/download/apk` | The APK itself, sent as an attachment |
| `/icon.png` | The repo's `icon.png`, shown on the page |
| `/refresh` | Retries the release fetch, then redirects to `/` |
| `/healthz` | Health probe for the compose healthcheck |

## Where the APK comes from

First match wins:

1. `APK_FILE`, an explicit path (compose environment).
2. The newest `*.apk` in the `apk-cache` volume or in `preview/apk/`.
3. The newest APK asset of the latest GitHub release for `GITHUB_REPO`
   (`PawanKumar0p/PN-STREAM`, the repo the in-app updater reads). It is fetched
   in the background at startup and cached in the volume.

So there are two ways to get a file in front of the page: publish a release
(`git tag v5.0 && git push origin v5.0`, see `RELEASING.md`), or drop an APK into
`preview/apk/`. Until one of those happens the page says no APK is published
yet - that is a state, not a failure.

**Nothing here builds the app.** Packaging belongs to CI; the sandbox has no
Android SDK and the project rule is that local work stops at
`./gradlew compileDebugKotlin`.

The APK currently in the `apk-cache` volume is `PN-STREAM-5.0.apk`, the
**minified universal release** built by hand in this sandbox because the
repository has no published release to serve and the page needs a real file to
hand out. It is 6.9 MB, against 102 MB for the debug build that used to sit
there: a debug APK carries Compose tooling and unminified DEX, so it is not a
size measurement for this app (see `CLAUDE.md` §17).

It is signed with a **development key generated in the sandbox** (`keystore/`,
gitignored), not the CI release key, and an empty marker file `.local-build`
beside it is what makes the page say so. Android will not install an official
release over it - remove the app first. Nothing in the repository depends on
that build, and it is never committed: `app/build/` and `keystore/` are both
gitignored.

To rebuild it the same way, run the release build in a throwaway JDK container
with the Android SDK and the Gradle cache mounted, because the sandbox host has
no JDK:

```
docker run --rm -v "$PWD":/app -v android-sdk:/sdk -v gradle-cache:/root/.gradle \
  -w /app -e ANDROID_HOME=/sdk -e ANDROID_SDK_ROOT=/sdk \
  -e KEYSTORE_PASSWORD=previewbuild -e KEY_ALIAS=pnstream -e KEY_PASSWORD=previewbuild \
  eclipse-temurin:21-jdk ./gradlew assembleRelease
```

Then copy `app/build/outputs/apk/release/app-universal-release.apk` into the
`apk-cache` volume as `PN-STREAM-<version>.apk`, `touch` `.local-build` next to
it, and delete any older APK there (the newest file wins).

## Sandbox notes

- The page prints its shareable link from `BASE44_PUBLIC_HOST_SUFFIX` (passed in
  by compose), never a hardcoded host.
- `BASE44_PREVIEW_MODE` is passed through for parity with the platform, though
  this server has no preview-only behaviour to gate.
- `server.py` is read once at start: editing it needs
  `docker compose -f docker-compose.base44.yml restart download`. Dropping an
  APK, or a release being published, needs no restart - the next request picks
  it up.
