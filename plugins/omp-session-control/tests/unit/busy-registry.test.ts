// The registry's `busy` and `busyAt`: they follow agent_start and agent_end, with omp's willContinue and a short debounce.
import { afterEach, describe, expect, test } from "bun:test";
import { FakeHost, type PlanEvent } from "./support/fake-host";

let host: FakeHost;
let baseTimers = 0; // timers the extension holds for other reasons

async function boot(opts: { busy?: boolean; planReview?: boolean; kind?: "main" | "sub"; mode?: "tui" | "rpc" } = {}) {
	host = await FakeHost.start({ enable: true, planReview: opts.planReview, kind: opts.kind, mode: opts.mode, env: { OMP_SESSION_CONTROL_IDLE_MS: "5000" } });
	host.busy = opts.busy ?? false;
	await host.fire("session_start");
	if ((opts.kind ?? "main") === "main") await host.waitFor(() => host.registry(), "registry written");
	baseTimers = host.pendingTimers();
}
const reg = () => host.registry()?.data as Record<string, any>;
const sleep = (ms: number) => new Promise(r => setTimeout(r, ms));
const start = () => host.emit("agent_start", { type: "agent_start" });
const end = (extra: Record<string, unknown> = {}) => host.emit("agent_end", { type: "agent_end", messages: [], ...extra });
const settled = () => sleep(350); // longer than the 250 ms debounce

afterEach(async () => {
	await host?.dispose();
});

describe("busy flips", () => {
	test("a new registry says idle, with a time", async () => {
		await boot();
		expect(reg().busy).toBe(false);
		expect(Number.isNaN(Date.parse(reg().busyAt))).toBe(false);
	});

	test("agent_start publishes busy at once; agent_end publishes idle after the debounce", async () => {
		await boot();
		const idleAt = reg().busyAt;
		await sleep(5);
		await start();
		expect(reg().busy).toBe(true);
		expect(Date.parse(reg().busyAt)).toBeGreaterThan(Date.parse(idleAt));
		await end();
		expect(reg().busy).toBe(true); // not yet: the debounce
		await host.waitFor(() => reg().busy === false, "idle published");
		expect(Date.parse(reg().busyAt)).toBeGreaterThanOrEqual(Date.parse(idleAt));
	});

	test("a session that is already running when it starts is busy", async () => {
		await boot({ busy: true });
		expect(reg().busy).toBe(true);
	});

	test("an agent_end followed within the debounce by an agent_start never shows idle", async () => {
		await boot();
		await start();
		const at = reg().busyAt;
		await end();
		await sleep(80);
		await start();
		await settled();
		expect(reg().busy).toBe(true);
		expect(reg().busyAt).toBe(at);
		expect(host.pendingTimers()).toBe(baseTimers);
	});
});

describe("willContinue and stray events", () => {
	test("an agent_end with willContinue: true is ignored", async () => {
		await boot();
		await start();
		await end({ willContinue: true });
		await settled();
		expect(reg().busy).toBe(true);
		await end({ willContinue: false });
		await host.waitFor(() => reg().busy === false, "idle published");
	});

	test("an agent_end while no run is known changes nothing", async () => {
		await boot();
		const before = reg();
		await end();
		await settled();
		expect(reg()).toEqual(before);
		expect(host.pendingTimers()).toBe(baseTimers);
	});
});

describe("publish on change only", () => {
	test("repeated starts and ignored ends do not rewrite the file", async () => {
		await boot();
		await start();
		const written = reg().writtenAt;
		await sleep(5);
		await start();
		await end({ willContinue: true });
		await settled();
		expect(reg().writtenAt).toBe(written);
		await end();
		await host.waitFor(() => reg().busy === false, "idle published");
		expect(reg().writtenAt).not.toBe(written);
	});
});

describe("size", () => {
	test("the entry stays within 4096 bytes with a long plan title and busy set", async () => {
		await boot({ planReview: true });
		await start();
		const overrides: Partial<PlanEvent> = { title: "T".repeat(5000) };
		await host.openReview(overrides);
		const file = host.registry()?.file as string;
		expect(Buffer.byteLength(await Bun.file(file).text())).toBeLessThanOrEqual(4096);
		expect(reg().busy).toBe(true);
		expect(reg().planReview.title.length).toBeLessThan(5000);
	});
});

describe("reset", () => {
	test("a switch drops the old run's state and reads the host again", async () => {
		await boot();
		await start();
		await end(); // debounce pending
		host.busy = false;
		host.sessionId = "01a1b65b-2222-7000-8000-000000000002";
		await host.fire("session_switch");
		expect(reg().busy).toBe(false);
		await settled();
		expect(reg().busy).toBe(false);
		expect(host.pendingTimers()).toBe(baseTimers);
	});

	test("a switch or branch with the same state still moves busyAt", async () => {
		await boot();
		for (const [event, id] of [["session_switch", "4444"], ["session_branch", "5555"]] as const) {
			const before = reg().busyAt;
			await sleep(5);
			host.sessionId = `01a1b65b-${id}-7000-8000-000000000004`;
			await host.fire(event);
			expect(reg().busy).toBe(false);
			expect(Date.parse(reg().busyAt)).toBeGreaterThan(Date.parse(before));
		}
	});

	test("a branch while the host is running reads busy", async () => {
		await boot();
		host.busy = true;
		host.sessionId = "01a1b65b-3333-7000-8000-000000000003";
		await host.fire("session_branch");
		expect(reg().busy).toBe(true);
	});

	test("shutdown cancels a pending idle timer", async () => {
		await boot();
		await start();
		await end();
		expect(host.pendingTimers()).toBe(baseTimers + 1);
		await host.fire("session_shutdown");
		expect(host.pendingTimers()).toBe(0);
	});
});

describe("scope", () => {
	test("a sub-agent or a non-interactive session has no listener effect", async () => {
		await boot({ kind: "sub" });
		await start();
		expect(host.registry()).toBeUndefined();
		expect(host.timerErrors).toEqual([]);
		expect(host.uncaught).toEqual([]);
	});

	test("an isIdle that throws counts as idle at session start", async () => {
		host = await FakeHost.start({ enable: true, env: { OMP_SESSION_CONTROL_IDLE_MS: "5000" } });
		host.failIsIdle = true;
		await host.fire("session_start");
		await host.waitFor(() => host.registry(), "registry written");
		expect(reg().busy).toBe(false);
	});
});
