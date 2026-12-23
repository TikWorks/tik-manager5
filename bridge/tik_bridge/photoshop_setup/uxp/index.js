"use strict";
/*
 * Tik Manager 5's Photoshop panel (UXP). It holds no pipeline logic: it connects to
 * Tik Manager's Photoshop host (tik_bridge.photoshop_setup.host, in Tik Manager's own
 * Python) over a WebSocket on 127.0.0.1, using the port and token from the host's link
 * file, and answers the host's scene calls (info, save, open, thumbnail, place, layers,
 * select, delete, relink, xmp_get, xmp_set). Its buttons send the artist's
 * clicks; Photoshop's document events tell an attached hub to refresh.
 *
 * tik.json beside this file is written by "tik dcc install photoshop": where the link
 * file is, and the launcher that starts the host when it is not running.
 */

const { app, core, action, constants } = require("photoshop");
const uxp = require("uxp");
const lfs = uxp.storage.localFileSystem;

const PLUGIN_VERSION = "5.0.0";
const state = { ws: null, config: null, queue: Promise.resolve(), docId: null };

// -- files ----------------------------------------------------------------------------

function slashes(path) {
  return String(path).replace(/\\/g, "/");
}

async function entryFor(path) {
  const p = slashes(path);
  const urls = ["file:" + (p.startsWith("/") ? p : "/" + p), "file:" + p];
  let last = null;
  for (const url of urls) {
    try {
      return await lfs.getEntryWithUrl(url);
    } catch (e) {
      last = e;
    }
  }
  throw last || new Error("Photoshop cannot reach " + path);
}

async function newFile(path) {
  const p = slashes(path);
  const cut = p.lastIndexOf("/");
  const folder = await entryFor(p.slice(0, cut));
  return folder.createFile(p.slice(cut + 1), { overwrite: true });
}

function token(entry) {
  return { _path: lfs.createSessionToken(entry), _kind: "local" };
}

async function readJson(path) {
  const entry = await entryFor(path);
  return JSON.parse(await entry.read());
}

async function config() {
  if (!state.config) {
    const folder = await lfs.getPluginFolder();
    const file = await folder.getEntry("tik.json");
    state.config = JSON.parse(await file.read());
  }
  return state.config;
}

// -- Photoshop --------------------------------------------------------------------------

/* One modal job at a time: the host may ask while another job still runs. */
function modal(name, fn) {
  const run = state.queue.then(() =>
    core.executeAsModal(fn, { commandName: "Tik Manager: " + name })
  );
  state.queue = run.catch(() => {});
  return run;
}

function activeDoc() {
  const doc = app.activeDocument;
  if (!doc) throw new Error("No document is open in Photoshop.");
  return doc;
}

async function play(descriptors) {
  const results = await action.batchPlay(descriptors, {});
  for (const r of results) {
    if (r && r._obj === "error") throw new Error(r.message || "Photoshop could not do that.");
  }
  return results;
}

function walk(layers, out) {
  for (const layer of layers || []) {
    out.push(layer);
    if (layer.layers) walk(layer.layers, out);
  }
  return out;
}

async function describe(doc, layer) {
  const out = { id: layer.id, name: layer.name, kind: String(layer.kind), link: "", missing: false };
  if (out.kind === "smartObject") {
    const r = await action.batchPlay(
      [
        {
          _obj: "get",
          _target: [{ _property: "smartObject" }, { _ref: "layer", _id: layer.id }, { _ref: "document", _id: doc.id }],
        },
      ],
      {}
    );
    const so = (r[0] || {}).smartObject || {};
    if (so.linked) {
      const link = so.link && typeof so.link === "object" ? so.link._path : so.link;
      out.link = String(link || so.fileReference || "");
      out.missing = !!so.linkMissing;
    }
  }
  return out;
}

function docPath(doc) {
  try {
    return doc.path || "";
  } catch (e) {
    return ""; // never saved
  }
}

const methods = {
  async info() {
    const doc = app.activeDocument;
    return {
      version: uxp.host.version,
      plugin: PLUGIN_VERSION,
      document: doc
        ? {
            id: doc.id,
            name: doc.name,
            path: docPath(doc),
            saved: !!doc.saved,
            width: doc.width,
            height: doc.height,
            bits: doc.bitsPerChannel,
          }
        : null,
    };
  },

  async save(p) {
    const doc = activeDoc();
    const entry = await newFile(p.path);
    const descriptor = Object.assign(
      {
        _obj: "save",
        as: p.format,
        in: token(entry),
        documentID: doc.id,
        copy: !!p.copy,
        lowerCase: true,
        _options: { dialogOptions: "dontDisplay" },
      },
      p.extra || {}
    );
    await modal("Save", () => play([descriptor]));
    return p.path;
  },

  async open(p) {
    const entry = await entryFor(p.path);
    await modal("Open", () => app.open(entry));
    return true;
  },

  async thumbnail(p) {
    const doc = activeDoc();
    const entry = await newFile(p.path);
    await modal("Thumbnail", async () => {
      const dup = await doc.duplicate("tik_thumbnail", true);
      try {
        try {
          await dup.flatten();
        } catch (e) {
          /* a single layer */
        }
        if (dup.bitsPerChannel !== constants.BitsPerChannelType.EIGHT) {
          dup.bitsPerChannel = constants.BitsPerChannelType.EIGHT;
        }
        const ratio = dup.width / dup.height;
        let w = p.width;
        let h = p.height;
        if (ratio <= p.width / p.height) w = Math.max(1, Math.round(p.height * ratio));
        else h = Math.max(1, Math.round(p.width / ratio));
        await dup.resizeImage(w, h);
        await dup.resizeCanvas(p.width, p.height);
        await dup.saveAs.jpg(entry, { quality: 8 }, true);
      } finally {
        await dup.closeWithoutSaving();
      }
    });
    return p.path;
  },

  async place(p) {
    const doc = activeDoc();
    const entry = await entryFor(p.path);
    await modal("Place", async () => {
      await play([
        {
          _obj: "placeEvent",
          null: token(entry),
          linked: !!p.linked,
          freeTransformCenterState: { _enum: "quadCenterState", _value: "QCSAverage" },
          offset: {
            _obj: "offset",
            horizontal: { _unit: "pixelsUnit", _value: 0 },
            vertical: { _unit: "pixelsUnit", _value: 0 },
          },
          _options: { dialogOptions: "dontDisplay" },
        },
      ]);
      const layer = doc.activeLayers[0];
      if (layer && p.name) layer.name = p.name;
    });
    return describe(doc, doc.activeLayers[0]);
  },

  async layers() {
    const doc = app.activeDocument;
    if (!doc) return [];
    const out = [];
    for (const layer of walk(doc.layers, [])) out.push(await describe(doc, layer));
    return out;
  },

  async select(p) {
    activeDoc();
    const steps = p.ids.map((id, i) => {
      const step = { _obj: "select", _target: [{ _ref: "layer", _id: id }], makeVisible: false };
      if (i) step.selectionModifier = { _enum: "selectionModifierType", _value: "addToSelection" };
      return step;
    });
    if (steps.length) await modal("Select", () => play(steps));
    return true;
  },

  async delete(p) {
    activeDoc();
    await modal("Remove", () => play(p.ids.map((id) => ({ _obj: "delete", _target: [{ _ref: "layer", _id: id }] }))));
    return true;
  },

  async relink(p) {
    activeDoc();
    const entry = await entryFor(p.path);
    await modal("Update", () =>
      play([
        { _obj: "select", _target: [{ _ref: "layer", _id: p.id }], makeVisible: false },
        { _obj: "placedLayerRelinkToFile", null: token(entry) },
      ])
    );
    return true;
  },

  async xmp_get() {
    const doc = activeDoc();
    const r = await action.batchPlay(
      [{ _obj: "get", _target: [{ _property: "XMPMetadataAsUTF8" }, { _ref: "document", _id: doc.id }] }],
      {}
    );
    return (r[0] || {}).XMPMetadataAsUTF8 || "";
  },

  async xmp_set(p) {
    const doc = activeDoc();
    await modal("Metadata", () =>
      play([
        {
          _obj: "set",
          _target: [{ _ref: "property", _property: "XMPMetadataAsUTF8" }, { _ref: "document", _id: doc.id }],
          to: { _obj: "document", XMPMetadataAsUTF8: p.xmp },
        },
      ])
    );
    return true;
  },
};

// -- the link to Tik Manager -------------------------------------------------------------

function show(text, error) {
  const el = document.getElementById("status");
  el.textContent = text || "";
  el.className = error ? "error" : "";
}

function sleep(ms) {
  return new Promise((resolve) => setTimeout(resolve, ms));
}

function send(message) {
  if (state.ws && state.ws.readyState === 1) state.ws.send(JSON.stringify(message));
}

async function onMessage(ws, data) {
  let msg;
  try {
    msg = JSON.parse(data);
  } catch (e) {
    return;
  }
  if (msg.method) {
    const fn = methods[msg.method];
    try {
      if (!fn) throw new Error("This panel does not know " + msg.method + ": update Tik Manager.");
      const result = await fn(msg.params || {});
      ws.send(JSON.stringify({ id: msg.id, result: result === undefined ? null : result }));
    } catch (e) {
      ws.send(JSON.stringify({ id: msg.id, error: { message: (e && e.message) || String(e) } }));
    }
    return;
  }
  if (msg.type === "message") show(msg.text, msg.level === "error");
  if (msg.type === "done") {
    if (msg.message) show(msg.message, !msg.ok);
  }
}

function openSocket(link) {
  return new Promise((resolve) => {
    let ws;
    let settled = false;
    const settle = (ok) => {
      if (!settled) {
        settled = true;
        resolve(ok);
      }
    };
    try {
      ws = new WebSocket("ws://127.0.0.1:" + link.port + "/tik?token=" + encodeURIComponent(link.token));
    } catch (e) {
      settle(false);
      return;
    }
    ws.onopen = () => {
      state.ws = ws;
      ws.send(JSON.stringify({ type: "hello", photoshop: uxp.host.version, plugin: PLUGIN_VERSION }));
      show("Connected to Tik Manager.");
      settle(true);
    };
    ws.onerror = () => settle(false);
    ws.onclose = () => {
      if (state.ws === ws) {
        state.ws = null;
        show("Tik Manager is not running. Click Tik Manager to start it.");
      }
      settle(false);
    };
    ws.onmessage = (event) => onMessage(ws, event.data);
  });
}

async function connect(launch) {
  if (state.ws && state.ws.readyState === 1) return true;
  let cfg;
  try {
    cfg = await config();
  } catch (e) {
    show("Tik Manager is not installed for this panel: run tik dcc install photoshop.", true);
    return false;
  }
  const attempts = launch ? 60 : 1;
  for (let i = 0; i < attempts; i++) {
    let link = null;
    try {
      link = await readJson(cfg.link);
    } catch (e) {
      /* not running yet */
    }
    if (link && (await openSocket(link))) return true;
    if (!launch) break;
    if (i === 0) {
      show("Starting Tik Manager...");
      try {
        await uxp.shell.openPath(cfg.launcher);
      } catch (e) {
        show("Could not start Tik Manager: " + ((e && e.message) || e), true);
        return false;
      }
    }
    await sleep(500);
  }
  if (launch) show("Tik Manager did not start. Its log: " + cfg.log, true);
  return false;
}

async function run(name) {
  if (!(await connect(true))) return;
  // New Version, Publish Scene and Send to Review open the hub's own dialog for them.
  show("Opening Tik Manager...");
  send({ type: "action", action: name });
}

document.getElementById("hub").addEventListener("click", () => run("open_hub"));
document.getElementById("new_version").addEventListener("click", () => run("increment_version"));
document.getElementById("publish").addEventListener("click", () => run("publish"));
document.getElementById("send_to_review").addEventListener("click", () => run("send_to_review"));

/* Tell an attached hub when the document changes (debounced). When another document is
 * the open one ("replaced"), the ingests held for the one before never came into it
 * (TM5-175). Only a different active document counts: a new layer, group or mask fires
 * "make" in the same document (a change, not a replace), and a layer selection fires
 * "select" (no change). An open or close that leaves the same document active still
 * counts, to be safe. The first document the panel sees through a select replaces none. */
let timer = null;
let replaced = false;
function changed(event) {
  if (event !== "save") {
    const doc = app.activeDocument;
    const id = doc ? doc.id : null;
    if (id !== state.docId) {
      if (state.docId !== null || event !== "select") replaced = true;
      state.docId = id;
    } else if (event === "select") {
      return;
    } else if (event !== "make") {
      replaced = true;
    }
  }
  if (timer) clearTimeout(timer);
  timer = setTimeout(() => {
    timer = null;
    const message = { type: "event", event: "changed" };
    if (replaced) message.replaced = true;
    replaced = false;
    send(message);
  }, 400);
}
action.addNotificationListener(["open", "save", "close", "make", "select"], changed);

connect(false);
