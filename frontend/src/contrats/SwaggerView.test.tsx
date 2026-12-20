import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, describe, expect, it, vi } from 'vitest'
import SwaggerView, { refuseRequest } from './SwaggerView'

// La vue Swagger réelle (bibliothèque chargée) : elle affiche le contrat sans qu'aucune requête
// ne parte du navigateur, ni pour un `$ref` externe ni pour « Try it out ».
const SPEC = `openapi: 3.0.3
info:
  title: API de test Swagger
  version: "1.2"
servers:
  - url: /api
paths:
  /elements:
    get:
      summary: Lister les éléments
      responses:
        "200":
          description: ok
          content:
            application/json:
              schema:
                $ref: "https://exemple.test/schemas/element.json"
`

afterEach(() => vi.unstubAllGlobals())

describe('SwaggerView', () => {
  it('affiche le contrat sans requête sortante ni bouton « Try it out »', async () => {
    const fetchSpy = vi.fn(() => Promise.reject(new Error('aucune requête attendue')))
    vi.stubGlobal('fetch', fetchSpy)
    render(<SwaggerView spec={SPEC} />)
    expect(await screen.findByText('API de test Swagger', {}, { timeout: 5000 })).toBeInTheDocument()
    // L'opération ouverte : c'est là que Swagger UI résout ses `$ref` et montre « Try it out ».
    await userEvent.click(await screen.findByText('Lister les éléments'))
    expect(await screen.findByText('Responses', {}, { timeout: 5000 })).toBeInTheDocument()
    await new Promise((resolve) => setTimeout(resolve, 300))
    expect(screen.queryByRole('button', { name: /try it out/i })).toBeNull()
    expect(fetchSpy).not.toHaveBeenCalled()
  })

  it('contrat avec schémas de sécurité : ni « Authorize » ni cadenas', async () => {
    vi.stubGlobal('fetch', vi.fn(() => Promise.reject(new Error('aucune requête attendue'))))
    const secured = SPEC.replace(
      'paths:',
      `components:
  securitySchemes:
    cle: { type: apiKey, in: header, name: X-Key }
    oauth:
      type: oauth2
      flows:
        authorizationCode:
          authorizationUrl: https://auth.exemple.test/authorize
          tokenUrl: https://auth.exemple.test/token
          scopes: { lire: lire }
security: [{ cle: [] }]
paths:`,
    )
    const { container } = render(<SwaggerView spec={secured} />)
    await screen.findByText('/elements', {}, { timeout: 5000 })
    expect(screen.queryByRole('button', { name: /authorize/i })).toBeNull()
    expect(container.querySelector('.authorization__btn')).toBeNull()
  })

  it('fichier illisible ou qui n’est pas un contrat : Swagger UI le dit, sans planter', async () => {
    const { unmount } = render(<SwaggerView spec={'{{{ pas du yaml'} />)
    expect(await screen.findByText(/Parser error/, {}, { timeout: 5000 })).toBeInTheDocument()
    unmount()
    render(<SwaggerView spec={'a: 1\n'} />)
    expect(await screen.findByText(/does not specify a valid version field/, {}, { timeout: 5000 })).toBeInTheDocument()
  })

  // Ticket 06cf8e16 : une image distante d'une description n'est pas chargée ; un lien vers
  // son adresse la remplace.
  it('une image distante d’une description devient un lien', async () => {
    const withImage = SPEC.replace(
      '  version: "1.2"',
      '  version: "1.2"\n  description: "Logo ![logo](https://example.org/pixel.png?doc=1) et ![local](/api/a.png)"',
    )
    const { container } = render(<SwaggerView spec={withImage} />)
    await screen.findByText('API de test Swagger', {}, { timeout: 5000 })
    const link = await screen.findByRole('link', { name: 'logo' }, { timeout: 5000 })
    expect(link.getAttribute('href')).toBe('https://example.org/pixel.png?doc=1')
    expect([...container.querySelectorAll('img')].map((i) => i.getAttribute('src'))).toEqual(['/api/a.png'])
  })

  it('refuseRequest rejette toute requête', () => {
    expect(() => refuseRequest({ url: 'https://exemple.test/x.json' })).toThrow(/requête refusée/)
  })
})
