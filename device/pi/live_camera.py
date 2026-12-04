"""Serve a local MJPEG preview of ORBI's webcam."""
from argparse import ArgumentParser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from threading import Lock
from time import monotonic_ns


def make_overlay(cv2, args, listening):
    from pathlib import Path

    cascade = None
    recognizer = None
    names = []
    if args.faces or args.enrollments:
        directories = [
            getattr(getattr(cv2, "data", None), "haarcascades", None),
            "/usr/share/opencv4/haarcascades",
            "/usr/share/opencv/haarcascades",
        ]
        cascade_path = next(
            (path for folder in directories if folder
             and (path := Path(folder) / "haarcascade_frontalface_default.xml").is_file()),
            None,
        )
        if cascade_path is None:
            raise ValueError("Face detector data missing. On the Pi run: sudo apt install opencv-data")
        cascade = cv2.CascadeClassifier(str(cascade_path))
        if cascade.empty():
            raise ValueError("Could not load the OpenCV face detector")

    def faces(gray):
        return cascade.detectMultiScale(gray, scaleFactor=1.15, minNeighbors=5, minSize=(60, 60))

    def crop(gray, box):
        x, y, w, h = box
        return cv2.equalizeHist(cv2.resize(gray[y:y+h, x:x+w], (128, 128)))

    if args.enrollments:
        import numpy as np

        recognizer = cv2.face.LBPHFaceRecognizer_create()
        samples, labels = [], []
        for folder in sorted(Path(args.enrollments).iterdir()):
            if not folder.is_dir():
                continue
            names.append(folder.name)
            for image in sorted(folder.iterdir()):
                if image.suffix.lower() not in {".jpg", ".jpeg", ".png"}:
                    continue
                gray = cv2.imread(str(image), cv2.IMREAD_GRAYSCALE)
                if gray is None:
                    continue
                boxes = faces(gray)
                if len(boxes) == 1:
                    samples.append(crop(gray, boxes[0]))
                    labels.append(len(names) - 1)
        if not samples:
            raise ValueError("Add enrollment photos with exactly one visible face each")
        recognizer.train(samples, np.array(labels, dtype=np.int32))

    gestures = None
    if args.gesture_model:
        import mediapipe as mp

        vision = mp.tasks.vision
        options = vision.GestureRecognizerOptions(
            base_options=mp.tasks.BaseOptions(model_asset_path=args.gesture_model),
            running_mode=vision.RunningMode.VIDEO,
        )
        gestures = vision.GestureRecognizer.create_from_options(options)

    last_ms = -1
    palm_since = None
    last_palm = -1000
    face_boxes = []
    frame_number = 0
    armed = True

    def draw(frame):
        nonlocal last_ms, palm_since, last_palm, armed
        nonlocal face_boxes, frame_number
        frame_number += 1
        gesture = None
        if gestures:
            gesture_frame = frame
            if args.demo or args.publish:
                gesture_frame = cv2.resize(frame, (320, 240), interpolation=cv2.INTER_AREA)
            rgb = cv2.cvtColor(gesture_frame, cv2.COLOR_BGR2RGB)
            image = mp.Image(image_format=mp.ImageFormat.SRGB, data=rgb)
            last_ms = max(last_ms + 1, monotonic_ns() // 1_000_000)
            result = gestures.recognize_for_video(image, last_ms)
            labels = {"Open_Palm": "Open palm", "Closed_Fist": "Closed fist"}
            if result.gestures:
                top = result.gestures[0][0]
                if top.score >= 0.65 and top.category_name in labels:
                    gesture = top.category_name
                    cv2.putText(frame, labels[gesture], (12, 28),
                                cv2.FONT_HERSHEY_SIMPLEX, 0.8, (80, 240, 80), 2)
            if gesture == "Open_Palm":
                if palm_since is None or last_ms - last_palm > 600:
                    palm_since = last_ms
                last_palm = last_ms
                if armed and last_ms - palm_since >= 450:
                    listening["deadline"] = last_ms + 6000
                    listening["event"] += 1
                    armed = False
            elif gesture == "Closed_Fist" or last_ms - last_palm > 600:
                palm_since = None
                armed = True
                if gesture == "Closed_Fist":
                    listening["deadline"] = 0
            status = "Listening" if last_ms < listening["deadline"] else "Show an open palm"
            cv2.putText(frame, status, (12, 58), cv2.FONT_HERSHEY_SIMPLEX,
                        0.75, (80, 240, 80), 2)
        if cascade is not None:
            gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
            if frame_number % 4 == 1:
                face_boxes = faces(gray)
            for x, y, w, h in face_boxes:
                label = "Unknown" if recognizer is not None else "Face detected"
                if recognizer is not None:
                    index, distance = recognizer.predict(crop(gray, (x, y, w, h)))
                    if distance <= 55:
                        label = names[index]
                cv2.rectangle(frame, (x, y), (x+w, y+h), (80, 240, 80), 2)
                cv2.putText(frame, label, (x, max(y-8, 20)),
                            cv2.FONT_HERSHEY_SIMPLEX, 0.55, (80, 240, 80), 2)

        return {"faceCount": len(face_boxes), "gesture": gesture}

    return draw, gestures.close if gestures else lambda: None

def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--device", default="0", help="Video index, path, or auto")
    parser.add_argument("--demo", action="store_true", help="Show face and gesture overlays alongside the Mac voice demo")
    parser.add_argument("--port", type=int, default=8080)
    parser.add_argument("--publish", action="store_true", help="Publish preview frames to the team dashboard on request")
    parser.add_argument("--faces", action="store_true", help="Draw boxes around faces")
    parser.add_argument("--enrollments", help="Private directory of opt-in photos, one subfolder per person")
    parser.add_argument("--gesture-model", help="Path to MediaPipe gesture_recognizer.task")
    args = parser.parse_args()

    import cv2
    from pathlib import Path

    if args.gesture_model == "<auto>":
        for root in [Path.home(), Path("/opt/orbi")]:
            candidate = next(root.rglob("gesture_recognizer.task"), None)
            if candidate is not None:
                args.gesture_model = str(candidate)
                break
        else:
            parser.exit(1, "Gesture model not found. Restart with --gesture-model and its Pi path.\n")

    listening = {"deadline": 0, "event": 0, "last_frame": 0}
    stream_lock = Lock()
    try:
        draw, close_overlay = make_overlay(cv2, args, listening)
    except (ImportError, AttributeError, OSError, ValueError, RuntimeError) as error:
        parser.exit(1, f"Could not start vision overlay: {error}\n")
    devices = [args.device]
    if args.device == "auto":
        links = sorted(Path("/dev/v4l/by-id").glob("*video-index0"))
        devices = [str(link) for link in links if "logitech" in link.name.lower()]
        devices += ["0", "1", "2"]
    def open_camera():
        for device in devices:
            capture = cv2.VideoCapture(int(device) if device.isdecimal() else device)
            if capture.isOpened():
                capture.set(cv2.CAP_PROP_FOURCC, cv2.VideoWriter_fourcc(*"MJPG"))
                capture.set(cv2.CAP_PROP_FRAME_WIDTH, 640)
                capture.set(cv2.CAP_PROP_FRAME_HEIGHT, 480)
                capture.set(cv2.CAP_PROP_BUFFERSIZE, 1)
                ok, _ = capture.read()
                if ok:
                    print(f"Camera opened on {device}", flush=True)
                    return capture
            capture.release()
        raise RuntimeError(f"Could not read C270 video from {', '.join(devices)}. "
                           "Close the other camera preview or set --device explicitly.")

    if args.publish:
        from publish_vision import publish

        try:
            publish(cv2, open_camera, draw)
        finally:
            close_overlay()
        return

    try:
        camera = open_camera()
    except RuntimeError as error:
        close_overlay()
        parser.exit(1, str(error) + "\n")

    class Viewer(BaseHTTPRequestHandler):
        def log_message(self, format, *args):
            if self.path != "/status":
                super().log_message(format, *args)

        def do_GET(self):
            if self.path == "/status":
                now = monotonic_ns() // 1_000_000
                active = now - listening["last_frame"] < 1500
                body = json.dumps({"camera": active,
                                   "listening": active and now < listening["deadline"],
                                   "event": listening["event"]}).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Cache-Control", "no-store")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                return
            if self.path == "/":
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.end_headers()
                self.wfile.write(b'<!doctype html><title>ORBI Live</title><h1>ORBI Live</h1><img src="/live" alt="ORBI webcam">')
                return
            if self.path != "/live":
                self.send_error(404)
                return
            if not stream_lock.acquire(blocking=False):
                self.send_error(409, "Close the other ORBI camera tab and reload")
                return
            try:
                self.send_response(200)
                self.send_header("Content-Type", "multipart/x-mixed-replace; boundary=frame")
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                self.connection.settimeout(3)
                while True:
                    ok, frame = camera.read()
                    if not ok:
                        print("C270 stopped producing video frames", flush=True)
                        break
                    draw(frame)
                    ok, jpeg = cv2.imencode(".jpg", frame, [cv2.IMWRITE_JPEG_QUALITY, 72])
                    if ok:
                        data = jpeg.tobytes()
                        self.wfile.write(f"--frame\r\nContent-Type: image/jpeg\r\nContent-Length: {len(data)}\r\n\r\n".encode())
                        self.wfile.write(data + b"\r\n")
                        listening["last_frame"] = monotonic_ns() // 1_000_000
            except (BrokenPipeError, ConnectionResetError, TimeoutError):
                pass
            finally:
                listening.update(deadline=0, last_frame=0)
                stream_lock.release()

    try:
        with ThreadingHTTPServer(("127.0.0.1", args.port), Viewer) as server:
            print(f"ORBI live video at http://127.0.0.1:{args.port}", flush=True)
            try:
                server.serve_forever()
            except KeyboardInterrupt:
                pass
    finally:
        camera.release()
        close_overlay()


if __name__ == "__main__":
    main()
