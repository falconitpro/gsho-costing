/** Lazy route modules may fail on a transient connection, or because a deployment removed a previous hashed chunk.
 * Retrying once never navigates or discards form data. If the browser cached the failed import, an explicit reload
 * in ErrorBoundary is required. Do not retry render errors or arbitrary API failures. */
export function isModuleLoadError(error: unknown): boolean {
  const message = error instanceof Error ? error.message : typeof error === "string" ? error : "";
  return /importing a module script failed|failed to fetch dynamically imported module|error loading dynamically imported module|loading chunk [\w-]+ failed|unable to preload css|chunkloaderror/i.test(message);
}

export async function retryRouteModule<T>(load: () => Promise<T>, delay = () => new Promise<void>(resolve => setTimeout(resolve, 600))): Promise<T> {
  try { return await load(); } catch (error) {
    if (!isModuleLoadError(error)) throw error;
    await delay();
    return load();
  }
}
