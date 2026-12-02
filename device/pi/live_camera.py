"""Serve a local MJPEG preview of ORBI's webcam."""
from argparse import ArgumentParser
from http.server import BaseHTTPRequestHandler, HTTPServer


def make_overlay(cv2, args):
    from pathlib import Path
    from time import monotonic_ns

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
    listening_until = 0

    def draw(frame):
        nonlocal last_ms, palm_since, last_palm, armed, listening_until
        nonlocal face_boxes, frame_number
        frame_number += 1
        if gestures:
            rgb = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
            image = mp.Image(image_format=mp.ImageFormat.SRGB, data=rgb)
            last_ms = max(last_ms + 1, monotonic_ns() // 1_000_000)
            result = gestures.recognize_for_video(image, last_ms)
            labels = {"Open_Palm": "Open palm", "Closed_Fist": "Closed fist"}
            gesture = None
            if result.gestures:
                top = result.gestures[0][0]
                if top.score >= 0.65 and top.category_name in labels:
                    gesture = top.category_name
                    cv2.putText(frame, labels[gesture], (12, 28),
                                cv2.FONT_HERSHEY_SIMPLEX, 0.8, (80, 240, 80), 2)
            if gesture == "Open_Palm":
                if palm_since is None or last_ms - last_palm > 250:
                    palm_since = last_ms
                last_palm = last_ms
                if armed and last_ms - palm_since >= 450:
                    listening_until = last_ms + 5000
                    armed = False
            elif gesture == "Closed_Fist" or last_ms - last_palm > 250:
                palm_since = None
                armed = True
                if gesture == "Closed_Fist":
                    listening_until = 0
            status = "Listening (demo)" if last_ms < listening_until else "Idle"
            cv2.putText(frame, status, (12, 58), cv2.FONT_HERSHEY_SIMPLEX,
                        0.75, (80, 240, 80), 2)
        if cascade is not None:
            gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
            if frame_number % 4 == 1:
                face_boxes = faces(gray)
            for x, y, w, h in face_boxes:
                label = "Unknown"
                if recognizer is not None:
                    index, distance = recognizer.predict(crop(gray, (x, y, w, h)))
                    if distance <= 55:
                        label = names[index]
                cv2.rectangle(frame, (x, y), (x+w, y+h), (80, 240, 80), 2)
                cv2.putText(frame, label, (x, max(y-8, 20)),
                            cv2.FONT_HERSHEY_SIMPLEX, 0.55, (80, 240, 80), 2)

    return draw, gestures.close if gestures else lambda: None

def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--device", type=int, default=0)
    parser.add_argument("--port", type=int, default=8080)
    parser.add_argument("--faces", action="store_true", help="Draw boxes around faces")
    parser.add_argument("--enrollments", help="Private directory of opt-in photos, one subfolder per person")
    parser.add_argument("--gesture-model", help="Path to MediaPipe gesture_recognizer.task")
    args = parser.parse_args()

    import cv2

    try:
        draw, close_overlay = make_overlay(cv2, args)
    except (ImportError, AttributeError, OSError, ValueError, RuntimeError) as error:
        parser.exit(1, f"Could not start vision overlay: {error}\n")
    camera = cv2.VideoCapture(args.device)
    camera.set(cv2.CAP_PROP_FOURCC, cv2.VideoWriter_fourcc(*"MJPG"))
    camera.set(cv2.CAP_PROP_FRAME_WIDTH, 640)
    camera.set(cv2.CAP_PROP_FRAME_HEIGHT, 480)
    camera.set(cv2.CAP_PROP_BUFFERSIZE, 1)

    class Viewer(BaseHTTPRequestHandler):
        def do_GET(self):
            if self.path == "/":
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.end_headers()
                self.wfile.write(b'<!doctype html><title>ORBI Live</title><h1>ORBI Live</h1><img src="/live" alt="ORBI webcam">')
                return
            if self.path != "/live":
                self.send_error(404)
                return
            self.send_response(200)
            self.send_header("Content-Type", "multipart/x-mixed-replace; boundary=frame")
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            try:
                while True:
                    ok, frame = camera.read()
                    if not ok:
                        break
                    draw(frame)
                    ok, jpeg = cv2.imencode(".jpg", frame, [cv2.IMWRITE_JPEG_QUALITY, 72])
                    if ok:
                        data = jpeg.tobytes()
                        self.wfile.write(f"--frame\r\nContent-Type: image/jpeg\r\nContent-Length: {len(data)}\r\n\r\n".encode())
                        self.wfile.write(data + b"\r\n")
            except (BrokenPipeError, ConnectionResetError):
                pass

    try:
        if not camera.isOpened():
            parser.exit(1, "Could not open the camera.\n")
        with HTTPServer(("127.0.0.1", args.port), Viewer) as server:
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
