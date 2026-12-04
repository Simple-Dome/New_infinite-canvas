import i18n from "@/i18n";
import { withLocalProxy } from "@/stores/use-config-store";

// 沿用原有下载时限，不随后台保存改变请求边界。
const IMAGE_DOWNLOAD_TIMEOUT_MS = 10 * 60_000;

type ImageProxyRule = { origin: string; pattern: string; route: string; preview: boolean };

declare global {
    interface Window {
        __IMAGE_PROXY_CONFIG__?: { revision: string; rules: ImageProxyRule[] };
    }
}

// 规则由同一份管理员配置生成，页面刷新后读取；不改节点保存的原始来源。
function configuredImageUrl(value: string | undefined, preview: boolean) {
    if (!value || !/^https?:\/\//i.test(value)) return value;
    try {
        const url = new URL(value);
        if (url.username || url.password) return value;
        for (const rule of window.__IMAGE_PROXY_CONFIG__?.rules || []) {
            if (url.origin === rule.origin && (!preview || rule.preview) && new RegExp(rule.pattern).test(url.pathname)) {
                return `${import.meta.env.BASE_URL || "/"}${rule.route}${url.pathname}${url.search}`;
            }
        }
    } catch { /* 无效地址沿用原有显示和读取方式。 */ }
    return value;
}

export function imageDisplayUrl(value?: string) {
    return configuredImageUrl(value, true);
}

function imageReadUrl(value: string) {
    const configured = configuredImageUrl(value, false);
    if (configured && configured !== value) return configured;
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
