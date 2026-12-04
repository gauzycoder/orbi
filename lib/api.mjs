import { createHash, randomUUID, timingSafeEqual } from "node:crypto";
import { equal, hasSession, sessionCookie, sessionReady } from "./session.mjs";
import { readState, updateState } from "./store.mjs";

const heartbeatTimeout = 30_000;
const commandLifetime = 60_000;
const visionLease = 20_000;
const frameLifetime = 6_000;
const maxFrameLength = 120_000;

function visionRequested(state, now) {
  return (state.visionUntil ?? 0) > now;
}

function json(value, status = 200) {
  return Response.json(value, { status, headers: { "Cache-Control": "no-store" } });
}

function validToken(header, secret) {
  if (!secret || !header?.startsWith("Bearer ")) return false;
  const digest = value => createHash("sha256").update(value).digest();
  return timingSafeEqual(digest(header.slice(7)), digest(secret));
}

function commandStatus(command, now) {
  return command.status === "pending" && command.expiresAt <= now ? "expired" : command.status;
}

function deviceStatus(lastSeen, now) {
  return { lastSeen, online: lastSeen !== null && now - lastSeen < heartbeatTimeout };
}

async function route(request, path) {
  const deviceOperation = path.startsWith("device/");
  if (!deviceOperation && request.method === "POST" &&
      request.headers.get("x-orbi-client") !== "dashboard") {
    return json({ error: "Invalid dashboard request" }, 403);
  }

  if (request.method === "POST" && path === "session") {
    if (!sessionReady()) return json({ error: "Team sign-in is not configured" }, 503);
    const body = await request.json().catch(() => null);
    if (!equal(body?.username, process.env.ORBI_TEAM_USERNAME) ||
        !equal(body?.password, process.env.ORBI_OWNER_PASSWORD)) {
      return json({ error: "Incorrect username or password" }, 401);
    }
    const response = json({ signedIn: true });
    response.headers.set("Set-Cookie", sessionCookie());
    return response;
  }

  if (request.method === "POST" && path === "session/logout") {
    const response = json({ signedOut: true });
    response.headers.set("Set-Cookie", sessionCookie(true));
    return response;
  }

  if (deviceOperation) {
    const key = process.env.ORBI_DEVICE_TOKEN;
    if (!key) return json({ error: "Server credentials are missing" }, 503);
    if (!validToken(request.headers.get("authorization"), key)) {
      return json({ error: "Invalid device token" }, 401);
    }
  } else if (!hasSession(request)) {
    return json({ error: "Sign in to continue" }, 401);
  }

  const now = Date.now();
  if (path === "vision" && request.method === "POST") {
    await updateState(state => ({
      ...state, visionUntil: Math.max(state.visionUntil ?? 0, now + visionLease),
    }));
    return json({ requested: true });
  }

  if (path === "vision" && request.method === "GET") {
    const state = await readState();
    const frame = state.visionFrame;
    return json({ frame: visionRequested(state, now) && frame &&
      now - frame.at < frameLifetime ? frame : null });
  }

  if (path === "device/vision" && request.method === "GET") {
    const state = await readState();
    if (!visionRequested(state, now) && state.visionFrame) {
      await updateState(current => visionRequested(current, Date.now()) ? current :
        { ...current, visionFrame: null });
    }
    return json({ requested: visionRequested(state, now) });
  }

  if (path === "device/vision" && request.method === "POST") {
    // Bound reads before decoding JSON, including requests without Content-Length.
    const reader = request.body?.getReader();
    const chunks = [];
    let size = 0;
    if (!reader) return json({ error: "Frame body required" }, 400);
    for (let item = await reader.read(); !item.done; item = await reader.read()) {
      size += item.value.length;
      if (size > maxFrameLength + 1024) {
        await reader.cancel();
        return json({ error: "Frame is too large" }, 413);
      }
      chunks.push(item.value);
    }
    let body;
    try { body = JSON.parse(Buffer.concat(chunks).toString("utf8")); }
    catch { return json({ error: "Invalid frame body" }, 400); }
    const { jpeg, faceCount, gesture } = body ?? {};
    if (typeof jpeg !== "string" || jpeg.length > maxFrameLength ||
        jpeg.length % 4 !== 0 || !/^[A-Za-z0-9+/]+={0,2}$/.test(jpeg) ||
        !Number.isInteger(faceCount) || faceCount < 0 || faceCount > 100 ||
        ![null, "Open_Palm", "Closed_Fist"].includes(gesture)) {
      return json({ error: "Invalid vision frame" }, 400);
    }
    const bytes = Buffer.from(jpeg, "base64");
    if (bytes[0] !== 255 || bytes[1] !== 216 ||
        bytes.at(-2) !== 255 || bytes.at(-1) !== 217) {
      return json({ error: "Expected JPEG data" }, 400);
    }
    const state = await updateState(current => visionRequested(current, Date.now()) ?
      { ...current, visionFrame: { jpeg, faceCount, gesture, at: now } } : current);
    return json({ requested: visionRequested(state, Date.now()) });
  }

  if (request.method === "GET" && path === "status") {
    const state = await readState();
    const pi = deviceStatus(state.piAt, now);
    const esp32 = deviceStatus(state.esp32At, now);
    return json({
      pi,
      esp32: { ...esp32, online: pi.online && esp32.online },
      commands: state.commands.map(command => ({ ...command, status: commandStatus(command, now) })),
    });
  }

  if (request.method === "POST" && path === "device/heartbeat") {
    const body = await request.json().catch(() => null);
    if (typeof body?.esp32Connected !== "boolean") {
      return json({ error: "esp32Connected must be a boolean" }, 400);
    }
    await updateState(state => now < (state.piAt ?? 0) ? state : ({
      ...state, piAt: now, esp32At: body.esp32Connected ? now : null,
    }));
    return json({ accepted: true });
  }

  if (request.method === "POST" && path === "commands") {
    const command = {
      id: randomUUID(), type: "ping", status: "pending", createdAt: now, expiresAt: now + commandLifetime,
    };
    await updateState(state => {
      const pending = state.commands.filter(item => commandStatus(item, now) === "pending");
      if (pending.length >= 20) return state;
      const history = state.commands.filter(item => commandStatus(item, now) !== "pending");
      return { ...state, commands: [command, ...pending, ...history].slice(0, 20) };
    }).then(state => {
      if (!state.commands.some(item => item.id === command.id)) throw new QueueFull();
    });
    return json(command, 201);
  }

  if (request.method === "GET" && path === "device/commands") {
    const state = await readState();
    return json({ commands: state.commands.filter(item => commandStatus(item, now) === "pending").reverse() });
  }

  const result = /^device\/commands\/([0-9a-f-]+)\/result$/.exec(path);
  if (request.method === "POST" && result) {
    const body = await request.json().catch(() => null);
    if (typeof body?.ok !== "boolean") return json({ error: "ok must be a boolean" }, 400);
    const status = body.ok ? "succeeded" : "failed";
    const state = await updateState(current => ({
      ...current,
      commands: current.commands.map(command => command.id === result[1] &&
        commandStatus(command, now) === "pending" ? { ...command, status, finishedAt: now } : command),
    }));
    const command = state.commands.find(item => item.id === result[1]);
    if (!command) return json({ error: "Command not found" }, 404);
    if (command.status !== status) return json({ error: "Command is expired or already resolved" }, 409);
    return json(command);
  }

  return json({ error: "Route not found" }, 404);
}

class QueueFull extends Error {}

export async function handleRequest(request, path) {
  try {
    return await route(request, path);
  } catch (error) {
    if (error instanceof QueueFull) return json({ error: "Command queue is full" }, 429);
    console.error("ORBI API:", error.message);
    return json({ error: "ORBI backend is unavailable" }, 503);
  }
}
