# Releasing PN STREAM

PN STREAM ships from GitHub Releases. The in-app update check
(`UpdateRepository`) reads `releases/latest` for
`BuildConfig.GITHUB_REPO` (`PawanKumar0p/PN-STREAM`), compares the tag against
the installed `versionName`, and offers the matching APK from that release.

## One-time setup

Add these repository secrets (Settings → Secrets and variables → Actions). They
are read by `.github/workflows/build.yml`; none of them belong in the source
tree.

| Secret | What it is |
| --- | --- |
| `KEYSTORE_BASE64` | `base64 -w0 keystore.jks` of the release keystore |
| `KEYSTORE_PASSWORD` | Store password for that keystore |
| `KEY_ALIAS` | Key alias inside it |
| `KEY_PASSWORD` | Key password |

The keystore must stay the same between releases: Android only installs an
update over an existing app when both are signed by the same key. Losing it
means every user has to uninstall and reinstall.

Optional, for beta delivery of PR builds to a Telegram chat: the
`TELEGRAM_APK_CHAT_ID` repository *variable* plus a `TELEGRAM_BOT_TOKEN` secret.
Left unset, that step is skipped.

## Cutting a release

1. Set `versionCode` (must increase) and `versionName` in
   `app/build.gradle.kts`.
2. Commit.
3. Tag and push the tag:

   ```bash
   git tag v5.0
   git push origin v5.0
   ```

The `publish-release` job then builds `assembleRelease bundleRelease` and
publishes a GitHub Release carrying:

- `PN-STREAM.apk` — universal build, installs on any supported device
- `PN-STREAM-universal.apk` — the same file under the name the updater's
  universal fallback matches
- `PN-STREAM-arm64-v8a.apk`, `PN-STREAM-armeabi-v7a.apk` — smaller per-ABI
  builds; the updater prefers the one matching the device
- `PN-STREAM.aab` — app bundle for store distribution
- `PN-STREAM.zip` — source tree of the release

The release title becomes `PN STREAM <versionName>`, and its notes list the
assets, which is what the update screen shows as "What's new" when the release
body is read.

## Notes

- Packaging happens only in CI. Local work stops at
  `./gradlew compileDebugKotlin` and `./gradlew testDebugUnitTest`.
- The updater hands the APK URL to the browser and the platform installer. The
  app holds no `REQUEST_INSTALL_PACKAGES` permission and never writes an APK
  itself, so Android always asks the user before installing.
- Judge size from the release artifacts, never the debug APK: the debug build
  carries Compose tooling and extended icons.
