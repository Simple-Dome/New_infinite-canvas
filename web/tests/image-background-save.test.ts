import { afterAll, beforeEach, expect, test } from "bun:test";
import localforage from "localforage";
import { readFileSync } from "node:fs";

const originals = Object.fromEntries(["localStorage", "window", "Image", "fetch", "createImageBitmap"].map((key) => [key, Object.getOwnPropertyDescriptor(globalThis, key)]));
const defaultImageProxy = JSON.parse(readFileSync(new URL("../../runtime-config/image-proxy-defaults/image-proxy.js", import.meta.url), "utf8").replace(/^window\.__IMAGE_PROXY_CONFIG__ = /, "").trim().replace(/;$/, ""));
const proxyRoute = (id: string) => defaultImageProxy.rules.find((rule: { route: string }) => rule.route.endsWith(`/${id}`)).route;
const originalCreateInstance = localforage.createInstance;
const createObjectURL = URL.createObjectURL;
const revokeObjectURL = URL.revokeObjectURL;
const databases = new Map<string, Map<string, unknown>>();
const blobs = new Map<string, Blob>();
let nextUrl = 0;
let requests = 0;
let failWrite = false;
let failRead = false;
let failDecode = false;
let sourceKeysGate: Promise<void> | undefined;
let respond: (url: string) => Promise<Response>;

Object.defineProperty(globalThis, "localStorage", { configurable: true, value: { getItem: () => null, setItem() {}, removeItem() {} } });
Object.defineProperty(globalThis, "window", { configurable: true, value: { setTimeout, clearTimeout, localStorage: globalThis.localStorage } });
Object.defineProperty(globalThis, "fetch", { configurable: true, value: (url: string) => { requests++; return respond(url); } });
Object.defineProperty(globalThis, "createImageBitmap", { configurable: true, value: async () => { throw new Error("No preview needed"); } });
URL.createObjectURL = (blob) => { const url = `blob:test-${++nextUrl}`; blobs.set(url, blob as Blob); return url; };
URL.revokeObjectURL = (url) => { blobs.delete(url); };
Object.defineProperty(globalThis, "Image", { configurable: true, value: class {
    naturalWidth = 1200;
    naturalHeight = 800;
    onload: (() => void) | null = null;
    onerror: (() => void) | null = null;
    set src(url: string) {
        queueMicrotask(() => !failDecode && blobs.get(url)?.type.startsWith("image/") ? this.onload?.() : this.onerror?.());
    }
} });

localforage.createInstance = ((options: Parameters<typeof localforage.createInstance>[0]) => {
    const name = options.storeName!;
    const data = new Map<string, unknown>();
    databases.set(name, data);
    return {
        getItem: async (key: string) => {
            if (failRead) throw new Error("Storage unavailable");
            return data.get(key) ?? null;
        },
        setItem: async (key: string, value: unknown) => {
            if (failWrite && name === "image_files") throw new Error("Quota exceeded");
            data.set(key, value);
            return value;
        },
        removeItem: async (key: string) => { data.delete(key); },
        keys: async () => { if (name === "image_sources") await sourceKeysGate; return [...data.keys()]; },
        iterate: async (callback: (value: unknown, key: string) => void) => { for (const [key, value] of data) callback(value, key); },
    };
}) as typeof localforage.createInstance;

// 其他测试也会导入图片服务，单独加载实例，避免复用它们已初始化的浏览器存储。
const storageModule = "../src/services/image-storage.ts?background-save-test";
const { prepareGeneratedImage, ensureImageSaved, readImageBlob, resolveImageUrl, cleanupUnusedImages, deleteStoredImages } = await import(storageModule) as typeof import("../src/services/image-storage");
const { useImageSaveStore } = await import("../src/stores/use-image-save-store");
const { imageDisplayUrl } = await import("../src/services/api/image-file");
const { useConfigStore } = await import("../src/stores/use-config-store");
const { createImageFileMapper } = await import("../src/lib/canvas/canvas-image-files");
const { CanvasNodeType } = await import("../src/types/canvas");
type CanvasNodeData = import("../src/types/canvas").CanvasNodeData;

beforeEach(() => {
    window.__IMAGE_PROXY_CONFIG__ = structuredClone(defaultImageProxy);
    requests = 0;
    failWrite = false;
    failRead = false;
    failDecode = false;
    sourceKeysGate = undefined;
    useImageSaveStore.setState({ tasks: {} });
    useConfigStore.setState((state) => ({ config: { ...state.config, proxyEnabled: false } }));
    respond = async () => new Response(new Blob(["original image"], { type: "image/png" }));
});

afterAll(() => {
    localforage.createInstance = originalCreateInstance;
    URL.createObjectURL = createObjectURL;
    URL.revokeObjectURL = revokeObjectURL;
    for (const [key, descriptor] of Object.entries(originals)) {
        if (descriptor) Object.defineProperty(globalThis, key, descriptor);
        else Reflect.deleteProperty(globalThis, key);
    }
});

test("returns the remote preview before downloading and shares saving with download", async () => {
    let finish!: (response: Response) => void;
    respond = () => new Promise((resolve) => { finish = resolve; });
    const image = await prepareGeneratedImage("https://images.example/fast.png");
    expect(image.url).toBe("https://images.example/fast.png");
    const save = ensureImageSaved(image);
    const download = readImageBlob(image);
    // 等待存储登记结束，让受控网络请求开始。
    await new Promise((resolve) => setTimeout(resolve, 0));
    expect(requests).toBe(1);
    finish(new Response(new Blob(["original"], { type: "image/png" })));
    const saved = await save;
    expect(await (await download).text()).toBe("original");
    expect(saved.storageKey).toBe(image.storageKey);
    expect(useImageSaveStore.getState().tasks[image.storageKey!].status).toBe("saved");
    expect((await ensureImageSaved(image)).url).toBe(saved.url);
    expect(requests).toBe(1);
});

test("a failed remote save remains retryable under the same file key", async () => {
    respond = async () => new Response('{"detail":"Image not found"}', { status: 404 });
    const image = await prepareGeneratedImage("https://images.example/missing.png");
    await expect(ensureImageSaved(image)).rejects.toThrow("404");
    expect(useImageSaveStore.getState().tasks[image.storageKey!].status).toBe("error");
    respond = async () => new Response(new Blob(["recovered"], { type: "image/png" }));
    await ensureImageSaved(image);
    expect(await (await readImageBlob(image)).text()).toBe("recovered");
});

test("download remains available when a pending local save fails to write", async () => {
    failWrite = true;
    const image = await prepareGeneratedImage("https://images.example/no-quota.png");
    const download = readImageBlob(image);
    await expect(ensureImageSaved(image)).rejects.toThrow("Quota exceeded");
    expect(await (await download).text()).toBe("original image");
    expect(databases.get("image_files")!.has(image.storageKey!)).toBe(false);
    expect(useImageSaveStore.getState().tasks[image.storageKey!].status).toBe("error");
});

test("download can use the persisted source without writing to local storage", async () => {
    respond = async () => { throw new TypeError("CORS"); };
    const image = await prepareGeneratedImage("https://images.example/download-source.png");
    await expect(ensureImageSaved(image)).rejects.toThrow();
    failWrite = true;
    respond = async () => new Response(new Blob(["downloaded"], { type: "image/png" }));
    expect(await (await readImageBlob({ storageKey: image.storageKey, url: "blob:previous-session" })).text()).toBe("downloaded");
    expect(databases.get("image_files")!.has(image.storageKey!)).toBe(false);
});

test("download uses the original URL when local storage cannot be read", async () => {
    failRead = true;
    expect(await (await readImageBlob({ storageKey: "image:unavailable", url: "https://images.example/original.png" })).text()).toBe("original image");
    expect(requests).toBe(1);
});

test("download rejects an error document returned with HTTP 200", async () => {
    respond = async () => new Response('{"error":"expired"}', { headers: { "Content-Type": "application/json" } });
    await expect(readImageBlob({ storageKey: "image:expired-download", url: "https://images.example/expired.png" })).rejects.toThrow();
});

test("rejects non-image 200 responses and storage failures without reporting saved", async () => {
    respond = async () => new Response('{}', { headers: { "Content-Type": "application/json" } });
    const invalid = await prepareGeneratedImage("https://images.example/invalid.png");
    await expect(ensureImageSaved(invalid)).rejects.toThrow();
    expect(databases.get("image_files")!.has(invalid.storageKey!)).toBe(false);
    respond = async () => new Response(new Blob(["image"], { type: "image/png" }));
    failWrite = true;
    const full = await prepareGeneratedImage("https://images.example/full.png");
    await expect(ensureImageSaved(full)).rejects.toThrow("Quota exceeded");
    expect(useImageSaveStore.getState().tasks[full.storageKey!].status).toBe("error");
});

test("restores the persisted source and resumes saving after runtime task state is lost", async () => {
    respond = async () => { throw new TypeError("CORS"); };
    const image = await prepareGeneratedImage("https://images.example/resume.png");
    await expect(ensureImageSaved(image)).rejects.toThrow();
    useImageSaveStore.setState({ tasks: {} });
    respond = async () => new Response(new Blob(["resumed"], { type: "image/png" }));
    expect(await resolveImageUrl(image.storageKey, "blob:previous-session")).toBe(image.url);
    await ensureImageSaved({ storageKey: image.storageKey });
    expect(await (await readImageBlob({ storageKey: image.storageKey })).text()).toBe("resumed");
});

test("uses the configured local proxy for background image reads", async () => {
    useConfigStore.setState((state) => ({ config: { ...state.config, proxyEnabled: true, proxyUrl: "http://127.0.0.1:23210" } }));
    let target = "";
    respond = async (url) => { target = url; return new Response(new Blob(["proxied"], { type: "image/png" })); };
    const image = await prepareGeneratedImage("https://images.example/proxy.png");
    await ensureImageSaved(image);
    expect(target).toBe("http://127.0.0.1:23210/https://images.example/proxy.png");
});

test("supplier images save and download through the same-origin route while keeping the original source", async () => {
    const source = "https://multimodal.vibelearning.top/v1/images/content/signed.image-token?signature=a%2Fb%2B%3D&part=1&part=2";
    let target = "";
    respond = async (url) => {
        target = url;
        if (url.startsWith("https://")) throw new TypeError("MultipleAllowOriginValues");
        return new Response(new Blob(["original bytes"], { type: "image/png" }));
    };
    const image = await prepareGeneratedImage(source);
    await ensureImageSaved(image);
    expect(target).toBe(`${import.meta.env.BASE_URL || "/"}${proxyRoute("vibelearning")}/v1/images/content/signed.image-token?signature=a%2Fb%2B%3D&part=1&part=2`);
    expect(image.url).toBe(source);
    expect(databases.get("image_sources")!.get(image.storageKey!)).toBe(source);
    expect(await (await readImageBlob(image)).text()).toBe("original bytes");
    expect(requests).toBe(1);
});

test("supplier image forwarding works with the local proxy enabled and does not change other targets", async () => {
    useConfigStore.setState((state) => ({ config: { ...state.config, proxyEnabled: true, proxyUrl: "http://127.0.0.1:23210" } }));
    const targets: string[] = [];
    respond = async (url) => { targets.push(url); return new Response(new Blob(["image"], { type: "image/png" })); };
    await readImageBlob({ url: "https://multimodal.vibelearning.top/v1/images/content/signed.token" });
    await readImageBlob({ url: "https://other.example/original.png" });
    await readImageBlob({ dataUrl: "data:image/png;base64,eA==" });
    expect(targets).toEqual([
        `${import.meta.env.BASE_URL || "/"}${proxyRoute("vibelearning")}/v1/images/content/signed.token`,
        "http://127.0.0.1:23210/https://other.example/original.png",
        "data:image/png;base64,eA==",
    ]);
});

test("HTTP supplier previews and file reads share the same-origin route and retain the original source", async () => {
    const source = "http://70.39.183.98:8088/images/2026/12/04/original-image.png?signature=a%2Fb%3D&part=1&part=2";
    const expected = `${import.meta.env.BASE_URL || "/"}${proxyRoute("mo")}/images/2026/12/04/original-image.png?signature=a%2Fb%3D&part=1&part=2`;
    useConfigStore.setState((state) => ({ config: { ...state.config, proxyEnabled: true, proxyUrl: "http://127.0.0.1:23210" } }));
    let target = "";
    respond = async (url) => {
        target = url;
        if (url !== expected) throw new TypeError("Mixed Content");
        return new Response(new Blob(["original bytes"], { type: "image/png" }));
    };
    const image = await prepareGeneratedImage(source);
    await ensureImageSaved(image);
    expect(imageDisplayUrl(source)).toBe(expected);
    expect(target).toBe(expected);
    expect(image.url).toBe(source);
    expect(databases.get("image_sources")!.get(image.storageKey!)).toBe(source);
    expect(await (await readImageBlob(image)).text()).toBe("original bytes");
    expect(requests).toBe(1);
});

test("HTTP image forwarding never accepts another host, port, credentials, path or file type", () => {
    for (const source of [
        undefined, "blob:local-original", "data:image/png;base64,eA==",
        "https://70.39.183.98:8088/images/2026/12/04/image.png",
        "http://70.39.183.98/images/2026/12/04/image.png",
        "http://70.39.183.98:8089/images/2026/12/04/image.png",
        "http://70.39.183.98.evil.test:8088/images/2026/12/04/image.png",
        "http://user:pass@70.39.183.98:8088/images/2026/12/04/image.png",
        "http://70.39.183.98:8088@evil.test/images/2026/12/04/image.png",
        "http://70.39.183.98:8088/v1/images/generations",
        "http://70.39.183.98:8088/images/image.png",
        "http://70.39.183.98:8088/images/2026/12/04/image.html",
        "http://70.39.183.98:8088/images/2026/12/04/image.png/extra",
        "http://70.39.183.98:8088/images/2026/12/04/image%2F..%2Fprivate.png",
    ]) expect(imageDisplayUrl(source)).toBe(source);
});

test("runtime rule changes origin/path and controls preview forwarding without changing other sources", async () => {
    window.__IMAGE_PROXY_CONFIG__ = { revision: "changed", rules: [{ origin: "http://changed.example:8080", pattern: "^/results/[A-Za-z0-9_-]+[.]png$", route: "_image/changed/cat", preview: true }] };
    const source = "http://changed.example:8080/results/result.png?signature=a%2Fb%3D";
    const expected = `${import.meta.env.BASE_URL || "/"}_image/changed/cat/results/result.png?signature=a%2Fb%3D`;
    let target = "";
    respond = async (url) => { target = url; return new Response(new Blob(["changed"], { type: "image/png" })); };
    expect(imageDisplayUrl(source)).toBe(expected);
    await readImageBlob({ url: source });
    expect(target).toBe(expected);
    expect(imageDisplayUrl("http://70.39.183.98:8088/images/2026/12/04/original.png")).toBe("http://70.39.183.98:8088/images/2026/12/04/original.png");
    window.__IMAGE_PROXY_CONFIG__.rules[0].preview = false;
    expect(imageDisplayUrl(source)).toBe(source);
    await readImageBlob({ url: source });
    expect(target).toBe(expected);
    window.__IMAGE_PROXY_CONFIG__.rules = [];
    await readImageBlob({ url: source });
    expect(target).toBe(source);
});

test("missing runtime rules do not enable a fallback proxy", async () => {
    delete window.__IMAGE_PROXY_CONFIG__;
    const source = "http://70.39.183.98:8088/images/2026/12/04/original.png";
    let target = "";
    respond = async (url) => { target = url; return new Response(new Blob(["original"], { type: "image/png" })); };
    expect(imageDisplayUrl(source)).toBe(source);
    await readImageBlob({ url: source });
    expect(target).toBe(source);
});

test("lookalikes, credentials, other protocols, ports and paths never enter the supplier route", async () => {
    for (const source of [
        "https://multimodal.vibelearning.top.evil.test/v1/images/content/token",
        "https://multimodal.vibelearning.top@evil.test/v1/images/content/token",
        "https://user:pass@multimodal.vibelearning.top/v1/images/content/token",
        "https://multimodal.vibelearning.top:8443/v1/images/content/token",
        "http://multimodal.vibelearning.top/v1/images/content/token",
        "https://multimodal.vibelearning.top/v1/images/generations",
        "https://multimodal.vibelearning.top/v1/images/content/",
        "https://multimodal.vibelearning.top/v1/images/content/token/extra",
        "https://multimodal.vibelearning.top/v1/images/content/token%2F..%2Fmodels",
    ]) {
        let target = "";
        respond = async (url) => { target = url; return new Response(new Blob(["image"], { type: "image/png" })); };
        await readImageBlob({ url: source });
        expect(target).toBe(source);
    }
});

test("keeps the original readable after its remote URL expires", async () => {
    const image = await prepareGeneratedImage("https://images.example/expires.png");
    await ensureImageSaved(image);
    const count = requests;
    respond = async () => new Response("Image not found", { status: 404 });
    expect(await (await readImageBlob(image)).text()).toBe("original image");
    expect(requests).toBe(count);
});

test("a failed metadata read does not delete an already saved original", async () => {
    const image = await prepareGeneratedImage("https://images.example/keep-original.png");
    await ensureImageSaved(image);
    useImageSaveStore.setState({ tasks: {} });
    failDecode = true;
    await expect(ensureImageSaved(image)).rejects.toThrow();
    expect(databases.get("image_files")!.has(image.storageKey!)).toBe(true);
});

test("cancelling an already completed generation does not cancel its background save", async () => {
    let finish!: (response: Response) => void;
    respond = () => new Promise((resolve) => { finish = resolve; });
    const controller = new AbortController();
    const image = await prepareGeneratedImage("https://images.example/independent.png", { signal: controller.signal });
    const save = ensureImageSaved(image);
    await new Promise((resolve) => setTimeout(resolve, 0));
    controller.abort();
    finish(new Response(new Blob(["complete"], { type: "image/png" })));
    await save;
    expect(await (await readImageBlob(image)).text()).toBe("complete");
    await expect(prepareGeneratedImage("https://images.example/cancelled.png", { signal: controller.signal })).rejects.toThrow();
});

test("cleanup protects in-flight images and explicit deletion prevents late writes", async () => {
    let finish!: (response: Response) => void;
    respond = () => new Promise((resolve) => { finish = resolve; });
    const image = await prepareGeneratedImage("https://images.example/delete.png");
    const save = ensureImageSaved(image);
    await new Promise((resolve) => setTimeout(resolve, 0));
    await cleanupUnusedImages({});
    expect(databases.get("image_sources")!.has(image.storageKey!)).toBe(true);
    const removed = deleteStoredImages([image.storageKey!]);
    finish(new Response(new Blob(["late image"], { type: "image/png" })));
    await expect(save).rejects.toThrow();
    await removed;
    expect(databases.get("image_files")!.has(image.storageKey!)).toBe(false);
});

test("deleting older images does not remove a new result saved during cleanup", async () => {
    let release!: () => void;
    sourceKeysGate = new Promise((resolve) => { release = resolve; });
    const cleanup = cleanupUnusedImages({});
    await new Promise((resolve) => setTimeout(resolve, 0));
    const image = await prepareGeneratedImage("https://images.example/arriving.png");
    await ensureImageSaved(image);
    release();
    await cleanup;
    expect(databases.get("image_files")!.has(image.storageKey!)).toBe(true);
    expect(databases.get("image_sources")!.has(image.storageKey!)).toBe(true);
});

test("saved results preserve history identity and cannot overwrite a replacement image", () => {
    const node: CanvasNodeData = { id: "node", type: CanvasNodeType.Image, title: "", position: { x: 0, y: 0 }, width: 640, height: 640, metadata: { storageKey: "image:old", content: "https://images.example/old.png", naturalWidth: 0 } };
    const nodes = [node];
    const map = createImageFileMapper({ "image:old": { sourceUrl: node.metadata!.content!, status: "saved", image: { url: "blob:saved", storageKey: "image:old", width: 1200, height: 800, bytes: 100, mimeType: "image/png" } } });
    const updated = map(nodes);
    expect(map(nodes)).toBe(updated);
    expect(map(updated)).toBe(updated);
    expect(updated[0].width / updated[0].height).toBe(1.5);
    const replacement = [{ ...node, metadata: { content: "https://images.example/new.png", storageKey: "image:new" } }];
    expect(map(replacement)).toBe(replacement);
    expect(map([])).toEqual([]);
});
