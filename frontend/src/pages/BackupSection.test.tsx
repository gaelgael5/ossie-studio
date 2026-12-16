import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter } from 'react-router-dom'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import i18n from '../i18n'
import { BackupSection } from './BackupSection'

// Sauvegarde de l'instance (ticket 4bd30611).

const state = { running: false, status: 200 }
let submit: ReturnType<typeof vi.spyOn>

beforeEach(() => {
  state.running = false
  state.status = 200
  vi.stubGlobal(
    'fetch',
    vi.fn((path: string) => {
      if (path === '/api/admin/backup/status') {
        const body = state.status === 200 ? { running: state.running } : { error: 'forbidden' }
        return Promise.resolve(new Response(JSON.stringify(body), { status: state.status }))
      }
      return Promise.resolve(new Response('{}', { status: 404 }))
    }),
  )
  // jsdom n'envoie pas de formulaire : on vérifie seulement que l'écran le soumet.
  submit = vi.spyOn(HTMLFormElement.prototype, 'submit').mockImplementation(() => undefined)
})

afterEach(() => {
  vi.unstubAllGlobals()
  submit.mockRestore()
})

function setup() {
  render(
    <QueryClientProvider client={new QueryClient()}>
      <MemoryRouter>
        <BackupSection />
      </MemoryRouter>
    </QueryClientProvider>,
  )
}

describe('BackupSection', () => {
  it('dit ce que contient l’archive, et que la clé maîtresse n’y est pas', async () => {
    await i18n.changeLanguage('fr')
    setup()
    expect(screen.getByText(/empreintes de mots de passe et les secrets chiffrés de tous les comptes/)).toBeInTheDocument()
    expect(screen.getByText(/clé maîtresse SECRETS_MASTER_KEY de cette instance\. Elle n’est pas dans l’archive\./)).toBeInTheDocument()
  })

  it('lance le téléchargement par un formulaire POST quand aucune sauvegarde ne tourne', async () => {
    await i18n.changeLanguage('fr')
    setup()
    await userEvent.click(screen.getByRole('button', { name: 'Télécharger une sauvegarde' }))
    expect(submit).toHaveBeenCalledTimes(1)
    const form = submit.mock.instances[0] as unknown as HTMLFormElement
    expect(form.getAttribute('method')).toBe('post')
    expect(form.getAttribute('action')).toBe('/api/admin/backup')
    expect(await screen.findByRole('status')).toHaveTextContent('Le téléchargement a commencé')
  })

  it('ne lance rien si une sauvegarde tourne déjà, et le dit', async () => {
    await i18n.changeLanguage('fr')
    state.running = true
    setup()
    await userEvent.click(screen.getByRole('button', { name: 'Télécharger une sauvegarde' }))
    expect(await screen.findByRole('status')).toHaveTextContent('Une sauvegarde est déjà en cours')
    expect(submit).not.toHaveBeenCalled()
  })

  it('montre le refus du serveur sans rien lancer', async () => {
    await i18n.changeLanguage('en')
    state.status = 403
    setup()
    await userEvent.click(screen.getByRole('button', { name: 'Download a backup' }))
    expect(await screen.findByRole('alert')).toBeInTheDocument()
    expect(submit).not.toHaveBeenCalled()
  })
})
