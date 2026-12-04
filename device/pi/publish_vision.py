"""Upload the latest annotated camera image while the team dashboard requests it."""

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
    next_upload = 0.0
    requested = False
    try:
        while True:
            try:
                if not requested:
                    if not request():
                        sleep(3)
                        continue
                    camera = open_camera()
                    next_upload = 0.0
                    requested = True
                ok, frame = camera.read()
                if not ok:
                    raise RuntimeError("C270 stopped producing frames")
                result = draw(frame)
                if monotonic() >= next_upload:
                    next_upload = monotonic() + UPLOAD_INTERVAL
                    preview = cv2.resize(frame, (400, 300), interpolation=cv2.INTER_AREA)
                    encoded, jpeg = cv2.imencode(".jpg", preview, [cv2.IMWRITE_JPEG_QUALITY, 65])
                    if encoded and jpeg.nbytes <= 90_000:
                        requested = request({**result, "jpeg": base64.b64encode(jpeg).decode("ascii")})
                    if not requested:
                        camera.release()
                        camera = None
            except (OSError, RuntimeError, ValueError) as error:
                print(f"Vision service: {error}. Retrying in 4 seconds.", flush=True)
                if camera is not None:
                    camera.release()
                    camera = None
                requested = False
                sleep(4)
    finally:
        if camera is not None:
            camera.release()
