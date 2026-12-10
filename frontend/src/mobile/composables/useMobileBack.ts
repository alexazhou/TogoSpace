import { useRouter, type RouteLocationRaw } from 'vue-router';

export interface UseMobileBackOptions {
  /**
   * 仅当 history.state.back 匹配这些前缀/路径时才执行 router.back()；
   * 否则直接 replace 到 fallback。
   */
  allowedBackPaths?: readonly string[];
}

export function useMobileBack(
  fallback: RouteLocationRaw,
  options?: UseMobileBackOptions,
): () => void {
  const router = useRouter();

  return () => {
    const allowed = options?.allowedBackPaths;
    if (allowed) {
      const backState = window.history.state?.back;
      if (
        typeof backState === 'string'
        && allowed.some((prefix) => backState === prefix || backState.startsWith(`${prefix}?`))
      ) {
        router.back();
        return;
      }
      void router.replace(fallback);
      return;
    }

    if (window.history.length > 1) {
      router.back();
      return;
    }
    void router.replace(fallback);
  };
}
