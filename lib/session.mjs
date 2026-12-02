import { createHash, createHmac, timingSafeEqual } from "node:crypto";

const lifetime = 12 * 60 * 60;
const cookie = "orbi_session";

export function equal(left, right) {
  const digest = value => createHash("sha256").update(value).digest();
  return typeof left === "string" && typeof right === "string" &&
    timingSafeEqual(digest(left), digest(right));
}

function signature(expiry) {
  return createHmac("sha256", process.env.ORBI_SESSION_SECRET)
    .update(JSON.stringify([String(expiry), process.env.ORBI_TEAM_USERNAME, process.env.ORBI_OWNER_PASSWORD]))
    .digest("base64url");
}

export function sessionReady() {
  return Boolean(process.env.ORBI_TEAM_USERNAME && process.env.ORBI_OWNER_PASSWORD &&
    process.env.ORBI_SESSION_SECRET?.length >= 32);
}

export function hasSession(request) {
  if (!sessionReady()) return false;
  const prefix = cookie + "=";
  const token = request.headers.get("cookie")?.split(";")
    .map(value => value.trim()).find(value => value.startsWith(prefix))?.slice(prefix.length);
  const [expiry, mac, extra] = token?.split(".") ?? [];
  return extra === undefined && expiry?.length === 10 && Number(expiry) > Date.now() / 1000 &&
    equal(mac, signature(expiry));
}

export function sessionCookie(clear = false) {
  const expiry = Math.floor(Date.now() / 1000) + lifetime;
  const value = clear ? "" : `${expiry}.${signature(expiry)}`;
  const secure = process.env.NODE_ENV === "production" ? "; Secure" : "";
  return `${cookie}=${value}; Path=/api; HttpOnly; SameSite=Strict; Max-Age=${clear ? 0 : lifetime}${secure}`;
}
