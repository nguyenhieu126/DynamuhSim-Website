# PBL6 Mobile

React Native and Expo Router app with FastAPI authentication, Admin user management and live robot monitoring. Configure the backend following [AUTHENTICATION.md](AUTHENTICATION.md).

## Run on Android

Use **Node 22.13+** (the project includes `.nvmrc`) and npm:

```sh
cd mobile
nvm use # if nvm is installed; otherwise select Node 22.13+ yourself
npm ci
npx expo start
```

Open the QR code in a compatible Expo Go client on an Android device on the same
network. For a standalone Android debug build on a USB phone, use `../run.sh --mobile-usb` from this directory.
An SDK 58-compatible client is required; Expo will report a mismatch if the phone
has a different SDK client. The root launcher supports USB builds with a configured Android SDK/JDK; see [network setup](../docs/network-setup.md).
Use `npx expo start --clear` if switching SDK/client versions.

This project is configured with Android package `com.pbl6.robotconsole`, icon,
version, app scheme and Expo config plugins. No EAS project is linked, no native
folders are checked in, and no APK is built or published. A later APK task can
configure EAS and verify the application on physical Android hardware first.

## Navigation

Home → Dashboard; Control → Manual Control; Map → Mapping & Navigation;
AI → AI Monitoring; More → Profile / Sensors & Telemetry / Settings, plus Manage Users for ADMIN.
There is one shared bottom bar on authenticated routes.

## Live robot data

- The app reads authenticated snapshots from `/api/robot/telemetry`. If the backend is unreachable or provides no live snapshot, robot readings display as unavailable.
- Camera previews use authenticated JPEG frames. The map renders the occupancy grid received from the backend.
- Manual driving and navigation commands are unavailable in the mobile app. STOP requires the account permission and a connected bridge. The app displays the backend response and does not infer physical acknowledgment.
- Settings are saved as on-device preferences. Saving them does not configure the robot.

## Checks

```sh
npm run typecheck
npm test
npx expo install --check
npx expo-doctor
npm run export:android
```

`expo export --platform android` compiles a native JS/Hermes bundle; it does not
build an APK. `npm run preview:web` is an optional development-only visual preview
using Expo's RN renderer. The `react-dom` / `react-native-web` dev dependencies are
preview adapters only; application components never import DOM APIs or render HTML.
Android hardware acceptance remains necessary; browser preview cannot verify native
back dispatch, touch handling, system insets or background lifecycle behavior.

## Reference fidelity

References: `../pbl6_robot_control_app/DESIGN.md`, six HTML exports and six visually
inspected screenshots. Sensors is actually spelled `sensors-telematry.html` and
`04_sensor_telematry.png` in the supplied pack. Original references are untouched.

Tokens use DESIGN.md's exported dark palette, Inter and JetBrains Mono. The default
dark style follows Stitch; light tokens are an additional required mode. The shared
five-item navigation follows the task's Home/Control/Map/AI/More order, rather than
the inconsistent Sensors/Settings bars in individual screenshots. Touch targets
are at least 48 dp for primary controls and can make the page taller than tiny
Stitch buttons. Cards scroll instead of shrinking text to fit a screenshot.

## Files

- `app/`: Expo Router routes.
- `src/screens/` and `src/components/`: app UI.
- `src/contexts/` and `src/services/`: session, live telemetry and local settings.
- `tests/`: authentication, permissions and live-data filtering.

The root launcher automatically selects an already installed nvm Node 22 when
the current Node is too old. Install it once with `nvm install 22`. Selection is
limited to the mobile subprocess; the shell default and website Node stay unchanged.

If Metro reports `ENOSPC: System limit for number of file watchers reached`, this
means Linux's file-watch budget, not necessarily full storage. `metro.config.js`
excludes generated Android/iOS/build/export trees while retaining Expo defaults.
After changing Metro config, stop Metro and restart the USB/QR action. A previously
built APK can be installed with ADB without rebuilding native code.


The launcher detects low Linux inotify limits and uses Expo CI/no-watch mode so
the phone can run without administrator access. `MOBILE_NO_WATCH=1` selects this
explicitly; code edits require restarting Metro. It does not disable authentication
or change app behavior. After increasing system limits, Fast Refresh is available
again (`MOBILE_NO_WATCH=0` forces watch mode).

To enable normal file watching on Linux (run yourself with sudo):

```sh
sudo sysctl -w fs.inotify.max_user_watches=524288 fs.inotify.max_user_instances=1024
```

Then restart the launcher. These sysctl changes last until reboot; put the same
settings in a dedicated `/etc/sysctl.d/` file if you want them persistent.

## Sign-in experience

Login only asks for email and password, matching website accounts. Registration
asks for name, email, password and confirmation, followed by email verification.
Users do not configure server addresses. API origin is deployment configuration
EXPO_PUBLIC_API_BASE_URL; a USB debug build defaults to 127.0.0.1:8000 with adb
reverse. Saved legacy Login URL preferences are ignored. Production builds must
configure an HTTPS API origin. After changing public environment variables or
source in no-watch mode, restart Metro and reopen the app.
