"use client";

import { useEffect, useState } from "react";

const gestures = { Open_Palm: "Open palm", Closed_Fist: "Closed fist" };

export default function Vision({ request }) {
  const [frame, setFrame] = useState(null);
  const [error, setError] = useState("");

  useEffect(() => {
    let active = true;
    let timer;
    let renewAt = 0;
    async function refresh() {
      try {
        if (Date.now() >= renewAt) {
          await request("vision", "POST");
          if (!active) return;
          renewAt = Date.now() + 8000;
        }
        const result = await request("vision");
        if (!active) return;
        setFrame(current => current?.at === result.frame?.at ? current : result.frame);
        setError("");
      } catch (failure) {
        if (!active) return;
        setFrame(null);
        setError(failure.message);
      } finally {
        if (active) timer = setTimeout(refresh, 550);
      }
    }
    refresh();
    return () => { active = false; clearTimeout(timer); };
  }, [request]);

  return <>
    {frame ? <img className="camera-preview vision-image" src={`data:image/jpeg;base64,${frame.jpeg}`}
      alt="ORBI camera with face and gesture overlays" /> :
      <p role="status">{error || "Waiting for the Raspberry Pi vision service…"}</p>}
    {frame && <p className="vision-results" aria-live="polite">
      <span>{frame.faceCount === 1 ? "1 face detected" : `${frame.faceCount} faces detected`}</span>
      <span>{gestures[frame.gesture] ?? "No hand gesture detected"}</span>
    </p>}
  </>;
}
