// Copyright (c) 2026 Akash Thite. All rights reserved.
// Proprietary and confidential. Unauthorised copying, use or distribution is prohibited. See LICENSE.
// DWG -> DXF with LibreDWG (WebAssembly build). Usage: node dwg2dxf.mjs in.dwg out.dxf
// One-time setup in this folder:  npm install
import createModule from "./node_modules/@mlightcad/libredwg-web/wasm/libredwg-web.js";
import fs from "fs";
const [, , inp, out] = process.argv;
if (!inp || !out) { console.error("usage: node dwg2dxf.mjs in.dwg out.dxf"); process.exit(2); }
const m = await createModule();
m.FS.writeFile("in.dwg", new Uint8Array(fs.readFileSync(inp)));
const rc = m.dwg_write_dxf("in.dwg", "out.dxf");
const data = m.FS.readFile("out.dxf");
if (!data || !data.length) { console.error("conversion failed, rc=" + rc); process.exit(1); }
fs.writeFileSync(out, data);
console.log("ok", data.length);
