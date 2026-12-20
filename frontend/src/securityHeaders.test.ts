import { describe, expect, it } from 'vitest'
import conf from '../nginx.conf?raw'

// Ticket docflow 5085ef67 : l'écran porte les en-têtes de sécurité usuels, et aucun autre
// site ne peut l'encadrer (ni l'écran de consentement OAuth, une route de l'écran).

/** Le bloc `location / { … }` de nginx.conf : celui qui sert l'écran. */
function screenLocation(): string {
  const start = conf.indexOf('location / {')
  expect(start).toBeGreaterThan(-1)
  let depth = 0
  for (let i = conf.indexOf('{', start); i < conf.length; i += 1) {
    if (conf[i] === '{') depth += 1
    if (conf[i] === '}' && --depth === 0) return conf.slice(start, i + 1)
  }
  throw new Error('bloc location / non fermé')
}

function headers(): Map<string, string> {
  const found = new Map<string, string>()
  for (const [, name, value] of screenLocation().matchAll(/add_header\s+(\S+)\s+"([^"]*)"\s+always;/g)) {
    found.set(name.toLowerCase(), value)
  }
  return found
}

function directives(policy: string): Map<string, string[]> {
  return new Map(
    policy
      .split(';')
      .map((part) => part.trim().split(/\s+/))
      .filter((words) => words[0])
      .map(([name, ...values]) => [name, values]),
  )
}

describe('en-têtes de sécurité de l’écran (nginx.conf)', () => {
  it('posés sur toutes les réponses de l’écran, erreurs comprises (`always`)', () => {
    const all = screenLocation()
      .split('\n')
      .map((line) => line.trim())
      .filter((line) => line.startsWith('add_header'))
    expect(all.length).toBeGreaterThan(0)
    all.forEach((line) => expect(line).toMatch(/\salways;$/))
  })

  it('aucun autre site ne peut encadrer l’écran', () => {
    const h = headers()
    expect(h.get('x-frame-options')).toBe('DENY')
    expect(directives(h.get('content-security-policy') ?? '').get('frame-ancestors')).toEqual(["'none'"])
  })

  it('nosniff, Referrer-Policy et HSTS', () => {
    const h = headers()
    expect(h.get('x-content-type-options')).toBe('nosniff')
    expect(h.get('referrer-policy')).toBe('strict-origin-when-cross-origin')
    expect(h.get('strict-transport-security')).toMatch(/^max-age=\d{7,}$/)
  })

  it('la politique de contenu est appliquée, pas seulement rapportée (Gael, 20/12/2026)', () => {
    const h = headers()
    expect(h.has('content-security-policy-report-only')).toBe(false)
    expect(h.has('content-security-policy')).toBe(true)
  })

  it('la politique appliquée ne laisse charger que des ressources d’Ossie', () => {
    const policy = directives(headers().get('content-security-policy') ?? '')
    expect(policy.get('default-src')).toEqual(["'self'"])
    // Images et médias distants : le navigateur du lecteur n'appelle pas un hôte tiers
    // (ticket 06cf8e16).
    expect(policy.get('img-src')).toEqual(["'self'", 'data:', 'blob:'])
    expect(policy.get('media-src')).toEqual(["'self'", 'data:', 'blob:'])
    expect(policy.get('connect-src')).toEqual(["'self'"])
    expect(policy.get('object-src')).toEqual(["'none'"])
    expect(policy.get('frame-ancestors')).toEqual(["'none'"])
    // Aucun hôte nommé, ni joker, ni exécution de texte en script.
    for (const values of policy.values()) {
      for (const value of values) expect(value).toMatch(/^('self'|'none'|'unsafe-inline'|'wasm-unsafe-eval'|data:|blob:)$/)
    }
    expect(policy.get('script-src')).toEqual(["'self'", "'wasm-unsafe-eval'"])
    expect(policy.get('base-uri')).toEqual(["'self'"])
    expect(policy.get('form-action')).toEqual(["'self'"])
  })
})
