import { afterAll, afterEach, beforeAll, describe, expect, test } from "bun:test";
import * as fs from "node:fs";
import * as os from "node:os";
import * as path from "node:path";
import { PLUGIN_ROOT, waitUntil } from "./support/harness";

// OMP_SRC must be an upstream checkout with the release tags and installed workspace dependencies.
const upstream = process.env.OMP_SRC ?? path.join(os.homedir(), "projects", "oh-my-pi");
const roots: string[] = [];
afterAll(() => { for (const root of roots) fs.rmSync(root, { recursive: true, force: true }); });

const RELEASES: Array<[minor: string, tag: string]> = [
	["18.18", "v18.18.0"],
	["18.19", "v18.19.0"],
	["19.4", "v19.4.1"],
];

function show(tag: string, file: string): Buffer {
	const source = Bun.spawnSync(["git", "-C", upstream, "show", `${tag}:${file}`]);
	if (source.exitCode !== 0) throw new Error(`Cannot read upstream ${tag} ${file}: ${source.stderr.toString()}`);
	return Buffer.from(source.stdout);
}

/** Extracts the tagged collab-web lib files, applies the plugin's patch to the requested ones and returns the directory. From omp 19 on the link helpers live in @oh-my-pi/pi-wire (and the codec in pi-utils), so those packages are extracted from the same tag and linked in; before that the checkout's dependencies are used. */
function patchedLib(minor: string, tag: string, patched: string[]): { root: string; dir: string } {
	const root = fs.mkdtempSync(path.join(os.tmpdir(), "patched-collab-lib-"));
	roots.push(root);
	const dir = path.join(root, "packages", "collab-web", "src", "lib");
	fs.mkdirSync(dir, { recursive: true });
	for (const name of ["socket.ts", "codec.ts", "link.ts"]) fs.writeFileSync(path.join(dir, name), show(tag, `packages/collab-web/src/lib/${name}`));
	const patch = path.join(PLUGIN_ROOT, "patches", `collab-web-${minor}.patch`);
	const applied = Bun.spawnSync(["git", "apply", ...patched.map(f => `--include=packages/collab-web/src/lib/${f}`), patch], { cwd: root });
	if (applied.exitCode !== 0) throw new Error(`Cannot apply upstream ${patched.join(", ")} patch: ${applied.stderr.toString()}`);
	if (Number(minor.split(".")[0]) >= 19) {
		fs.mkdirSync(path.join(root, "node_modules", "@oh-my-pi"), { recursive: true });
		for (const [pkg, name] of [["wire", "pi-wire"], ["utils", "pi-utils"]]) {
			const archive = Bun.spawnSync(["bash", "-c", `git -C "${upstream}" archive ${tag} packages/${pkg} | tar -x -C "${root}"`]);
			if (archive.exitCode !== 0) throw new Error(`Cannot extract upstream ${tag} packages/${pkg}: ${archive.stderr.toString()}`);
			fs.symlinkSync(path.join(root, "packages", pkg), path.join(root, "node_modules", "@oh-my-pi", name));
		}
	} else {
		fs.symlinkSync(path.join(upstream, "node_modules"), path.join(root, "node_modules"));
	}
	return { root, dir };
}

function patchedSocket(minor: string, tag: string): string {
	return path.join(patchedLib(minor, tag, ["socket.ts"]).dir, "socket.ts");
}

const TERMINAL: Array<[code: number, reason: string]> = [
	[4409, "disconnected by the host; reload to reconnect"],
	[4401, "this browser is not paired with the relay; pair it again, then reload"],
];

for (const [minor, tag] of RELEASES) {
	for (const [code, expected] of TERMINAL) {
		test(`patched upstream ${minor} CollabSocket treats ${code} as terminal without retry`, async () => {
			// The tagged source is extracted and patched at runtime, so a static import cannot resolve it.
			const { CollabSocket } = await import(patchedSocket(minor, tag));
			let connections = 0;
			const server = Bun.serve({
				port: 0,
				hostname: "127.0.0.1",
				fetch(req, server) { return server.upgrade(req) ? undefined : new Response("upgrade required", { status: 400 }); },
				websocket: { open(ws) { connections++; ws.close(code, "closed by relay"); }, message() {} },
			});
			const socket = new CollabSocket({ wsUrl: `ws://127.0.0.1:${server.port}/r/test`, role: "guest", key: crypto.subtle.importKey("raw", new Uint8Array(32), "AES-GCM", false, ["encrypt", "decrypt"]) });
			const closes: Array<[string, boolean]> = [];
			socket.onClose = (reason: string, willReconnect: boolean) => closes.push([reason, willReconnect]);
			try {
				socket.connect();
				expect(await waitUntil(() => closes.length > 0, 2000)).toBe(true);
				expect(closes).toEqual([[expected, false]]);
				// Observe the real platform timer: upstream's first retry is jittered between 750 and 1250 ms.
				await Bun.sleep(1600);
				expect(connections).toBe(1);
				expect(closes).toHaveLength(1);
			} finally {
				socket.close();
				server.stop(true);
			}
		}, 10_000);
	}
}

// From omp 19 the link parser is pi-wire's; the patch wraps it in collab-web's link.ts. These tests import that patched file, with
// pi-wire extracted from the same v19.4.1 tag, and stand in for the browser's `location`.
describe("patched upstream 19.4 link.ts (pi-wire wrapper)", () => {
	const ROOM = "abcdefghij0123456789";
	const key = Uint8Array.from({ length: 32 }, (_, i) => i + 1);
	const token = Uint8Array.from({ length: 16 }, (_, i) => 200 + i);
	const b64 = (bytes: Uint8Array): string => Buffer.from(bytes).toString("base64url");
	const view = (origin: string): string => `${origin}/r/${ROOM}.${b64(key)}`;
	const full = (origin: string): string => `${origin}/r/${ROOM}.${b64(Uint8Array.from([...key, ...token]))}`;
	const original = Object.getOwnPropertyDescriptor(globalThis, "location");
	let link: any;
	let wire: any;
	const at = (url: string | null): void => {
		if (url === null) { Reflect.deleteProperty(globalThis, "location"); return; }
		const u = new URL(url);
		Object.defineProperty(globalThis, "location", { value: { protocol: u.protocol, host: u.host, hostname: u.hostname }, configurable: true, writable: true });
	};
	beforeAll(async () => {
		const { root, dir } = patchedLib("19.4", "v19.4.1", ["link.ts"]);
		link = await import(path.join(dir, "link.ts"));
		wire = await import(path.join(root, "packages", "wire", "src", "index.ts"));
	});
	afterEach(() => { if (original) Object.defineProperty(globalThis, "location", original); else Reflect.deleteProperty(globalThis, "location"); });

	test("a loopback ws:// relay is rewritten to the https page's own wss:// origin", () => {
		for (const host of ["127.0.0.1:8797", "localhost:8797", "[::1]:8797"]) {
			at("https://relay-host.example.net:8443/");
			expect(link.parseCollabLink(view(`ws://${host}`)).wsUrl).toBe(`wss://relay-host.example.net:8443/r/${ROOM}`);
		}
	});

	test("a loopback ws:// relay is rewritten to ws:// of a loopback http page, and left alone on any other http page", () => {
		at("http://127.0.0.1:18796/");
		expect(link.parseCollabLink(view("ws://127.0.0.1:8797")).wsUrl).toBe(`ws://127.0.0.1:18796/r/${ROOM}`);
		at("http://localhost:18796/");
		expect(link.parseCollabLink(view("ws://localhost:8797")).wsUrl).toBe(`ws://localhost:18796/r/${ROOM}`);
		at("http://example.com:18796/");
		expect(link.parseCollabLink(view("ws://127.0.0.1:8797")).wsUrl).toBe(`ws://127.0.0.1:8797/r/${ROOM}`);
	});

	test("without a location (not a browser) the link is parsed as pi-wire parses it", () => {
		at(null);
		expect(link.parseCollabLink(view("ws://127.0.0.1:8797")).wsUrl).toBe(`ws://127.0.0.1:8797/r/${ROOM}`);
	});

	test("a remote wss:// origin is never rewritten, on https or loopback pages", () => {
		for (const page of ["https://relay-host.example.net/", "http://127.0.0.1:18796/"]) {
			at(page);
			expect(link.parseCollabLink(view("wss://relay.example.org")).wsUrl).toBe(`wss://relay.example.org/r/${ROOM}`);
			expect(link.parseCollabLink(view("wss://relay.example.org:8443")).wsUrl).toBe(`wss://relay.example.org:8443/r/${ROOM}`);
		}
	});

	test("a remote plain ws:// relay is refused by pi-wire and the error comes through unchanged", () => {
		at("https://relay-host.example.net/");
		const bad = view("ws://relay.example.org:8797");
		const got = link.parseCollabLink(bad);
		expect(got).toEqual(wire.parseCollabLink(bad));
		expect("error" in got).toBe(true);
	});

	test("unusable links return pi-wire's error, with nothing rewritten", () => {
		at("https://relay-host.example.net/");
		for (const bad of ["", "not a link", `ws://127.0.0.1:8797/r/${ROOM}`, `ws://127.0.0.1:8797/r/${ROOM}.${b64(new Uint8Array(10))}`, "ws://127.0.0.1:8797/nope"]) {
			const got = link.parseCollabLink(bad);
			expect("error" in got, bad).toBe(true);
			expect(got).toEqual(wire.parseCollabLink(bad));
		}
	});

	test("the room key and the write token survive the rewrite, byte for byte", () => {
		at("https://relay-host.example.net/");
		const withToken = link.parseCollabLink(full("ws://127.0.0.1:8797"));
		expect([...withToken.key]).toEqual([...key]);
		expect([...withToken.writeToken]).toEqual([...token]);
		expect(withToken.roomId).toBe(ROOM);
		const readOnly = link.parseCollabLink(view("ws://127.0.0.1:8797"));
		expect([...readOnly.key]).toEqual([...key]);
		expect(readOnly.writeToken).toBeUndefined();
		expect(readOnly.roomId).toBe(ROOM);
	});

	test("a web deep link carrying a loopback relay link is rewritten too", () => {
		at("https://relay-host.example.net/");
		const deep = `https://relay-host.example.net/#${view("ws://127.0.0.1:8797")}`;
		expect(link.parseCollabLink(deep).wsUrl).toBe(`wss://relay-host.example.net/r/${ROOM}`);
	});

	test("pi-wire's isLocalRelayHostname accepts exactly the hosts the 19.0 patch's LOCAL_HOSTNAMES set did", () => {
		const old = show("v19.0.0", "packages/collab-web/src/lib/link.ts").toString();
		const set = /const LOCAL_HOSTNAMES: Record<string, true> = \{([^}]*)\}/.exec(old);
		expect(set).not.toBeNull();
		const hosts = [...(set?.[1] ?? "").matchAll(/(?:"([^"]+)"|([A-Za-z0-9_]+))\s*:/g)].map(m => (m[1] ?? m[2]) as string);
		expect(hosts.sort()).toEqual(["127.0.0.1", "::1", "[::1]", "localhost"]);
		for (const host of hosts) expect(wire.isLocalRelayHostname(host), host).toBe(true);
		for (const host of ["example.com", "0.0.0.0", "127.0.0.2", "127.0.0.1.example.com", "localhost.example.com", "LOCALHOST", "localhost.", "::2", "[::2]", "", "10.0.0.1", "constructor", "__proto__", "toString"]) {
			expect(wire.isLocalRelayHostname(host), host).toBe(false);
		}
	});
});
