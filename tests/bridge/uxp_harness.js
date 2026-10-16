"use strict";
/*
 * Runs the real Photoshop panel script (photoshop_setup/uxp/index.js) in Node with a
 * pretend Photoshop and UXP behind require("photoshop") and require("uxp"), so the Python
 * tests drive the panel's JavaScript over the real link.
 *
 *   node uxp_harness.js <plugin folder> <log file>
 *
 * Every batchPlay descriptor, status line and alert goes to the log (one JSON per line).
 * Commands on stdin: "doc <name>", "group", "click <button id>", "notes <text>",
 * "event <name>".
 */

const fs = require("fs");
const path = require("path");
const Module = require("module");
const readline = require("readline");

const [pluginDir, logFile] = process.argv.slice(2);
const log = (entry) => fs.appendFileSync(logFile, JSON.stringify(entry) + "\n");

class Entry {
  constructor(p) {
    this.nativePath = p;
  }
  async read() {
    return fs.readFileSync(this.nativePath, "utf-8");
  }
  async getEntry(name) {
    return new Entry(path.join(this.nativePath, name));
  }
  async createFile(name) {
    return new Entry(path.join(this.nativePath, name));
  }
}

const lfs = {
  async getEntryWithUrl(url) {
    let p = url.replace(/^file:/, "");
    if (/^\/[A-Za-z]:/.test(p)) p = p.slice(1);
    if (!fs.existsSync(p)) throw new Error("Photoshop cannot find " + p);
    return new Entry(p);
  },
  async getPluginFolder() {
    return new Entry(pluginDir);
  },
  createSessionToken(entry) {
    return "token:" + entry.nativePath;
  },
};

let nextId = 10;
class Layer {
  constructor(name, kind) {
    this.id = nextId++;
    this.name = name;
    this.kind = kind || "pixel";
    this.layers = null;
    this.link = "";
  }
}

class Doc {
  constructor(name) {
    this.id = nextId++;
    this.name = name;
    this.path = "";
    this.saved = false;
    this.width = 400;
    this.height = 200;
    this.bitsPerChannel = 16;
    this.layers = [new Layer("Background")];
    this.activeLayers = [this.layers[0]];
    this.xmp = "";
    this.saveAs = {
      jpg: async (entry, options, copy) => {
        fs.writeFileSync(entry.nativePath, "jpg");
        log({ saveAsJpg: entry.nativePath, quality: options.quality, copy });
      },
    };
  }
  async duplicate(name, merged) {
    const dup = new Doc(name);
    dup.width = this.width;
    dup.height = this.height;
    dup.bitsPerChannel = this.bitsPerChannel;
    log({ duplicate: name, merged });
    return dup;
  }
  async flatten() {}
  async resizeImage(w, h) {
    this.width = w;
    this.height = h;
    log({ resizeImage: [w, h], bits: this.bitsPerChannel });
  }
  async resizeCanvas(w, h) {
    log({ resizeCanvas: [w, h] });
  }
  async closeWithoutSaving() {
    log({ closed: this.name });
  }
}

function allLayers(layers, out) {
  for (const layer of layers) {
    out.push(layer);
    if (layer.layers) allLayers(layer.layers, out);
  }
  return out;
}

const app = {
  activeDocument: null,
  async open(entry) {
    const doc = new Doc(path.basename(entry.nativePath));
    doc.path = entry.nativePath;
    doc.saved = true;
    app.activeDocument = doc;
  },
  async showAlert(text) {
    log({ alert: text });
  },
};

const listeners = [];
let selected = [];
const action = {
  async batchPlay(descriptors) {
    const doc = app.activeDocument;
    const out = [];
    for (const d of descriptors) {
      log({ batchPlay: d });
      const findLayer = (id) => allLayers(doc.layers, []).find((l) => l.id === id);
      if (d._obj === "get") {
        const what = d._target[0]._property;
        if (what === "XMPMetadataAsUTF8") out.push({ XMPMetadataAsUTF8: doc.xmp });
        else {
          const layer = findLayer(d._target[1]._id);
          out.push({ smartObject: { linked: !!layer.link, link: { _path: layer.link }, linkMissing: false } });
        }
        continue;
      }
      if (d._obj === "save") {
        const target = d.in._path.replace(/^token:/, "");
        fs.writeFileSync(target, JSON.stringify(d));
        if (!d.copy) {
          doc.path = target;
          doc.name = path.basename(target);
          doc.saved = true;
        }
      } else if (d._obj === "placeEvent") {
        const file = d.null._path.replace(/^token:/, "");
        const layer = new Layer(path.basename(file), "smartObject");
        if (d.linked) layer.link = file;
        doc.layers.push(layer);
        doc.activeLayers = [layer];
      } else if (d._obj === "select") {
        if (!d.selectionModifier) selected = [];
        selected.push(d._target[0]._id);
      } else if (d._obj === "delete") {
        doc.layers = doc.layers.filter((l) => l.id !== d._target[0]._id);
      } else if (d._obj === "placedLayerRelinkToFile") {
        findLayer(selected[selected.length - 1]).link = d.null._path.replace(/^token:/, "");
      } else if (d._obj === "set") {
        doc.xmp = d.to.XMPMetadataAsUTF8;
      } else {
        out.push({ _obj: "error", message: "Unknown descriptor " + d._obj });
        continue;
      }
      out.push({});
    }
    return out;
  },
  addNotificationListener(events, fn) {
    listeners.push({ events, fn });
  },
};

const photoshop = {
  app,
  action,
  core: { executeAsModal: async (fn) => fn({}) },
  constants: { BitsPerChannelType: { EIGHT: 8 } },
};
const uxp = {
  storage: { localFileSystem: lfs },
  host: { version: "26.1.0" },
  shell: { openPath: async (p) => log({ openPath: p }) },
};

const elements = {};
function element(id) {
  if (!elements[id]) {
    let text = "";
    elements[id] = {
      className: "",
      value: "",
      handlers: [],
      get textContent() {
        return text;
      },
      set textContent(value) {
        text = value;
        log({ status: value });
      },
      addEventListener(type, fn) {
        this.handlers.push(fn);
      },
    };
  }
  return elements[id];
}
globalThis.document = { getElementById: element };

const originalLoad = Module._load;
Module._load = function (request, ...rest) {
  if (request === "photoshop") return photoshop;
  if (request === "uxp") return uxp;
  return originalLoad.call(this, request, ...rest);
};

require(path.join(pluginDir, "index.js"));
log({ loaded: true });

readline.createInterface({ input: process.stdin }).on("line", (line) => {
  const [command, ...rest] = line.split(" ");
  const arg = rest.join(" ");
  if (command === "doc") app.activeDocument = new Doc(arg);
  if (command === "group") {
    const group = new Layer("props", "group");
    group.layers = [new Layer("chair")];
    app.activeDocument.layers.push(group);
  }
  if (command === "notes") element("notes").value = arg;
  if (command === "click") element(arg).handlers.forEach((fn) => fn());
  if (command === "event") listeners.forEach((l) => l.events.includes(arg) && l.fn(arg, {}));
  log({ done: line });
});
