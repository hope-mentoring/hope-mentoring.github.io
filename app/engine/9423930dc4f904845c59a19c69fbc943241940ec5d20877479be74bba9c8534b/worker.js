import {
  CONTRACT_VERSION,
  ERROR_CODES,
  KINDS,
  record,
  validRequest,
  response,
  validManifest,
  manifestDescriptor,
} from "./protocol.js";

const base = new URL(".", self.location.href);
const buildId = base.pathname.split("/").filter(Boolean).at(-1);
const nativeFetch = self.fetch.bind(self);
const decode = (bytes) => new TextDecoder().decode(bytes);
const digest = async (bytes) =>
  [...new Uint8Array(await crypto.subtle.digest("SHA-256", bytes))]
    .map((n) => n.toString(16).padStart(2, "0"))
    .join("");
let runtime,
  template,
  ready,
  active = false,
  currentDocument = null,
  lastRequestId = 0;

function post(request, status, body, transfer = []) {
  self.postMessage({ ...response(request, status, body), buildId }, transfer);
}
async function download(path, limit) {
  let result;
  try {
    result = await nativeFetch(new URL(path, base), {
      credentials: "omit",
      redirect: "error",
      referrerPolicy: "no-referrer",
    });
  } catch {
    throw new Error("RUNTIME_LOAD_FAILED");
  }
  if (result.status === 404) throw new Error("RUNTIME_VERSION_MISMATCH");
  if (!result.ok || !result.body) throw new Error("RUNTIME_LOAD_FAILED");
  const reader = result.body.getReader(),
    chunks = [];
  let total = 0;
  try {
    while (true) {
      const { done, value } = await reader.read();
      if (done) break;
      total += value.byteLength;
      if (total > limit) {
        await reader.cancel();
        throw new Error("RUNTIME_VERSION_MISMATCH");
      }
      chunks.push(value);
    }
  } finally {
    reader.releaseLock();
  }
  const bytes = new Uint8Array(total);
  let offset = 0;
  for (const chunk of chunks) {
    bytes.set(chunk, offset);
    offset += chunk.length;
  }
  return bytes;
}
async function prepare(request) {
  try {
    const bytes = new FileReaderSync().readAsArrayBuffer(new Blob([new Uint8Array([1])]));
    if (bytes.byteLength !== 1 || typeof crypto?.subtle?.digest !== "function" ||
        !WebAssembly.validate(new Uint8Array([0, 97, 115, 109, 1, 0, 0, 0])))
      throw new Error("unsupported");
  } catch {
    throw new Error("BROWSER_NOT_SUPPORTED");
  }
  post(request, "progress", { phase: "CHECKING_RESOURCES" });
  let manifest;
  try {
    manifest = JSON.parse(decode(await download("manifest.json", 65536)));
  } catch (error) {
    if (error.message === "RUNTIME_LOAD_FAILED") throw error;
    throw new Error("RUNTIME_VERSION_MISMATCH");
  }
  if (
    !validManifest(manifest) ||
    manifest.buildId !== buildId ||
    (await digest(
      new TextEncoder().encode(JSON.stringify(manifestDescriptor(manifest))),
    )) !== buildId
  )
    throw new Error("RUNTIME_VERSION_MISMATCH");
  const verified = new Map(),
    urls = [];
  try {
    for (const item of manifest.resources) {
      const bytes = await download(item.path, item.size);
      if (bytes.length !== item.size || (await digest(bytes)) !== item.sha256)
        throw new Error("RUNTIME_VERSION_MISMATCH");
      verified.set(item.path, bytes);
    }
    const deps = JSON.parse(decode(verified.get("vendor/manifest.json")));
    if (
      deps.runtime !== manifest.runtime ||
      !Array.isArray(deps.wheels) ||
      deps.wheels.length !== 4 ||
      new Set(deps.wheels).size !== 4 ||
      deps.wheels.some(
        (name) =>
          !/^wheels\/[\w.-]+\.whl$/.test(name) ||
          !verified.has(`vendor/${name}`),
      ) ||
      manifest.resources.filter((item) =>
        item.path.startsWith("vendor/wheels/"),
      ).length !== 4
    )
      throw new Error("RUNTIME_VERSION_MISMATCH");
    const moduleUrl = (path) => {
      const url = URL.createObjectURL(
        new Blob([verified.get(path)], { type: "text/javascript" }),
      );
      urls.push(url);
      return url;
    };
    const loader = await import(moduleUrl("vendor/runtime/pyodide.mjs"));
    const wasmModule = await import(
      moduleUrl("vendor/runtime/pyodide.asm.mjs")
    );
    if (loader.version !== manifest.runtime)
      throw new Error("RUNTIME_VERSION_MISMATCH");
    // The runtime consumes these exact verified bytes, not a second unchecked network response.
    self.fetch = async (input) => {
      const url =
        typeof input === "string" || input instanceof URL
          ? new URL(input, base).href
          : input.url;
      for (const name of ["pyodide.asm.wasm", "python_stdlib.zip"]) {
        const path = `vendor/runtime/${name}`;
        if (url === new URL(path, base).href && verified.has(path))
          return new Response(verified.get(path), {
            headers: {
              "Content-Type": name.endsWith(".wasm")
                ? "application/wasm"
                : "application/zip",
            },
          });
      }
      throw new Error("RUNTIME_VERSION_MISMATCH");
    };
    post(request, "progress", { phase: "LOADING_RUNTIME" });
    runtime = await loader.loadPyodide({
      indexURL: new URL("vendor/runtime/", base).href,
      createPyodideModule: wasmModule.default,
      lockFileContents: JSON.parse(
        decode(verified.get("vendor/runtime/pyodide-lock.json")),
      ),
      packageBaseUrl: new URL("vendor/runtime/", base).href,
      stdout: () => {},
      stderr: () => {},
    });
    if (runtime.version !== manifest.runtime)
      throw new Error("RUNTIME_VERSION_MISMATCH");
    runtime.FS.mkdirTree("/engine/packages");
    for (const [path, destination] of [
      ["vendor/activity_parser.py", "activity_parser.py"],
      ["xls_styles.py", "xls_styles.py"],
      ["core.py", "core.py"],
    ])
      runtime.FS.writeFile(`/engine/${destination}`, verified.get(path));
    for (const name of deps.wheels)
      runtime.FS.writeFile(
        `/engine/packages/${name.split("/").at(-1)}`,
        verified.get(`vendor/${name}`),
      );
    await runtime.runPythonAsync(`
import sys, os
sys.path.insert(0, '/engine')
for name in os.listdir('/engine/packages'):
    sys.path.insert(0, '/engine/packages/' + name)
import core
`);
    const core = runtime.globals.get("core");
    try {
      if (core.CONTRACT_VERSION !== CONTRACT_VERSION)
        throw new Error("RUNTIME_VERSION_MISMATCH");
    } finally {
      core.destroy();
    }
    template = verified.get("vendor/template.xls").slice();
    return {
      runtime: manifest.runtime,
      manifestVersion: manifest.manifestVersion,
      buildId,
    };
  } finally {
    for (const url of urls) URL.revokeObjectURL(url);
    verified.clear();
  }
}

function rangeReader(file) {
  const reader = new FileReaderSync(),
    blockSize = 65536,
    cache = new Map();
  function read(offset, count) {
    if (
      !Number.isSafeInteger(offset) ||
      !Number.isSafeInteger(count) ||
      offset < 0 ||
      count < 0 ||
      offset + count > file.size
    )
      throw new Error("FILE_READ_FAILED");
    const output = new Uint8Array(count);
    let written = 0;
    while (written < count) {
      const position = offset + written,
        blockIndex = Math.floor(position / blockSize);
      let bytes = cache.get(blockIndex);
      if (!bytes) {
        const start = blockIndex * blockSize,
          end = Math.min(start + blockSize, file.size);
        try {
          bytes = new Uint8Array(
            reader.readAsArrayBuffer(file.slice(start, end)),
          );
        } catch {
          throw new Error("FILE_READ_FAILED");
        }
        if (bytes.length !== end - start) throw new Error("FILE_READ_FAILED");
        if (cache.size >= 8) cache.delete(cache.keys().next().value);
        cache.set(blockIndex, bytes);
      }
      const inBlock = position % blockSize,
        length = Math.min(count - written, bytes.length - inBlock);
      output.set(bytes.subarray(inBlock, inBlock + length), written);
      written += length;
    }
    return output;
  }
  return { read, clear: () => cache.clear() };
}
function safeError(error, preparing) {
  const code = ERROR_CODES.find((code) =>
    String(error?.message || "").includes(code),
  );
  return code || (preparing ? "RUNTIME_LOAD_FAILED" : "INTERNAL_ERROR");
}
self.onmessage = async ({ data: request }) => {
  if (
    !record(request) ||
    !Number.isSafeInteger(request.requestId) ||
    request.requestId < 1 ||
    !KINDS.includes(request.kind) ||
    !(
      request.documentId === null ||
      (typeof request.documentId === "string" &&
        /^[A-Za-z0-9_-]{1,100}$/.test(request.documentId))
    )
  )
    return;
  if (
    request.contractVersion !== CONTRACT_VERSION ||
    request.buildId !== buildId
  ) {
    post(request, "error", { error: { code: "RUNTIME_VERSION_MISMATCH" } });
    return;
  }
  if (!validRequest(request)) {
    post(request, "error", { error: { code: "REQUEST_INVALID" } });
    return;
  }
  if (request.requestId <= lastRequestId) {
    post(request, "error", { error: { code: "REQUEST_INVALID" } });
    return;
  }
  lastRequestId = request.requestId;
  if (active) {
    post(request, "error", { error: { code: "WORKER_BUSY" } });
    return;
  }
  active = true;
  let source,
    proxy,
    preparing = !ready;
  try {
    ready ??= prepare(request);
    const info = await ready;
    if (request.kind === "prepare") {
      post(request, "success", { result: info });
      return;
    }
    const payload = request.payload;
    if (request.kind === "analyze") {
      currentDocument = null;
      post(request, "progress", { phase: "READING_DOCUMENT" });
      source = rangeReader(payload.file);
      proxy = runtime.globals.get("core");
      const raw = JSON.parse(
        proxy.bridge_analyze(payload.file.name, payload.file.size, source.read),
      );
      const result = Object.fromEntries(
        [
          "mentorName",
          "sourceFileName",
          "outputFileName",
          "rows",
          "issues",
          "canCreate",
          "counts",
        ].map((key) => [key, raw[key]]),
      );
      currentDocument = { id: request.documentId, filename: payload.file.name };
      post(request, "success", { result });
    } else {
      if (
        currentDocument &&
        (currentDocument.id !== request.documentId ||
          currentDocument.filename !== payload.analysis.sourceFileName)
      )
        throw new Error("STALE_DOCUMENT");
      if (!currentDocument && request.kind !== "review")
        throw new Error("STALE_DOCUMENT");
      proxy = runtime.globals.get("core");
      if (request.kind === "review") {
        post(request, "progress", { phase: "REVIEWING" });
        const result = JSON.parse(
          proxy.bridge_review(JSON.stringify(payload.analysis)),
        );
        currentDocument = {
          id: request.documentId,
          filename: result.sourceFileName,
        };
        post(request, "success", { result });
      } else {
        post(request, "progress", { phase: "WRITING_WORKBOOK" });
        const output = proxy.bridge_generate(
          template,
          JSON.stringify(payload.analysis),
          JSON.stringify(payload.personal),
          JSON.stringify(payload.confirmation),
        );
        let bytes;
        try {
          bytes = new Uint8Array(output.toJs());
        } finally {
          output.destroy();
        }
        post(
          request,
          "success",
          {
            result: {
              bytes,
              filename: payload.analysis.outputFileName,
              validation: {
                biffVersion: 80,
                rowCount: payload.analysis.rows.length,
                columns: 10,
              },
            },
          },
          [bytes.buffer],
        );
      }
    }
  } catch (error) {
    if (preparing) ready = null;
    post(request, "error", { error: { code: safeError(error, preparing) } });
  } finally {
    source?.clear();
    proxy?.destroy();
    active = false;
  }
};
