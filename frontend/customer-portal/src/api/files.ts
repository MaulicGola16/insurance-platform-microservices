// File transfer helpers. Downloads need the bearer token, so they go through fetch + a temporary blob URL
// instead of a plain link. Uploads are multipart: never set Content-Type, the browser adds the boundary.

export const MAX_UPLOAD_BYTES = 10 * 1024 * 1024;

async function failure(response: Response, fallback: string): Promise<Error> {
  const body = await response.json().catch(() => ({})) as { message?: string; detail?: string; code?: string };
  return new Error(body.message || body.detail || body.code || fallback);
}

/** Filename from `Content-Disposition` (RFC 5987 `filename*=` first, then `filename=`). */
export function filenameFrom(disposition: string | null, fallback: string): string {
  if (!disposition) return fallback;
  const star = /filename\*=(?:UTF-8|utf-8)''([^;]+)/.exec(disposition);
  if (star) {
    try {
      return decodeURIComponent(star[1].trim());
    } catch {
      // malformed encoding: fall through
    }
  }
  const plain = /filename="?([^";]+)"?/.exec(disposition);
  return plain ? plain[1].trim() : fallback;
}

export async function downloadFile(url: string, token: string, fallbackName: string): Promise<void> {
  const response = await fetch(url, { headers: { Authorization: `Bearer ${token}` } });
  if (!response.ok) throw await failure(response, 'Download failed');
  const blob = await response.blob();
  const href = URL.createObjectURL(blob);
  const link = document.createElement('a');
  link.href = href;
  link.download = filenameFrom(response.headers.get('Content-Disposition'), fallbackName);
  document.body.appendChild(link);
  link.click();
  link.remove();
  setTimeout(() => URL.revokeObjectURL(href), 1000);
}

export async function uploadFile<T>(
  url: string, token: string, file: File, field = 'file', extra: Record<string, string> = {},
): Promise<T> {
  const form = new FormData();
  form.append(field, file);
  for (const [key, value] of Object.entries(extra)) form.append(key, value);
  const response = await fetch(url, { method: 'POST', headers: { Authorization: `Bearer ${token}` }, body: form });
  if (!response.ok) throw await failure(response, 'Upload failed');
  return await response.json() as T;
}
