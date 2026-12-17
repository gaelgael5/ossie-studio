import { vi } from 'vitest'

// Les écrans d'administration lisent les capacités globales de `/api/session` pour montrer
// ou non leurs boutons d'écriture. Les tests d'un geste d'écriture simulent un compte qui
// les a toutes ; un test de lecture seule passe la liste qu'il veut.

type FetchImpl = (path: string, init?: RequestInit) => unknown

/** Enveloppe un faux `fetch` : `/api/session` répond avec ces capacités (globales), et la
 * marque administrateur si `isAdmin`, le reste passe au faux d'origine. */
export function withSession(
  impl: FetchImpl,
  capabilities: string[] = ALL_WRITE,
  isAdmin = false,
): FetchImpl {
  return (path, init) => {
    if (path === '/api/session') {
      return Promise.resolve({
        ok: true,
        status: 200,
        text: () =>
          Promise.resolve(
            JSON.stringify({
              bootstrap_required: false,
              authenticated: true,
              user: { email: 'lea@example.org', role: 'user' },
              capabilities,
              space_capabilities: [],
              is_admin: isAdmin,
            }),
          ),
      })
    }
    return impl(path, init)
  }
}

/** Les capacités globales d'écriture des écrans d'administration. */
export const ALL_WRITE = [
  'users:read', 'users:write',
  'profiles:read', 'profiles:write',
  'api_keys:read', 'api_keys:write',
  'agent_profiles:read', 'agent_profiles:write',
  'secrets:read', 'secrets:write',
  'connections:read', 'connections:write',
  'oidc:read', 'oidc:write',
  'spaces:read', 'spaces:create',
]

/** Remplace `vi.stubGlobal('fetch', ...)` : le faux `fetch` répond aussi à la session, avec
 * toutes les capacités d'écriture. */
export function stubSessionFetch(
  name: 'fetch',
  impl: FetchImpl,
  capabilities?: string[],
  isAdmin = false,
): void {
  vi.stubGlobal(name, vi.fn(withSession(impl, capabilities, isAdmin)))
}
