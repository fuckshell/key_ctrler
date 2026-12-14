/** Multipart parser + knowledge upload helpers for dashboard. */
const path = require("node:path");
const { spawn } = require("node:child_process");

const MAX_UPLOAD_BYTES = Number(process.env.WECHAT_UPLOAD_MAX_BYTES || String(25 * 1024 * 1024));
const ALLOWED_EXT = new Set([
  ".xlsx",
  ".xlsm",
  ".xltx",
  ".xltm",
  ".xls",
  ".csv",
  ".md",
  ".txt",
  ".json",
]);

function parseMultipart(buffer, boundary) {
  const delim = Buffer.from(`--${boundary}`);
  const parts = [];
  let start = buffer.indexOf(delim);
  while (start >= 0) {
    let end = buffer.indexOf(delim, start + delim.length);
    if (end < 0) end = buffer.length;
    const chunk = buffer.slice(start + delim.length, end);
    start = end;
    if (chunk.length < 4) continue;
    if (chunk.slice(0, 2).equals(Buffer.from("--"))) break;
    const headerEnd = chunk.indexOf("\r\n\r\n");
    if (headerEnd < 0) continue;
    const headerText = chunk.slice(0, headerEnd).toString("utf8");
    let body = chunk.slice(headerEnd + 4);
    if (body.slice(-2).equals(Buffer.from("\r\n"))) body = body.slice(0, -2);
    const nameMatch = /name="([^"]+)"/i.exec(headerText);
    const fileMatch = /filename="([^"]*)"/i.exec(headerText);
    const field = nameMatch ? nameMatch[1] : "";
    if (fileMatch) {
      parts.push({ field, filename: fileMatch[1], data: body, isFile: true });
    } else {
      parts.push({ field, value: body.toString("utf8"), isFile: false });
    }
  }
  return parts;
}

function collectBodyBuffer(req, maxBytes = MAX_UPLOAD_BYTES) {
  return new Promise((resolve, reject) => {
    const chunks = [];
    let total = 0;
    req.on("data", (c) => {
      total += c.length;
      if (total > maxBytes) {
        reject(new Error("file too large"));
        req.destroy();
        return;
      }
      chunks.push(c);
    });
    req.on("end", () => resolve(Buffer.concat(chunks)));
    req.on("error", reject);
  });
}

function safeExt(filename) {
  return path.extname(String(filename || "")).toLowerCase();
}

function triggerMemoryReindex() {
  const child = spawn(
    "openclaw",
    ["memory", "index", "--force", "--agent", "wechat-twin"],
    {
      detached: true,
      stdio: "ignore",
      env: { ...process.env, PATH: [path.dirname(process.execPath), process.env.PATH].filter(Boolean).join(path.delimiter) },
    },
  );
  child.once("error", (err) => console.error("Knowledge indexing unavailable", err.code));
  child.unref();
}

function ingestUploadedFile({ workspace, tmpPath, tier, title, note, ingestScript }) {
  const tierNorm = tier === "private" || tier === "私人" ? "private" : "work";
  return new Promise((resolve, reject) => {
    const args = [
      ingestScript,
      "--file",
      tmpPath,
      "--tier",
      tierNorm,
      "--title",
      title || "",
      "--note",
      note || "",
    ];
    const child = spawn("python3", args, { encoding: "utf8" });
    let stdout = "";
    let stderr = "";
    child.stdout.on("data", (d) => {
      stdout += d;
    });
    child.stderr.on("data", (d) => {
      stderr += d;
    });
    child.on("close", (code) => {
      try {
        const parsed = JSON.parse(stdout.trim() || "{}");
        if (code !== 0 && !parsed.ok) {
          reject(new Error(parsed.error || stderr.trim() || `ingest exit ${code}`));
          return;
        }
        resolve(parsed);
      } catch (e) {
        reject(new Error(stderr.trim() || e.message || "ingest failed"));
      }
    });
    child.on("error", reject);
  });
}

function listUploads(ingestScript, limit = 40) {
  return new Promise((resolve, reject) => {
    const child = spawn("python3", [ingestScript, "--list"], {
      encoding: "utf8",
    });
    let stdout = "";
    child.stdout.on("data", (d) => {
      stdout += d;
    });
    child.on("close", (code) => {
      try {
        const parsed = JSON.parse(stdout.trim() || "{}");
        if (!parsed.ok) {
          reject(new Error("list failed"));
          return;
        }
        resolve((parsed.uploads || []).slice(0, limit));
      } catch (e) {
        reject(e);
      }
    });
    child.on("error", reject);
  });
}

module.exports = {
  MAX_UPLOAD_BYTES,
  ALLOWED_EXT,
  parseMultipart,
  collectBodyBuffer,
  safeExt,
  triggerMemoryReindex,
  ingestUploadedFile,
  listUploads,
};
