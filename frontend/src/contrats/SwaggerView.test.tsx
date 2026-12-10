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

  it('refuseRequest rejette toute requête', () => {
    expect(() => refuseRequest({ url: 'https://exemple.test/x.json' })).toThrow(/requête refusée/)
  })
})
