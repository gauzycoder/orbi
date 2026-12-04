"""Upload the latest annotated camera image while the team dashboard requests it."""

from concurrent.futures import ThreadPoolExecutor
import base64
import json
import os
from time import monotonic, sleep
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener


UPLOAD_INTERVAL = 0.5


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        # The device credential is scoped to the configured HTTPS origin.
        return None


def publish(cv2, open_camera, draw):
    origin = urlsplit(os.environ["ORBI_URL"])
    if (origin.scheme != "https" or not origin.hostname or origin.username or
            origin.password or origin.query or origin.fragment or origin.path.strip("/")):
        raise ValueError("ORBI_URL must be the HTTPS origin of the team dashboard")

    endpoint = origin.geturl().rstrip("/") + "/api/device/vision"
    token = os.environ["ORBI_DEVICE_TOKEN"]
    opener = build_opener(NoRedirect())

    def request(body=None):
        req = Request(endpoint, data=json.dumps(body).encode() if body is not None else None,
                      headers={"Authorization": "Bearer " + token,
                               "Content-Type": "application/json"})
        with opener.open(req, timeout=4) as response:
            return json.load(response)["requested"]

    camera = None
    upload = None
    next_upload = 0.0
    with ThreadPoolExecutor(max_workers=1) as sender:
        try:
            while True:
                try:
                    if upload is not None and upload.done():
                        requested = upload.result()
                        upload = None
                        if not requested:
                            camera.release()
                            camera = None

                    if camera is None:
                        if not request():
                            sleep(3)
                            continue
                        camera = open_camera()
                        next_upload = 0.0

                    # Keep reading while HTTPS is busy. Submit only the newest
                    # frame, with at most one upload in flight and no backlog.
                    ok, frame = camera.read()
                    if not ok:
                        raise RuntimeError("C270 stopped producing frames")
                    result = draw(frame)
                    if upload is None and monotonic() >= next_upload:
                        next_upload = monotonic() + UPLOAD_INTERVAL
                        preview = cv2.resize(frame, (400, 300), interpolation=cv2.INTER_AREA)
                        encoded, jpeg = cv2.imencode(".jpg", preview, [cv2.IMWRITE_JPEG_QUALITY, 65])
                        if encoded and jpeg.nbytes <= 90_000:
                            upload = sender.submit(request, {
                                **result, "jpeg": base64.b64encode(jpeg).decode("ascii"),
                            })
                except (OSError, RuntimeError, ValueError) as error:
                    print(f"Vision service: {error}. Retrying in 4 seconds.", flush=True)
                    if camera is not None:
                        camera.release()
                        camera = None
                    if upload is not None:
                        # Drain the failed or in-flight request before polling again.
                        try:
                            upload.result()
                        except (OSError, RuntimeError, ValueError):
                            pass
                        upload = None
                    sleep(4)
        finally:
            if camera is not None:
                camera.release()
