let sessionPromise: Promise<void> | null = null

export async function ensureSession() {
  if (!sessionPromise) {
    sessionPromise = fetch('/api/v1/auth/session', { method: 'POST', credentials: 'same-origin' }).then(async response => {
      if (!response.ok) throw new Error('无法建立本地会话')
    }).catch(error => { sessionPromise = null; throw error })
  }
  return sessionPromise
}

function cookie(name: string) {
  return document.cookie.split('; ').find(row => row.startsWith(`${name}=`))?.split('=')[1] || ''
}

export async function api<T>(path: string, options: RequestInit = {}): Promise<T> {
  await ensureSession()
  const headers = new Headers(options.headers)
  if (options.body && !headers.has('Content-Type')) headers.set('Content-Type', 'application/json')
  if (options.method && !['GET', 'HEAD'].includes(options.method.toUpperCase())) headers.set('X-CSRF-Token', decodeURIComponent(cookie('yanxu_csrf')))
  const response = await fetch(path.startsWith('/api') ? path : `/api/v1${path}`, { ...options, headers, credentials: 'same-origin' })
  if (!response.ok) {
    const body = await response.json().catch(() => ({}))
    throw new Error(body.detail?.message || body.detail?.code || `请求失败 ${response.status}`)
  }
  return response.json() as Promise<T>
}

export const get = <T>(path: string) => api<T>(path)
export const post = <T>(path: string, body: unknown, idempotencyKey?: string) => api<T>(path, { method: 'POST', body: JSON.stringify(body), headers: idempotencyKey ? { 'Idempotency-Key': idempotencyKey } : {} })
export const newIdempotencyKey = () => `web-${crypto.randomUUID()}`
