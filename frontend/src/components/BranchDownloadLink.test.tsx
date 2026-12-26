import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { api } from '../apiClient'
import { writeDraftView } from '../draftView'
import { BranchDownloadLink } from './BranchDownloadLink'
import { dispositionFilename, downloadBlob } from './downloadText'

// Le fichier reçu n'est pas enregistré sous jsdom (pas de navigation) : seul l'appel compte.
vi.mock('./downloadText', async (importOriginal) => ({
  ...(await importOriginal<typeof import('./downloadText')>()),
  downloadBlob: vi.fn(),
}))

// Ticket E4 : en vue « Publiée », les téléchargements d'un contrat servaient le brouillon.
// Chaque lien lit la vue de la branche au clic et la transmet au serveur.

const ROUTES: Array<[string, string]> = [
  ['contratSchemaVersionDownloadUrl', api.contratSchemaVersionDownloadUrl('s1', 'b1', 'commandes', 'ligne', '1.0')],
  ['contratVersionPdfUrl', api.contratVersionPdfUrl('s1', 'b1', 'commandes', '1.0')],
  ['contratAttachmentUrl', api.contratAttachmentUrl('s1', 'b1', 'commandes', 'tarifs')],
  ['contratDocumentPdfUrl', api.contratDocumentPdfUrl('s1', 'b1', 'commandes', 'livraison')],
  ['contratVersionDownloadUrl', api.contratVersionDownloadUrl('s1', 'b1', 'commandes', '1.0')],
  ['importContractDownloadUrl', api.importContractDownloadUrl('s1', 'b1', 'commandes', '1.0')],
]

let fetched: string[] = []
const saved = vi.mocked(downloadBlob)

function stubFetch(status = 200) {
  fetched = []
  vi.stubGlobal(
    'fetch',
    vi.fn((input: string) => {
      fetched.push(input)
      const ok = status < 400
      return Promise.resolve({
        ok,
        status,
        headers: new Headers(ok ? { 'Content-Disposition': 'attachment; filename="commandes-1.0.pdf"' } : {}),
        blob: () => Promise.resolve(new Blob(['contenu'])),
        text: () => Promise.resolve(ok ? 'contenu' : JSON.stringify({ error: 'contract_version_not_found' })),
      })
    }),
  )
}

beforeEach(() => {
  stubFetch()
  saved.mockClear()
})

afterEach(() => {
  vi.unstubAllGlobals()
  window.localStorage.clear()
  window.history.replaceState(null, '', '/')
})

async function clickLink(path: string) {
  render(<BranchDownloadLink path={path}>Télécharger</BranchDownloadLink>)
  await userEvent.click(screen.getByRole('link', { name: 'Télécharger' }))
  await waitFor(() => expect(fetched).toHaveLength(1))
}

describe('BranchDownloadLink', () => {
  it.each(ROUTES)('%s : en vue « Publiée », la demande porte view=published', async (_name, path) => {
    writeDraftView('b1', 'published')
    await clickLink(path)
    expect(fetched[0]).toBe(`${path}?view=published`)
    // Enregistré sous le nom que donne le serveur.
    await waitFor(() => expect(saved).toHaveBeenCalledWith('commandes-1.0.pdf', expect.any(Blob)))
  })

  it.each(['merged', 'draft'] as const)('en vue « %s », aucune demande ne porte view=published', async (mode) => {
    for (const [, path] of ROUTES) {
      writeDraftView('b1', mode)
      const { unmount } = render(<BranchDownloadLink path={path}>Télécharger</BranchDownloadLink>)
      fetched = []
      await userEvent.click(screen.getByRole('link', { name: 'Télécharger' }))
      await waitFor(() => expect(fetched).toEqual([path]))
      unmount()
    }
  })

  it('« ?brouillon=1 » l’emporte sur la vue « Publiée » mémorisée', async () => {
    writeDraftView('b1', 'published')
    window.history.replaceState(null, '', '/contrats/commandes?brouillon=1')
    const [, path] = ROUTES[1]!
    await clickLink(path)
    expect(fetched[0]).toBe(path)
  })

  it('la vue changée après l’affichage, sans recharger, vaut au clic suivant', async () => {
    const [, path] = ROUTES[4]!
    render(<BranchDownloadLink path={path}>Télécharger</BranchDownloadLink>)
    writeDraftView('b1', 'published')
    await userEvent.click(screen.getByRole('link', { name: 'Télécharger' }))
    await waitFor(() => expect(fetched).toEqual([`${path}?view=published`]))
  })

  it('un refus du serveur est montré, et rien n’est téléchargé', async () => {
    stubFetch(404)
    writeDraftView('b1', 'published')
    const [, path] = ROUTES[1]!
    await clickLink(path)
    expect(await screen.findByRole('alert')).not.toBeEmptyDOMElement()
    expect(saved).not.toHaveBeenCalled()
  })
})

describe('dispositionFilename', () => {
  it('lit le nom exact en UTF-8, sinon le nom de repli', () => {
    expect(dispositionFilename(`attachment; filename="tarifs 2027.csv"; filename*=UTF-8''tarifs%C3%A9%202027.csv`)).toBe(
      'tarifsé 2027.csv',
    )
    expect(dispositionFilename('attachment; filename="commandes-1.0.pdf"')).toBe('commandes-1.0.pdf')
    expect(dispositionFilename('attachment; filename=commandes.yaml')).toBe('commandes.yaml')
    expect(dispositionFilename('attachment')).toBe('')
    expect(dispositionFilename(null)).toBe('')
  })
})
