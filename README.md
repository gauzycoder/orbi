# ORBI

ORBI’s first milestone is a browser dashboard that reports Raspberry Pi and ESP32
connectivity independently and verifies the full command path with a ping.

## Run locally

Use Node.js 20.9 or newer. Create `.env.local` on your machine and set
`ORBI_OWNER_PASSWORD` and `ORBI_DEVICE_TOKEN` to two different, strong random values.
Keep that file local.

```sh
npm install
npm run dev
```

Open http://localhost:3000 and sign in with the owner password. In a second terminal:

```sh
node --env-file=.env.local scripts/simulate.mjs
```

Both devices should appear online. Select **Ping ESP32** and check that the command
changes from pending to succeeded. Restart the simulator with `--esp32-offline`
to check that only the Pi appears online. Stop the simulator and allow 30 seconds
for the Pi to appear offline. Local development without Supabase stores state in
memory and clears it when the server restarts.

## Deploy

Apply `schema.sql` in Supabase. Connect the repository to Vercel and set
`SUPABASE_URL`, `SUPABASE_SECRET_KEY` (a server-side Supabase secret key),
`ORBI_OWNER_PASSWORD`, and `ORBI_DEVICE_TOKEN` in its environment settings.
The frontend keeps the owner credential in memory for the signed-in tab.
Set `ORBI_URL` to the deployment URL to test it with the simulator over HTTPS.

## Connect the hardware

1. Open `device/esp32/orbi_serial/orbi_serial.ino` in Arduino IDE with the ESP32
   board package installed. Select the DevKit's board and USB port, then upload.
2. Connect the ESP32 to the Pi with a USB data cable. On the Pi, use
   `ls -l /dev/serial/by-id/` to identify its stable device path.
3. Copy the agent files onto the Pi and run the following from the repository
   root. The supplied service uses the existing Pi login `alliance`; edit
   `User=` if the target Pi uses a different account.

```sh
sudo install -D -m 644 device/pi/agent.py /opt/orbi/agent.py
sudo install -m 644 device/pi/orbi-agent.service /etc/systemd/system/orbi-agent.service
sudo touch /etc/orbi-agent.env
sudo chmod 600 /etc/orbi-agent.env
sudoedit /etc/orbi-agent.env
```

Set these values in the environment file, using the matching token from Vercel:

```dotenv
ORBI_URL=https://your-orbi-deployment.example
ORBI_DEVICE_TOKEN=your-device-token
ORBI_SERIAL_PORT=/dev/serial/by-id/your-esp32-adapter
```

```sh
sudo systemctl daemon-reload
sudo systemctl enable --now orbi-agent
sudo journalctl -u orbi-agent -n 30
```

Verify both devices online, send **Ping ESP32**, unplug and reconnect the ESP32,
then reboot the Pi and check that both devices return online automatically.

## Device interface

The Pi uses its bearer token on these routes:

- `POST /api/device/heartbeat` with `{"esp32Connected":true}` after an ESP32
  responds to `HELLO` over serial. The Pi posts `false` if the ESP32 is absent.
- `GET /api/device/commands` to poll for pending pings.
- `POST /api/device/commands/<id>/result` with `{"ok":true}` after an ESP32 reply
  or `{"ok":false}` after a serial failure. The API expires pings after 60 seconds.

## Face, hand and voice demo

From Mac Terminal, run `./scripts/orbi-demo` in the ORBI folder and enter the Pi's current IP address. It connects as `alliance`, starts the Pi vision viewer and opens it on the Mac. If the Pi is already running a camera preview, stop that preview first so the demo can open the C270.

Keep the live preview open and hold up an open palm until the preview says **Listening**. Speak near the C270 microphone during that six-second window. Recognized words appear in Mac Terminal, and a greeting such as **hi** gets a spoken **Hi!** from the Mac. A closed fist ends the window early. Press Control-C in the Mac Terminal to stop. The first launch installs PocketSphinx into a Mac user-local virtual environment using Python 3.12. Recognition runs on the Mac and the Pi sends audio over SSH.

The Pi needs its existing OpenCV and MediaPipe setup, the gesture model and working user access to the C270 microphone. The launcher searches for `gesture_recognizer.task` under the Pi user's home directory and `/opt/orbi`. To override autodetection, pass the Pi SSH destination followed by any needed flags.

```bash
./scripts/orbi-demo alliance@192.168.1.42 --camera /dev/video1 \
  --gesture-model /home/alliance/gesture_recognizer.task
```

Replace the example address and paths with those on your Pi. Run `arecord -l` on the Pi to identify the capture device if needed, then use `--mic` to override the default C270 device. Use `--pi-python` if MediaPipe is installed in a Pi virtual environment.

The default face overlay detects faces. To display names, add `--enrollments /absolute/pi/path` with private opt-in photos on the Pi, one folder per enrolled person and one visible face per photo. Name matching uses the OpenCV LBPH module. Keep those photos outside the project folder.

## Camera and gestures on the website

The signed-in dashboard requests a Raspberry Pi snapshot about once per second when **Show preview** is active. The Pi runs the existing face and gesture overlays and sends an annotated image over HTTPS with the existing device credential. The dashboard displays the face count and Open palm or Closed fist. The server replaces the most recent image and hides stale frames. A preview request expires after 20 seconds without renewal, and the Pi stops capture and clears the stale image on its next idle poll. Use the preview only in an area where participants agree to be shown.

Install on the Pi from this branch, in the repository root. This reuses the agent environment file already on the Pi. Make sure its URL points to the deployment running this branch's backend. The Pi user needs OpenCV, MediaPipe, the gesture model and access to the C270. Stop any older local preview that is using the camera before testing. If MediaPipe is in a virtual environment, set the corresponding absolute Python path in the unit's ExecStart.

```sh
sudo install -d /opt/orbi
sudo install -m 644 device/pi/live_camera.py device/pi/publish_vision.py /opt/orbi/
sudo install -m 644 device/pi/orbi-vision.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now orbi-vision
journalctl -u orbi-vision -n 20 --no-pager
```

The website defaults to face detection. For an opt-in named-face demo, add `--enrollments /absolute/pi/path` to the vision unit's ExecStart, then reload and restart the service. Use the private enrollment folders and OpenCV LBPH setup described above. Matched names become visible to signed-in viewers through the annotated preview, so enable that option only for consenting participants.
