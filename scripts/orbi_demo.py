"""Show Pi vision over SSH and reply to a spoken 'hi' on this Mac."""

import argparse
from array import array
import json
import re
import shlex
import subprocess
import tempfile
import time
from pathlib import Path
from urllib.request import urlopen

PROJECT = Path(__file__).resolve().parents[1]
SAMPLE_RATE = 16000


MAX_SPEECH_SECONDS = 5


def transcript(segment, decoder):
    samples = array("h", segment)
    if not SAMPLE_RATE * 0.11 <= len(samples) <= SAMPLE_RATE * MAX_SPEECH_SECONDS:
        return ""
    if sum(sample * sample for sample in samples) < len(samples) * 100**2:
        return ""
    decoder.start_utt()
    decoder.process_raw(segment, False, True)
    decoder.end_utt()
    hypothesis = decoder.hyp()
    return hypothesis.hypstr.strip().lower() if hypothesis else ""


def read_status(url):
    try:
        with urlopen(url + "/status", timeout=0.25) as response:
            return json.load(response)
    except (OSError, ValueError):
        return None


def listen(pcm, decoder, endpoint_factory, speak, status, clock=time.monotonic):
    """Process speech only while a live preview has a recent open-palm event."""
    endpoint = endpoint_factory()
    segment = bytearray()
    speaker = None
    muted_until = 0
    event = None
    next_poll = 0
    try:
        while len(frame := pcm.read(endpoint.frame_bytes)) == endpoint.frame_bytes:
            now = clock()
            if now >= next_poll:
                snapshot = status() or {}
                active = snapshot.get("event") if snapshot.get("camera") and snapshot.get("listening") else None
                if active != event:
                    segment.clear()
                    endpoint = endpoint_factory()
                    if active is not None:
                        print("Open palm detected. Listening for up to six seconds.", flush=True)
                    elif event is not None:
                        print("Listening ended. Show your palm again.", flush=True)
                    event = active
                next_poll = now + 0.15
            if speaker is not None:
                if speaker.poll() is None:
                    continue
                speaker = None
                muted_until = clock() + 0.7
            if event is None or now < muted_until:
                continue
            speech = endpoint.process(frame)
            if speech and len(segment) <= SAMPLE_RATE * 2 * MAX_SPEECH_SECONDS:
                segment.extend(speech)
            if endpoint.in_speech or not segment:
                continue
            confirmed = status() or {}
            words = (transcript(segment, decoder)
                     if confirmed.get("camera") and confirmed.get("listening")
                     and confirmed.get("event") == event else "")
            segment.clear()
            if words:
                greeting = words in {"hi", "high", "hello"}
                print("Heard: " + ("hi  |  ORBI: Hi!" if greeting else words), flush=True)
                if greeting:
                    speaker = speak()
                    endpoint = endpoint_factory()
    finally:
        if speaker is not None and speaker.poll() is None:
            stop(speaker)


def stop(process):
    if process.poll() is None:
        process.terminate()
        try:
            process.wait(timeout=3)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait()


def run(args, decoder, endpoint_factory):
    with tempfile.TemporaryDirectory(prefix="orbi-ssh-", dir="/tmp") as folder:
        control = str(Path(folder) / "control")
        forward = f"127.0.0.1:{args.port}:127.0.0.1:8765"
        subprocess.run(["ssh", "-fNM", "-S", control, "-o", "ConnectTimeout=5",
                        "-o", "ExitOnForwardFailure=yes", "-L", forward, args.pi], check=True)
        ssh = ["ssh", "-S", control]
        vision = mic = None
        remote = None
        try:
            remote = subprocess.check_output([*ssh, args.pi, "mktemp /tmp/orbi-demo.XXXXXX"],
                                             text=True).strip()
            if not re.fullmatch(r"/tmp/orbi-demo\.[A-Za-z0-9]+", remote):
                raise RuntimeError("Unexpected response while creating the Pi viewer file")
            with (PROJECT / "device/pi/live_camera.py").open("rb") as viewer:
                subprocess.run([*ssh, args.pi, f"cat > {remote}"], stdin=viewer, check=True)
            command = shlex.join([args.pi_python, "-u", remote, "--faces",
                                  "--gesture-model", args.gesture_model or "<auto>",
                                  "--device", args.camera, "--port", "8765", "--demo"])
            if args.enrollments:
                command += " --enrollments " + shlex.quote(args.enrollments)
            vision = subprocess.Popen([*ssh, "-n", "-tt", args.pi, "exec " + command])
            url = f"http://localhost:{args.port}"
            print(f"Camera and overlays: {url}", flush=True)
            for _ in range(100):
                if vision.poll() is not None:
                    raise RuntimeError("Pi camera viewer stopped. Check the camera or gesture error above.")
                if read_status(url) is not None:
                    break
                time.sleep(0.15)
            else:
                raise RuntimeError("Pi camera viewer did not become ready. Check the Pi output above.")
            if args.open_viewer:
                subprocess.run(["open", url], check=False)
            command = shlex.join(["arecord", "-q", "-D", args.mic, "-t", "raw",
                                  "-f", "S16_LE", "-r", str(SAMPLE_RATE), "-c", "1", "-"])
            mic = subprocess.Popen([*ssh, "-nT", args.pi, "exec " + command],
                                   stdout=subprocess.PIPE)
            print('Open the live camera and hold up an open palm. Say "hi" when it says Listening.', flush=True)
            listen(mic.stdout, decoder, endpoint_factory, lambda: subprocess.Popen(["say", "Hi!"]),
                   lambda: read_status(url))
            raise RuntimeError("Pi mic stream stopped. Check arecord errors above and the capture device.")
        finally:
            for process in (mic, vision):
                if process is not None:
                    stop(process)
            if remote and re.fullmatch(r"/tmp/orbi-demo\.[A-Za-z0-9]+", remote):
                subprocess.run([*ssh, "-o", "BatchMode=yes", "-o", "ConnectTimeout=3",
                                args.pi, f"rm -f {remote}"], check=False)
            subprocess.run([*ssh, "-O", "exit", args.pi], capture_output=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("pi", help="SSH destination, for example alliance@192.168.1.42")
    parser.add_argument("--camera", default="auto", help="Pi video index or device path")
    parser.add_argument("--mic", default="plughw:CARD=U0x46d0x825,DEV=0",
                        help="Pi ALSA device from arecord -l")
    parser.add_argument("--gesture-model", help="Pi path to gesture_recognizer.task")
    parser.add_argument("--enrollments", help="Optional absolute Pi path to opt-in face photos")
    parser.add_argument("--pi-python", default="python3", help="Pi interpreter with OpenCV and MediaPipe")
    parser.add_argument("--port", type=int, default=8081)
    parser.add_argument("--no-open", dest="open_viewer", action="store_false")
    args = parser.parse_args()
    if not re.fullmatch(r"(?:[\w.-]+@)?[A-Za-z0-9][A-Za-z0-9.-]*", args.pi):
        parser.error("Use an SSH destination such as alliance@192.168.1.42")
    if not 1 <= args.port <= 65535:
        parser.error("Invalid port")
    try:
        from pocketsphinx import Decoder, Endpointer
        decoder = Decoder(samprate=SAMPLE_RATE, loglevel="ERROR")
        run(args, decoder, lambda: Endpointer(window=0.18, ratio=0.5,
                                              vad_mode=1, sample_rate=SAMPLE_RATE))
    except ImportError:
        parser.exit(1, "Install the Mac speech dependency with the Python 3.12 setup command.\n")
    except KeyboardInterrupt:
        pass
    except (OSError, RuntimeError, subprocess.CalledProcessError) as error:
        parser.exit(1, f"ORBI demo stopped: {error}\n")


if __name__ == "__main__":
    main()
