import i18n from "@/i18n";
import { withLocalProxy } from "@/stores/use-config-store";

// 沿用原有下载时限，不随后台保存改变请求边界。
const IMAGE_DOWNLOAD_TIMEOUT_MS = 10 * 60_000;

// 只转换当前供货商的 PNG 路径；原始来源仍由节点和 image_sources 保存。
export function imageDisplayUrl(value?: string) {
    if (!value?.startsWith("http://70.39.183.98:8088/")) return value;
    try {
        const url = new URL(value);
        if (url.origin === "http://70.39.183.98:8088" && !url.username && !url.password && /^\/images\/\d{4}\/\d{2}\/\d{2}\/[A-Za-z0-9_-]+\.png$/.test(url.pathname)) {
            return `${import.meta.env.BASE_URL || "/"}_image/mo${url.pathname}${url.search}`;
        }
    } catch { /* 无效地址沿用原有显示和读取方式。 */ }
    return value;
}

function imageReadUrl(value: string) {
    const displayUrl = imageDisplayUrl(value);
    if (displayUrl && displayUrl !== value) return displayUrl;
    try {
        const url = new URL(value);
        if (url.origin === "https://multimodal.vibelearning.top" && !url.username && !url.password && /^\/v1\/images\/content\/[A-Za-z0-9_-][A-Za-z0-9_.-]*$/.test(url.pathname)) {
            // 只改读取地址，不改节点的原始来源；同源转发无需经过本地代理。
            return `${import.meta.env.BASE_URL || "/"}_image/vibelearning${url.pathname}${url.search}`;
        }
    } catch { /* data/blob 或非 URL 沿用原有读取方式。 */ }
    return withLocalProxy(value);
}

export async function fetchImageBlob(url: string, options?: { signal?: AbortSignal }) {
    const controller = new AbortController();
    let timedOut = false;
    const abort = () => controller.abort();
    if (options?.signal?.aborted) abort();
    else options?.signal?.addEventListener("abort", abort, { once: true });
    const timer = window.setTimeout(() => {
        timedOut = true;
        controller.abort();
    }, IMAGE_DOWNLOAD_TIMEOUT_MS);
    try {
        // 不复用 <img> 以 no-cors 模式留下的缓存，避免预览能显示但文件读取被 CORS 拦截。
        const response = await fetch(imageReadUrl(url), { signal: controller.signal, cache: "no-store" });
        if (!response.ok) throw new Error(i18n.t("imageSave.httpError", { status: response.status }));
        return await response.blob();
    } catch (error) {
        if (timedOut) throw new Error(i18n.t("imageSave.timeout"));
        if (options?.signal?.aborted) throw options.signal.reason instanceof Error ? options.signal.reason : new DOMException("Aborted", "AbortError");
        if (error instanceof TypeError) throw new Error(i18n.t("imageSave.networkError"));
        throw error;
    } finally {
        window.clearTimeout(timer);
        options?.signal?.removeEventListener("abort", abort);
    }
}
